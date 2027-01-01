"""Zero-dependency Windows desktop hands & eyes (PowerShell/.NET + Win32 ctypes).

Security & safety contract:
- Every mutating call and ``ui_tree`` inspection appends a compact record to
  ``state/actions.jsonl`` (override with ``ELORA_ACTION_LOG``). Never logs typed
  text contents or unbounded UI text.
- ``abort_on_user_move`` is enforced at tool/HTTP boundaries (not LLM-controllable).
- ``GetLastInputInfo`` reports *system* input (both physical hardware and injected
  synthetic events). ELORA tracks its own synthetic-input timestamps so it ignores
  its own recent clicks/keystrokes while still yielding to external activity.
- ``click_element`` prefers UI Automation patterns (Invoke/Toggle/SelectionItem)
  and verifies foreground + ``WindowFromPoint`` ownership before any coordinate
  click so it never clicks an occluded or wrong window.
"""

from __future__ import annotations

import base64
import ctypes
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

_CREATE_NO_WINDOW = 0x08000000
_DEFAULT_OVERRIDE_THRESHOLD_PX = 25
_SYNTHETIC_GRACE_MS = 350
_MAX_FIELD_CHARS = 160
_MAX_ID_CHARS = 80
_MAX_SCAN_ELEMENTS = 800
_MAX_ELEMENTS_CAP = 200
_GA_ROOT = 2
_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79
_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4

_CLIXML_TAG_RE = re.compile(r"<[^>]+>")
_NON_WORD_RE = re.compile(r"[^a-z0-9_]+")
_SMART_QUOTES_RE = re.compile(r"[\u2018\u2019\u201a\u201b]")
_PS_DPI_PREAMBLE = (
    "try { Add-Type -MemberDefinition '[DllImport(\"user32.dll\")] "
    "public static extern bool SetProcessDpiAwarenessContext(IntPtr v);' "
    "-Name Win32Dpi -Namespace Elora -ErrorAction SilentlyContinue; "
    "[void][Elora.Win32Dpi]::SetProcessDpiAwarenessContext([IntPtr]::new(-4)) } catch {}\n"
)
_INTERACTIVE_CONTROL_TYPES = frozenset(
    {
        "button",
        "edit",
        "combobox",
        "checkbox",
        "radiobutton",
        "menuitem",
        "tabitem",
        "hyperlink",
        "listitem",
        "treeitem",
        "document",
        "splitbutton",
        "slider",
        "spinner",
    }
)
_ALLOWED_SHORTCUT_APPS: dict[str, str] = {
    "notepad": "notepad.exe",
    "calc": "calc.exe",
    "calculator": "calc.exe",
    "paint": "mspaint.exe",
    "explorer": "explorer.exe",
    "taskmgr": "taskmgr.exe",
    "cmd": "cmd.exe",
    "powershell": "powershell.exe",
    "chrome": "chrome.exe",
    "brave": "brave.exe",
    "edge": "msedge.exe",
    "steam": "steam://open/main",
}
_CONTROL_TYPE_MAP: dict[str, str] = {
    "button": "Button",
    "calendar": "Calendar",
    "checkbox": "CheckBox",
    "combobox": "ComboBox",
    "custom": "Custom",
    "datagrid": "DataGrid",
    "dataitem": "DataItem",
    "document": "Document",
    "edit": "Edit",
    "group": "Group",
    "header": "Header",
    "headeritem": "HeaderItem",
    "hyperlink": "Hyperlink",
    "image": "Image",
    "list": "List",
    "listitem": "ListItem",
    "menu": "Menu",
    "menubar": "MenuBar",
    "menuitem": "MenuItem",
    "pane": "Pane",
    "progressbar": "ProgressBar",
    "radiobutton": "RadioButton",
    "scrollbar": "ScrollBar",
    "separator": "Separator",
    "slider": "Slider",
    "spinner": "Spinner",
    "splitbutton": "SplitButton",
    "statusbar": "StatusBar",
    "tab": "Tab",
    "tabitem": "TabItem",
    "table": "Table",
    "text": "Text",
    "thumb": "Thumb",
    "titlebar": "TitleBar",
    "toolbar": "ToolBar",
    "tooltip": "ToolTip",
    "tree": "Tree",
    "treeitem": "TreeItem",
    "window": "Window",
}

_SYNTHETIC_LOCK = threading.Lock()
_LAST_SYNTHETIC_TICK_MS: int | None = None
_WIN32_INITIALIZED = False
_WIN32_LOCK = threading.Lock()


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


# ---------------------------------------------------------------------------
# Shared validation & audit helpers
# ---------------------------------------------------------------------------


def strict_int(value: Any) -> int | None:
    """Accept real ints only (rejects bool and float)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def strict_bool(value: Any, default: bool = False) -> bool:
    """Accept real bools (or strict 'true'/'false' strings); never bool('false')."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes"):
            return True
        if low in ("false", "0", "no", ""):
            return False
    return default


def clamp_max_elements(value: Any, default: int = 60) -> int:
    parsed = strict_int(value)
    if parsed is None:
        return default
    return max(1, min(_MAX_ELEMENTS_CAP, parsed))


def _ps_b64_expr(text: str) -> str:
    """Embed any literal string safely in PowerShell 5.1 preserving exact Unicode."""
    b64 = base64.b64encode(str(text or "").encode("utf-8")).decode("ascii")
    return f"[System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64}'))"


def _ps_quote(text: str) -> str:
    """Escape ASCII and Windows PowerShell 5.1 smart single quotes."""
    normalized = _SMART_QUOTES_RE.sub("'", str(text or ""))
    return normalized.replace("'", "''")


def _redact_url_for_audit(url: str) -> str:
    """Strip userinfo, query, and fragment from URLs before persisting to actions.jsonl."""
    base = str(url or "").split("#", 1)[0]
    if "?" in base:
        base = base.split("?", 1)[0] + "?<redacted>"
    if "://" in base:
        scheme, rest = base.split("://", 1)
        parts = rest.split("/", 1)
        authority = parts[0]
        if "@" in authority:
            authority = "<redacted>@" + authority.rsplit("@", 1)[1]
            rest = f"{authority}/{parts[1]}" if len(parts) > 1 else authority
        base = f"{scheme}://{rest}"
    return base


def _truncate(text: Any, limit: int) -> str:
    s = str(text or "").strip()
    if len(s) <= limit:
        return s
    return s[: max(0, limit - 1)] + "\u2026"


def _audit_path() -> Path:
    override = os.environ.get("ELORA_ACTION_LOG", "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "state" / "actions.jsonl"


def _audit(capability: str, ok: bool, **fields: Any) -> None:
    record: dict[str, Any] = {"ts": int(time.time()), "capability": capability, "ok": bool(ok)}
    for k, v in fields.items():
        if v is None:
            continue
        if isinstance(v, str):
            record[k] = _truncate(v, 200)
        else:
            record[k] = v
    try:
        path = _audit_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=True) + "\n")
    except OSError:
        pass


def _sanitize_ps_error(rc: int, err: str) -> tuple[str, str]:
    """Map PowerShell stderr/CLIXML to a short snake_case error_code + safe detail."""
    if rc == 124 or err == "timeout":
        return "uia_timeout", "PowerShell UI Automation timed out"
    if err == "windows_only":
        return "windows_only", "Windows only"
    cleaned = _CLIXML_TAG_RE.sub(" ", str(err or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if "WildcardPattern" in cleaned:
        return "invalid_pattern", _truncate(cleaned, 180)
    if "Access is denied" in cleaned or "UnauthorizedAccess" in cleaned:
        return "access_denied", _truncate(cleaned, 180)
    return "uia_failed", _truncate(cleaned, 180) if cleaned else f"exit_{rc}"


def _mark_synthetic_input(tick_ms: int | None = None) -> None:
    global _LAST_SYNTHETIC_TICK_MS
    now = int(tick_ms) if tick_ms is not None else int(time.monotonic() * 1000)
    with _SYNTHETIC_LOCK:
        _LAST_SYNTHETIC_TICK_MS = now


def _is_within_synthetic_grace(grace_ms: int = _SYNTHETIC_GRACE_MS) -> bool:
    with _SYNTHETIC_LOCK:
        last = _LAST_SYNTHETIC_TICK_MS
    if last is None:
        return False
    elapsed = int(time.monotonic() * 1000) - last
    return 0 <= elapsed <= max(0, grace_ms)


def _init_win32() -> tuple[Any, Any] | tuple[None, None]:
    """Configure explicit ctypes argtypes/restype and best-effort DPI awareness."""
    global _WIN32_INITIALIZED
    if sys.platform != "win32":
        return None, None
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    with _WIN32_LOCK:
        if not _WIN32_INITIALIZED:
            user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
            user32.GetCursorPos.restype = ctypes.c_int

            user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
            user32.SetCursorPos.restype = ctypes.c_int

            user32.mouse_event.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_size_t]
            user32.mouse_event.restype = None

            user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
            user32.GetLastInputInfo.restype = ctypes.c_int

            user32.GetForegroundWindow.argtypes = []
            user32.GetForegroundWindow.restype = ctypes.c_void_p

            user32.WindowFromPoint.argtypes = [_POINT]
            user32.WindowFromPoint.restype = ctypes.c_void_p

            user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            user32.GetAncestor.restype = ctypes.c_void_p

            user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
            user32.GetWindowThreadProcessId.restype = ctypes.c_uint

            user32.GetSystemMetrics.argtypes = [ctypes.c_int]
            user32.GetSystemMetrics.restype = ctypes.c_int

            kernel32.GetTickCount64.argtypes = []
            kernel32.GetTickCount64.restype = ctypes.c_uint64

            # Best-effort per-monitor DPI awareness v2 (safe if already set by host).
            try:
                user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
                user32.SetProcessDpiAwarenessContext.restype = ctypes.c_int
                user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2))
            except (AttributeError, OSError):
                pass
            _WIN32_INITIALIZED = True
    return user32, kernel32


def virtual_screen_bounds() -> tuple[int, int, int, int]:
    """Return (left, top, right, bottom) across all attached monitors."""
    user32, _ = _init_win32()
    if user32 is None:
        return (0, 0, 10000, 10000)
    left = int(user32.GetSystemMetrics(_SM_XVIRTUALSCREEN))
    top = int(user32.GetSystemMetrics(_SM_YVIRTUALSCREEN))
    width = int(user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN))
    height = int(user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN))
    if width <= 0 or height <= 0:
        return (-10000, -10000, 10000, 10000)
    return (left, top, left + width, top + height)


def _coords_in_bounds(x: int, y: int, bounds: tuple[int, int, int, int] | None = None) -> bool:
    left, top, right, bottom = bounds or virtual_screen_bounds()
    return left <= x < right and top <= y < bottom


def verify_point_owner(x: int, y: int, expected_hwnd: int | str | None, *, expected_pid: int | None = None) -> dict[str, Any]:
    """Verify the top-level window actually visible at ``(x, y)`` matches target."""
    user32, _ = _init_win32()
    if user32 is None:
        return {"ok": False, "error_code": "windows_only"}
    pt = _POINT(int(x), int(y))
    hit = user32.WindowFromPoint(pt)
    if not hit:
        return {"ok": False, "error_code": "no_window_at_point"}
    root_hwnd = user32.GetAncestor(hit, _GA_ROOT) or hit
    owner_pid = ctypes.c_uint(0)
    user32.GetWindowThreadProcessId(root_hwnd, ctypes.byref(owner_pid))
    actual_hwnd = int(root_hwnd)
    actual_pid = int(owner_pid.value)

    if expected_hwnd is not None and str(expected_hwnd).strip():
        try:
            want_hwnd = int(str(expected_hwnd).strip())
        except ValueError:
            want_hwnd = 0
        if want_hwnd <= 0:
            return {"ok": False, "error_code": "invalid_hwnd"}
        if actual_hwnd != want_hwnd:
            if expected_pid is None or actual_pid != int(expected_pid):
                return {
                    "ok": False,
                    "error_code": "target_occluded",
                    "expected_hwnd": str(want_hwnd),
                    "actual_hwnd": str(actual_hwnd),
                    "actual_pid": actual_pid,
                }
    elif expected_pid is not None and actual_pid != int(expected_pid):
        return {
            "ok": False,
            "error_code": "target_occluded",
            "expected_pid": int(expected_pid),
            "actual_pid": actual_pid,
        }
    return {"ok": True, "hwnd": str(actual_hwnd), "pid": actual_pid}


# ---------------------------------------------------------------------------
# Cursor & system input override helpers
# ---------------------------------------------------------------------------


def get_cursor_pos() -> dict[str, Any]:
    """Return current screen cursor position (Win32 GetCursorPos)."""
    user32, _ = _init_win32()
    if user32 is None:
        return {"ok": False, "error_code": "windows_only"}
    try:
        pt = _POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return {"ok": False, "error_code": "cursor_query_failed"}
        return {"ok": True, "x": int(pt.x), "y": int(pt.y)}
    except Exception as exc:
        return {"ok": False, "error_code": type(exc).__name__}


def get_last_input_age_ms() -> dict[str, Any]:
    """Return milliseconds elapsed since the last *system* keyboard/mouse input.

    Note: Win32 ``GetLastInputInfo`` includes both physical hardware input and
    injected synthetic events (``mouse_event`` / ``SendKeys``). Callers must
    account for ELORA's own synthetic-input grace window before treating a small
    ``age_ms`` as user takeover.
    """
    user32, kernel32 = _init_win32()
    if user32 is None or kernel32 is None:
        return {"ok": False, "error_code": "windows_only"}
    try:
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not user32.GetLastInputInfo(ctypes.byref(lii)):
            return {"ok": False, "error_code": "last_input_failed"}
        tick = int(kernel32.GetTickCount64()) & 0xFFFFFFFF
        last = int(lii.dwTime) & 0xFFFFFFFF
        age_ms = (tick - last) & 0xFFFFFFFF
        return {"ok": True, "age_ms": int(age_ms), "last_tick": last}
    except Exception as exc:
        return {"ok": False, "error_code": type(exc).__name__}


def check_user_override(
    start_pos: tuple[int, int] | None = None,
    *,
    threshold_px: int = _DEFAULT_OVERRIDE_THRESHOLD_PX,
    min_idle_ms: int | None = None,
    cursor_fn=None,
    last_input_fn=None,
    synthetic_grace_fn=None,
) -> dict[str, Any]:
    """Detect cursor displacement or recent non-synthetic system input.

    Fails closed (``override=True, reason="cursor_query_failed"``) when cursor
    checking is requested and ``GetCursorPos`` fails. Only queries
    ``GetLastInputInfo`` when ``min_idle_ms`` is explicitly requested.
    """
    cur: dict[str, Any] = {"ok": False}
    if start_pos is not None:
        cur = (cursor_fn or get_cursor_pos)()
        if not cur.get("ok"):
            return {
                "override": True,
                "reason": "cursor_query_failed",
                "cursor": None,
                "age_ms": None,
            }
        dx = int(cur["x"]) - int(start_pos[0])
        dy = int(cur["y"]) - int(start_pos[1])
        dist = math.hypot(dx, dy)
        if dist > max(1, int(threshold_px)):
            return {
                "override": True,
                "reason": "cursor_moved",
                "distance_px": round(dist, 1),
                "dx": dx,
                "dy": dy,
                "cursor": {"x": int(cur["x"]), "y": int(cur["y"])},
                "age_ms": None,
            }

    age_val: int | None = None
    if min_idle_ms is not None:
        in_grace = (synthetic_grace_fn or _is_within_synthetic_grace)()
        if not in_grace:
            age = (last_input_fn or get_last_input_age_ms)()
            if age.get("ok"):
                age_val = int(age["age_ms"])
                if age_val < max(0, int(min_idle_ms)):
                    return {
                        "override": True,
                        "reason": "recent_input",
                        "age_ms": age_val,
                        "cursor": {"x": int(cur["x"]), "y": int(cur["y"])} if cur.get("ok") else None,
                    }

    return {
        "override": False,
        "cursor": {"x": int(cur["x"]), "y": int(cur["y"])} if cur.get("ok") else None,
        "age_ms": age_val,
    }


# ---------------------------------------------------------------------------
# PowerShell runner & window discovery / capture
# ---------------------------------------------------------------------------


def _run_ps(script: str, timeout_s: float = 8.0) -> tuple[int, str, str]:
    if sys.platform != "win32":
        return 1, "", "windows_only"
    preamble = "$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[System.Text.Encoding]::UTF8;\n"
    encoded = base64.b64encode((preamble + script).encode("utf-16-le")).decode("ascii")
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            creationflags=_CREATE_NO_WINDOW,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except OSError as exc:
        return 1, "", type(exc).__name__


_NOISE_WINDOW_TITLES = frozenset({
    "cua.agentcursoroverlay.default",
    "microsoft text input application",
    "windows input experience",
    "nvidia geforce overlay",
    "program manager",
    "task switching",
})
_NOISE_WINDOW_PROCESSES = frozenset({
    "cua-driver",
    "textinputhost",
    "searchhost",
    "shellexperiencehost",
})


def _is_elora_browser_window(title: str, process: str) -> bool:
    t = str(title or "").strip().lower()
    p = str(process or "").strip().lower()
    if t == "elora":
        return True
    if any(needle in t for needle in ("elora //", "spatial bench", "127.0.0.1:8765", "localhost:8765")):
        return True
    if t.startswith(("elora - ", "elora — ", "elora – ")) and p in ("brave", "chrome", "msedge", "firefox", "opera", "vivaldi"):
        return True
    return False


def work_area_bounds() -> tuple[int, int, int, int]:
    """Return primary monitor work area ``(left, top, width, height)`` excluding taskbar."""
    if sys.platform == "win32":
        try:
            import ctypes
            import ctypes.wintypes as wt

            rect = wt.RECT()
            SPI_GETWORKAREA = 0x0030
            if ctypes.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
                w = int(rect.right - rect.left)
                h = int(rect.bottom - rect.top)
                if w > 0 and h > 0:
                    return int(rect.left), int(rect.top), w, h
        except Exception:
            pass
    return virtual_screen_bounds()


def list_windows_fast() -> list[dict[str, Any]]:
    """Zero-PowerShell Win32 EnumWindows returning real rectangles and minimized state."""
    if sys.platform != "win32":
        return list_windows()
    try:
        import ctypes
        import ctypes.wintypes as wt

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.IsWindowVisible.argtypes = [wt.HWND]
        user32.IsIconic.argtypes = [wt.HWND]
        user32.GetWindowTextLengthW.argtypes = [wt.HWND]
        user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        kernel32.OpenProcess.restype = wt.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
        kernel32.CloseHandle.argtypes = [wt.HANDLE]

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        results: list[dict[str, Any]] = []

        def _proc_name(pid_val: int) -> str:
            h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid_val)
            if not h:
                return ""
            try:
                buf = ctypes.create_unicode_buffer(260)
                sz = wt.DWORD(260)
                if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
                    return Path(buf.value).stem
                return ""
            finally:
                kernel32.CloseHandle(h)

        def _cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            tlen = user32.GetWindowTextLengthW(hwnd)
            if tlen <= 0:
                return True
            buf = ctypes.create_unicode_buffer(tlen + 1)
            user32.GetWindowTextW(hwnd, buf, tlen + 1)
            title = buf.value.strip()
            if not title or title.lower() in _NOISE_WINDOW_TITLES:
                return True
            pid_d = wt.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_d))
            pid_val = int(pid_d.value)
            pname = _proc_name(pid_val)
            if pname.lower() in _NOISE_WINDOW_PROCESSES:
                return True
            if _is_elora_browser_window(title, pname):
                return True
            rect = wt.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return True
            w = int(rect.right - rect.left)
            h = int(rect.bottom - rect.top)
            minimized = bool(user32.IsIconic(hwnd))
            if (w < 60 or h < 40) and not minimized:
                return True
            results.append({
                "pid": pid_val,
                "process": pname,
                "title": title,
                "hwnd": str(int(hwnd)),
                "x": int(rect.left),
                "y": int(rect.top),
                "w": max(0, w),
                "h": max(0, h),
                "minimized": minimized,
            })
            return len(results) < 40

        user32.EnumWindows(EnumProc(_cb), 0)
        return results
    except Exception:
        return list_windows()


def list_windows() -> list[dict[str, Any]]:
    """List visible top-level desktop windows with title, PID, process name, and rect."""
    script = r"""
Add-Type -MemberDefinition '[StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left; public int Top; public int Right; public int Bottom; } [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect); [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);' -Name Win32Rect -Namespace Elora -ErrorAction SilentlyContinue
$items = Get-Process | Where-Object { $_.MainWindowHandle -ne 0 -and $_.MainWindowTitle } |
  Sort-Object ProcessName | Select-Object -First 40 | ForEach-Object {
    $r = New-Object Elora.Win32Rect+RECT
    $ok = [Elora.Win32Rect]::GetWindowRect($_.MainWindowHandle, [ref]$r)
    $min = [Elora.Win32Rect]::IsIconic($_.MainWindowHandle)
    @{
      pid = [int]$_.Id
      process = [string]$_.ProcessName
      title = [string]$_.MainWindowTitle
      hwnd = [string]$_.MainWindowHandle
      x = if ($ok) { [int]$r.Left } else { 0 }
      y = if ($ok) { [int]$r.Top } else { 0 }
      w = if ($ok) { [int]($r.Right - $r.Left) } else { 0 }
      h = if ($ok) { [int]($r.Bottom - $r.Top) } else { 0 }
      minimized = [bool]$min
    }
  }
@($items) | ConvertTo-Json -Depth 2 -Compress
"""
    rc, out, _ = _run_ps(script, timeout_s=6.0)
    if rc != 0 or not out:
        return []
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return []
    raw = [data] if isinstance(data, dict) else (data if isinstance(data, list) else [])
    out_wins: list[dict[str, Any]] = []
    for w in raw:
        if not isinstance(w, dict):
            continue
        title = str(w.get("title") or "").strip()
        proc = str(w.get("process") or "").strip()
        if title.lower() in _NOISE_WINDOW_TITLES or proc.lower() in _NOISE_WINDOW_PROCESSES:
            continue
        if _is_elora_browser_window(title, proc):
            continue
        out_wins.append({
            "pid": int(w.get("pid") or 0),
            "process": proc,
            "title": title,
            "hwnd": str(w.get("hwnd") or ""),
            "x": int(w.get("x") or 0),
            "y": int(w.get("y") or 0),
            "w": int(w.get("w") or 0),
            "h": int(w.get("h") or 0),
            "minimized": bool(w.get("minimized", False)),
        })
    return out_wins


def _resolve_hwnd(hwnd: int | str | None = None, pid: int | None = None, title_contains: str | None = None) -> tuple[int | None, dict[str, Any]]:
    """Resolve a target window handle via explicit HWND, PID, or title substring."""
    if hwnd is not None:
        s = str(hwnd).strip()
        if s.isdigit() and int(s) > 0:
            val = int(s)
            if sys.platform == "win32":
                import ctypes
                import ctypes.wintypes as wt

                user32 = ctypes.windll.user32
                user32.IsWindow.argtypes = [wt.HWND]
                if not user32.IsWindow(wt.HWND(val)):
                    return None, {"error_code": "window_not_found"}
            return val, {"hwnd": str(val)}
        return None, {"error_code": "invalid_hwnd"}
    wins = list_windows_fast()
    if pid is not None:
        p_int = strict_int(pid)
        if p_int is None or p_int <= 0:
            return None, {"error_code": "invalid_pid"}
        for w in wins:
            if int(w.get("pid") or 0) == p_int and str(w.get("hwnd") or "").isdigit():
                return int(w["hwnd"]), w
        return None, {"error_code": "window_not_found"}
    needle = str(title_contains or "").strip().lower()
    if needle:
        for w in wins:
            if needle in str(w.get("title") or "").lower() and str(w.get("hwnd") or "").isdigit():
                return int(w["hwnd"]), w
        return None, {"error_code": "window_not_found"}
    return None, {"error_code": "missing_target"}


def _check_override_guard(abort_on_user_move: bool, expected_cursor: tuple[int, int] | None = None) -> dict[str, Any] | None:
    if not abort_on_user_move or expected_cursor is None:
        return None
    chk = check_user_override(expected_cursor)
    if chk.get("aborted"):
        return {"ok": False, "error_code": chk.get("reason") or "user_override"}
    return None


def move_window(
    *,
    hwnd: int | str | None = None,
    pid: int | None = None,
    title_contains: str | None = None,
    x: int | None = None,
    y: int | None = None,
    w: int | None = None,
    h: int | None = None,
    abort_on_user_move: bool = True,
    expected_cursor: tuple[int, int] | None = None,
    win32_ops: Any = None,
) -> dict[str, Any]:
    """Move and resize a window via Win32 SetWindowPos with bounds and override guards."""
    if sys.platform != "win32" and win32_ops is None:
        return {"ok": False, "error_code": "windows_only"}
    xi, yi, wi, hi = strict_int(x), strict_int(y), strict_int(w), strict_int(h)
    if xi is None or yi is None or wi is None or hi is None:
        return {"ok": False, "error_code": "invalid_geometry"}
    if wi < 120 or hi < 80 or wi > 8192 or hi > 8192:
        return {"ok": False, "error_code": "invalid_geometry"}
    ov = _check_override_guard(abort_on_user_move, expected_cursor)
    if ov is not None:
        _audit("desktop.move_window", False, error_code=ov["error_code"])
        return ov
    if win32_ops is not None:
        res = win32_ops.move(hwnd=hwnd, pid=pid, title_contains=title_contains, x=xi, y=yi, w=wi, h=hi)
        _audit("desktop.move_window", bool(res.get("ok")), hwnd=str(hwnd or ""), x=xi, y=yi, w=wi, h=hi)
        return res
    target_h, info = _resolve_hwnd(hwnd=hwnd, pid=pid, title_contains=title_contains)
    if target_h is None:
        _audit("desktop.move_window", False, title=title_contains, error_code=info.get("error_code"))
        return {"ok": False, **info}
    bl, bt, bw, bh = virtual_screen_bounds()
    xi = max(bl - wi + 80, min(bl + bw - 80, xi))
    yi = max(bt, min(bt + bh - 60, yi))
    import ctypes
    import ctypes.wintypes as wt

    user32 = ctypes.windll.user32
    SW_RESTORE = 9
    SWP_NOZORDER = 0x0004
    SWP_SHOWWINDOW = 0x0040
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
    user32.ShowWindow(wt.HWND(target_h), SW_RESTORE)
    ok = bool(user32.SetWindowPos(wt.HWND(target_h), wt.HWND(0), xi, yi, wi, hi, SWP_NOZORDER | SWP_SHOWWINDOW))
    _audit("desktop.move_window", ok, hwnd=str(target_h), title=info.get("title"), x=xi, y=yi, w=wi, h=hi)
    if not ok:
        return {"ok": False, "error_code": "move_failed", "hwnd": str(target_h)}
    return {"ok": True, "hwnd": str(target_h), "x": xi, "y": yi, "w": wi, "h": hi}


_SNAP_SLOTS = frozenset({"left", "right", "top", "bottom", "max", "min", "restore"})


def snap_window(
    slot: str,
    *,
    hwnd: int | str | None = None,
    pid: int | None = None,
    title_contains: str | None = None,
    abort_on_user_move: bool = True,
    expected_cursor: tuple[int, int] | None = None,
    win32_ops: Any = None,
) -> dict[str, Any]:
    """Snap a window to left/right/top/bottom/max/min/restore using monitor work area."""
    clean_slot = str(slot or "").strip().lower()
    if clean_slot not in _SNAP_SLOTS:
        return {"ok": False, "error_code": "invalid_slot"}
    if sys.platform != "win32" and win32_ops is None:
        return {"ok": False, "error_code": "windows_only"}
    ov = _check_override_guard(abort_on_user_move, expected_cursor)
    if ov is not None:
        _audit("desktop.snap_window", False, slot=clean_slot, error_code=ov["error_code"])
        return ov
    if win32_ops is not None:
        res = win32_ops.snap(slot=clean_slot, hwnd=hwnd, pid=pid, title_contains=title_contains)
        _audit("desktop.snap_window", bool(res.get("ok")), slot=clean_slot, hwnd=str(hwnd or ""))
        return res
    target_h, info = _resolve_hwnd(hwnd=hwnd, pid=pid, title_contains=title_contains)
    if target_h is None:
        _audit("desktop.snap_window", False, slot=clean_slot, title=title_contains, error_code=info.get("error_code"))
        return {"ok": False, **info}

    import ctypes
    import ctypes.wintypes as wt

    user32 = ctypes.windll.user32
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    if clean_slot == "max":
        user32.ShowWindow(wt.HWND(target_h), 3)  # SW_MAXIMIZE
        _audit("desktop.snap_window", True, hwnd=str(target_h), slot=clean_slot)
        return {"ok": True, "hwnd": str(target_h), "slot": clean_slot}
    if clean_slot == "min":
        user32.ShowWindow(wt.HWND(target_h), 6)  # SW_MINIMIZE
        _audit("desktop.snap_window", True, hwnd=str(target_h), slot=clean_slot)
        return {"ok": True, "hwnd": str(target_h), "slot": clean_slot}
    if clean_slot == "restore":
        user32.ShowWindow(wt.HWND(target_h), 9)  # SW_RESTORE
        _audit("desktop.snap_window", True, hwnd=str(target_h), slot=clean_slot)
        return {"ok": True, "hwnd": str(target_h), "slot": clean_slot}

    wl, wt_y, ww, wh = work_area_bounds()
    hw, hh = max(120, ww // 2), max(80, wh // 2)
    rects = {
        "left": (wl, wt_y, hw, wh),
        "right": (wl + hw, wt_y, ww - hw, wh),
        "top": (wl, wt_y, ww, hh),
        "bottom": (wl, wt_y + hh, ww, wh - hh),
    }
    rx, ry, rw, rh = rects[clean_slot]
    res = move_window(hwnd=target_h, x=rx, y=ry, w=rw, h=rh, abort_on_user_move=False)
    _audit("desktop.snap_window", bool(res.get("ok")), hwnd=str(target_h), slot=clean_slot, x=rx, y=ry, w=rw, h=rh)
    return {**res, "slot": clean_slot}


def close_window(
    *,
    hwnd: int | str | None = None,
    pid: int | None = None,
    title_contains: str | None = None,
    abort_on_user_move: bool = True,
    expected_cursor: tuple[int, int] | None = None,
    win32_ops: Any = None,
) -> dict[str, Any]:
    """Request graceful close via WM_CLOSE only (never force-kills processes)."""
    if sys.platform != "win32" and win32_ops is None:
        return {"ok": False, "error_code": "windows_only"}
    ov = _check_override_guard(abort_on_user_move, expected_cursor)
    if ov is not None:
        _audit("desktop.close_window", False, error_code=ov["error_code"])
        return ov
    if win32_ops is not None:
        res = win32_ops.close(hwnd=hwnd, pid=pid, title_contains=title_contains)
        _audit("desktop.close_window", bool(res.get("ok")), hwnd=str(hwnd or ""), method="WM_CLOSE")
        return res
    target_h, info = _resolve_hwnd(hwnd=hwnd, pid=pid, title_contains=title_contains)
    if target_h is None:
        _audit("desktop.close_window", False, title=title_contains, error_code=info.get("error_code"))
        return {"ok": False, **info}
    import ctypes
    import ctypes.wintypes as wt

    WM_CLOSE = 0x0010
    user32 = ctypes.windll.user32
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    ok = bool(user32.PostMessageW(wt.HWND(target_h), WM_CLOSE, 0, 0))
    _audit("desktop.close_window", ok, hwnd=str(target_h), title=info.get("title"), method="WM_CLOSE")
    if not ok:
        return {"ok": False, "error_code": "close_failed", "hwnd": str(target_h)}
    return {"ok": True, "hwnd": str(target_h), "method": "WM_CLOSE"}


def capture_screen(out_path: Path) -> dict[str, Any]:
    """Capture the primary screen to a PNG file using built-in .NET System.Drawing."""
    if sys.platform != "win32":
        return {"ok": False, "error_code": "windows_only"}
    out_path = Path(out_path).resolve()
    if out_path.drive and out_path.drive.upper() == "C:":
        return {"ok": False, "error_code": "forbidden_c_drive"}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ps_path = _ps_quote(str(out_path))
    script = _PS_DPI_PREAMBLE + rf"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$primary = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$bmp = New-Object System.Drawing.Bitmap $primary.Width, $primary.Height
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($primary.Location, [System.Drawing.Point]::Empty, $primary.Size)
$bmp.Save('{ps_path}', [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose()
$bmp.Dispose()
@{{
  width = [int]$primary.Width
  height = [int]$primary.Height
  left = [int]$primary.Left
  top = [int]$primary.Top
}} | ConvertTo-Json -Compress
"""
    rc, out, _ = _run_ps(script, timeout_s=8.0)
    if rc != 0 or not out_path.is_file():
        return {"ok": False, "error_code": "capture_failed"}
    meta = {"width": 0, "height": 0, "left": 0, "top": 0}
    try:
        parsed = json.loads(out)
        if isinstance(parsed, dict):
            meta.update(parsed)
    except json.JSONDecodeError:
        pass
    return {
        "ok": True,
        "path": str(out_path),
        "bytes": out_path.stat().st_size,
        "width": int(meta.get("width", 0)),
        "height": int(meta.get("height", 0)),
        "ts": int(time.time()),
    }


def open_app(target: str) -> dict[str, Any]:
    """Launch a desktop app/game by shortcut name or explicit executable path."""
    raw = str(target or "").strip()
    if not raw or len(raw) > 260:
        return {"ok": False, "error_code": "invalid_target"}
    if any(ch in raw for ch in ("\r", "\n", ";", "|", "&", "`", "$")):
        return {"ok": False, "error_code": "invalid_characters"}

    key = raw.lower()
    if key in _ALLOWED_SHORTCUT_APPS:
        exe = _ALLOWED_SHORTCUT_APPS[key]
    elif key.startswith("steam://"):
        exe = raw
    else:
        p = Path(raw)
        if p.suffix.lower() not in (".exe", ".lnk") or not p.is_file():
            return {"ok": False, "error_code": "app_not_found"}
        exe = str(p.resolve())

    ps_exe = _ps_quote(exe)
    script = f"Start-Process -FilePath '{ps_exe}'; 'OK'"
    rc, _, _ = _run_ps(script, timeout_s=6.0)
    ok = rc == 0
    _audit("desktop.open_app", ok, target=raw, error_code=None if ok else "launch_failed")
    if not ok:
        return {"ok": False, "error_code": "launch_failed"}
    return {"ok": True, "launched": raw}


def open_url(url: str) -> dict[str, Any]:
    """Open an http/https/steam URL in the default browser or handler."""
    raw = str(url or "").strip()
    low = raw.lower()
    if not raw or len(raw) > 2048 or any(ch in raw for ch in ("\r", "\n", ";", "|", "&", "`", "$", "'")):
        return {"ok": False, "error_code": "invalid_url"}
    if not (low.startswith("http://") or low.startswith("https://") or low.startswith("steam://")):
        return {"ok": False, "error_code": "invalid_scheme"}
    ps_url = _ps_quote(raw)
    script = f"Start-Process '{ps_url}'; 'OK'"
    rc, _, _ = _run_ps(script, timeout_s=6.0)
    ok = rc == 0
    _audit("desktop.open_url", ok, url=_redact_url_for_audit(raw), error_code=None if ok else "open_failed")
    if not ok:
        return {"ok": False, "error_code": "open_failed"}
    return {"ok": True, "opened": raw}


def _ps_title_match_expr(title_contains: str) -> str:
    """Safe literal case-insensitive substring expression (exact Unicode, no breakout)."""
    expr = _ps_b64_expr(title_contains.strip())
    return f"($_.MainWindowTitle.IndexOf({expr}, [System.StringComparison]::OrdinalIgnoreCase) -ge 0)"


def focus_window(
    pid: int | None = None,
    title_contains: str | None = None,
    *,
    hwnd: int | str | None = None,
    ps_runner=None,
) -> dict[str, Any]:
    """Bring an open desktop window/dialog to the foreground by HWND, PID, or title substring."""
    if sys.platform != "win32" and ps_runner is None:
        return {"ok": False, "error_code": "windows_only"}
    hwnd_str = str(hwnd).strip() if hwnd is not None else ""
    has_hwnd = hwnd_str.isdigit() and int(hwnd_str) > 0
    if not has_hwnd and pid is None and not (title_contains and title_contains.strip()):
        return {"ok": False, "error_code": "missing_target"}

    if has_hwnd:
        script = rf"""
Add-Type -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd); [DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr hWnd, int nCmdShow); [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr hWnd);' -Name Win32Focus -Namespace Elora -ErrorAction SilentlyContinue
$h = [IntPtr]::new([long]{int(hwnd_str)})
if (-not [Elora.Win32Focus]::IsWindow($h)) {{ 'NOT_FOUND'; exit 2 }}
[Elora.Win32Focus]::ShowWindowAsync($h, 9) | Out-Null
[Elora.Win32Focus]::SetForegroundWindow($h) | Out-Null
@{{ hwnd = [string]$h }} | ConvertTo-Json -Compress
"""
    else:
        if pid is not None:
            p_int = strict_int(pid)
            if p_int is None or p_int <= 0:
                return {"ok": False, "error_code": "invalid_pid"}
            cond = f"$_.Id -eq {p_int}"
        else:
            cond = _ps_title_match_expr(title_contains or "")

        script = rf"""
$p = Get-Process | Where-Object {{ $_.MainWindowHandle -ne 0 -and ({cond}) }} | Select-Object -First 1
if (-not $p) {{ 'NOT_FOUND'; exit 2 }}
Add-Type -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd); [DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr hWnd, int nCmdShow);' -Name Win32Focus -Namespace Elora -ErrorAction SilentlyContinue
[Elora.Win32Focus]::ShowWindowAsync($p.MainWindowHandle, 9) | Out-Null
[Elora.Win32Focus]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
@{{ pid = [int]$p.Id; process = [string]$p.ProcessName; title = [string]$p.MainWindowTitle; hwnd = [string]$p.MainWindowHandle }} | ConvertTo-Json -Compress
"""
    rc, out, err = (ps_runner or _run_ps)(script, timeout_s=6.0)
    if rc == 2 or out == "NOT_FOUND":
        _audit("desktop.focus", False, pid=pid, title=title_contains, error_code="window_not_found")
        return {"ok": False, "error_code": "window_not_found"}
    if rc != 0:
        code, detail = _sanitize_ps_error(rc, err)
        _audit("desktop.focus", False, pid=pid, title=title_contains, error_code=code)
        return {"ok": False, "error_code": code, "detail": detail}
    info: dict[str, Any] = {}
    try:
        info = json.loads(out)
    except json.JSONDecodeError:
        pass
    _audit("desktop.focus", True, pid=info.get("pid"), title=info.get("title"))
    return {"ok": True, "window": info}


# ---------------------------------------------------------------------------
# Coordinate click, typing, keys (with override guards + audit trail)
# ---------------------------------------------------------------------------


def click_screen(
    x: int,
    y: int,
    *,
    button: str = "left",
    double: bool = False,
    abort_on_user_move: bool = True,
    expected_cursor: tuple[int, int] | None = None,
    threshold_px: int = _DEFAULT_OVERRIDE_THRESHOLD_PX,
    cursor_fn=None,
    bounds: tuple[int, int, int, int] | None = None,
    _audit_enabled: bool = True,
) -> dict[str, Any]:
    """Move cursor to virtual-desktop coordinates and click.

    - Supports negative coordinates on multi-monitor layouts.
    - Rejects bool/float coordinates strictly.
    - Checks ``expected_cursor`` before moving and checks cursor position after
      ``SetCursorPos`` (and between double-clicks), failing closed on query error.
    - Verifies ``SetCursorPos`` succeeded so UIPI blocks report
      ``cursor_move_failed`` instead of a false ``user_override``.
    - Wraps mouse down/up in ``try/finally`` so buttons never stick down.
    """
    if sys.platform != "win32":
        return {"ok": False, "error_code": "windows_only"}
    xi = strict_int(x)
    yi = strict_int(y)
    if xi is None or yi is None:
        return {"ok": False, "error_code": "invalid_coordinates"}
    if not _coords_in_bounds(xi, yi, bounds=bounds):
        return {"ok": False, "error_code": "invalid_coordinates"}
    if button not in ("left", "right"):
        return {"ok": False, "error_code": "invalid_button"}

    user32, _ = _init_win32()
    if user32 is None:
        return {"ok": False, "error_code": "windows_only"}

    if abort_on_user_move and expected_cursor is not None:
        ovr = check_user_override(expected_cursor, threshold_px=threshold_px, cursor_fn=cursor_fn)
        if ovr.get("override"):
            if _audit_enabled:
                _audit("desktop.click", False, x=xi, y=yi, button=button, error_code="user_override")
            return {"ok": False, "error_code": "user_override", **ovr}

    try:
        if not user32.SetCursorPos(xi, yi):
            if _audit_enabled:
                _audit("desktop.click", False, x=xi, y=yi, button=button, error_code="cursor_move_failed")
            return {"ok": False, "error_code": "cursor_move_failed"}
        _mark_synthetic_input()

        down_flag, up_flag = (0x0002, 0x0004) if button == "left" else (0x0008, 0x0010)
        clicks = 2 if double else 1
        for i in range(clicks):
            if abort_on_user_move:
                ovr = check_user_override((xi, yi), threshold_px=threshold_px, cursor_fn=cursor_fn)
                if ovr.get("override"):
                    if _audit_enabled:
                        _audit("desktop.click", False, x=xi, y=yi, button=button, error_code="user_override", clicks_completed=i)
                    return {"ok": False, "error_code": "user_override", "clicks_completed": i, **ovr}
            button_is_down = False
            try:
                user32.mouse_event(down_flag, 0, 0, 0, 0)
                button_is_down = True
                _mark_synthetic_input()
                time.sleep(0.03)
            finally:
                if button_is_down:
                    user32.mouse_event(up_flag, 0, 0, 0, 0)
                    _mark_synthetic_input()
            if double and i == 0:
                time.sleep(0.06)

        if _audit_enabled:
            _audit("desktop.click", True, x=xi, y=yi, button=button, double=bool(double))
        return {"ok": True, "x": xi, "y": yi, "button": button, "double": bool(double)}
    except Exception as exc:
        err = type(exc).__name__
        if _audit_enabled:
            _audit("desktop.click", False, x=xi, y=yi, button=button, error_code=err)
        return {"ok": False, "error_code": err}


def type_text(
    text: str,
    *,
    press_enter: bool = False,
    abort_on_user_input: bool = False,
    min_idle_ms: int = 200,
) -> dict[str, Any]:
    """Type literal text into the focused window via Windows SendKeys."""
    if sys.platform != "win32":
        return {"ok": False, "error_code": "windows_only"}
    raw = str(text or "")
    if not raw or len(raw) > 500:
        return {"ok": False, "error_code": "invalid_text"}
    if abort_on_user_input:
        ovr = check_user_override(min_idle_ms=min_idle_ms)
        if ovr.get("override"):
            _audit("desktop.type", False, chars=len(raw), error_code="user_override")
            return {"ok": False, "error_code": "user_override", **ovr}

    escaped = []
    for ch in raw:
        if ch in "+^%~(){}[]":
            escaped.append("{" + ch + "}")
        elif ch == "\r":
            continue
        elif ch == "\n":
            escaped.append("{ENTER}")
        else:
            escaped.append(ch)
    send_str = "".join(escaped) + ("{ENTER}" if press_enter else "")
    ps_str = _ps_quote(send_str)
    script = f"Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.SendKeys]::SendWait('{ps_str}'); 'OK'"
    rc, _, _ = _run_ps(script, timeout_s=6.0)
    _mark_synthetic_input()
    ok = rc == 0
    _audit("desktop.type", ok, chars=len(raw), enter=bool(press_enter), error_code=None if ok else "type_failed")
    if not ok:
        return {"ok": False, "error_code": "type_failed"}
    return {"ok": True, "chars": len(raw), "enter": bool(press_enter)}


def send_key(
    combo: str,
    *,
    abort_on_user_input: bool = False,
    min_idle_ms: int = 200,
) -> dict[str, Any]:
    """Send an allowlisted hotkey/key name (e.g. enter, esc, tab, alt+tab, ctrl+s)."""
    if sys.platform != "win32":
        return {"ok": False, "error_code": "windows_only"}
    mapping = {
        "enter": "{ENTER}",
        "esc": "{ESC}",
        "escape": "{ESC}",
        "tab": "{TAB}",
        "space": " ",
        "backspace": "{BACKSPACE}",
        "up": "{UP}",
        "down": "{DOWN}",
        "left": "{LEFT}",
        "right": "{RIGHT}",
        "alt+tab": "%{TAB}",
        "alt+f4": "%{F4}",
        "ctrl+c": "^c",
        "ctrl+v": "^v",
        "ctrl+s": "^s",
        "ctrl+a": "^a",
    }
    key = str(combo or "").strip().lower()
    if key not in mapping:
        return {"ok": False, "error_code": "unsupported_key"}
    if abort_on_user_input:
        ovr = check_user_override(min_idle_ms=min_idle_ms)
        if ovr.get("override"):
            _audit("desktop.key", False, key=key, error_code="user_override")
            return {"ok": False, "error_code": "user_override", **ovr}

    ps_str = mapping[key].replace("'", "''")
    script = f"Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.SendKeys]::SendWait('{ps_str}'); 'OK'"
    rc, _, _ = _run_ps(script, timeout_s=6.0)
    _mark_synthetic_input()
    ok = rc == 0
    _audit("desktop.key", ok, key=key, error_code=None if ok else "key_failed")
    if not ok:
        return {"ok": False, "error_code": "key_failed"}
    return {"ok": True, "key": key}


# ---------------------------------------------------------------------------
# Windows UI Automation tree reading, matching, invoking & safe clicking
# ---------------------------------------------------------------------------


def _normalize_control_type(raw: str) -> str:
    val = str(raw or "").strip()
    if val.startswith("ControlType."):
        val = val.split(".", 1)[1]
    return val


def _canonical_uia_control_type(raw: str | None) -> str:
    if not raw:
        return ""
    norm = _normalize_control_type(raw).lower()
    return _CONTROL_TYPE_MAP.get(norm, "")


def _parse_finite_coord(val: Any) -> int | None:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return int(round(num))


def parse_ui_tree_json(raw: str) -> dict[str, Any]:
    """Parse UI Automation PowerShell JSON output into a bounded normalized dict."""
    text = str(raw or "").strip()
    if not text:
        return {"ok": False, "error_code": "empty_uia_output", "elements": []}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {"ok": False, "error_code": "invalid_uia_json", "elements": []}
    if not isinstance(data, dict):
        return {"ok": False, "error_code": "invalid_uia_payload", "elements": []}
    if data.get("error"):
        err_tok = _NON_WORD_RE.sub("_", str(data["error"]).strip().lower()).strip("_") or "uia_failed"
        return {"ok": False, "error_code": err_tok[:48], "elements": []}

    raw_items = data.get("elements") or []
    if isinstance(raw_items, dict):
        raw_items = [raw_items]
    elements: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        rect = item.get("rect") if isinstance(item.get("rect"), dict) else {}
        left = _parse_finite_coord(rect.get("left"))
        top = _parse_finite_coord(rect.get("top"))
        right = _parse_finite_coord(rect.get("right"))
        bottom = _parse_finite_coord(rect.get("bottom"))
        if left is None or top is None or right is None or bottom is None:
            continue
        if right <= left or bottom <= top:
            continue
        elements.append(
            {
                "name": _truncate(item.get("name"), _MAX_FIELD_CHARS),
                "control_type": _normalize_control_type(str(item.get("control_type") or "")),
                "automation_id": _truncate(item.get("automation_id"), _MAX_ID_CHARS),
                "enabled": bool(item.get("enabled", True)),
                "rect": {
                    "left": left,
                    "top": top,
                    "right": right,
                    "bottom": bottom,
                    "cx": (left + right) // 2,
                    "cy": (top + bottom) // 2,
                },
            }
        )
    window = data.get("window") if isinstance(data.get("window"), dict) else {}
    return {
        "ok": True,
        "window": {
            "pid": window.get("pid"),
            "process": _truncate(window.get("process"), _MAX_ID_CHARS),
            "title": _truncate(window.get("title"), _MAX_FIELD_CHARS),
            "hwnd": str(window.get("hwnd") or ""),
        },
        "count": len(elements),
        "truncated": bool(data.get("truncated", False)),
        "elements": elements,
    }


def _rect_area(element: dict[str, Any]) -> int:
    rect = element.get("rect") or {}
    return max(0, int(rect.get("right", 0)) - int(rect.get("left", 0))) * max(
        0, int(rect.get("bottom", 0)) - int(rect.get("top", 0))
    )


def match_ui_element(
    elements: list[dict[str, Any]],
    name: str,
    *,
    control_type: str | None = None,
    exact: bool = False,
) -> dict[str, Any] | None:
    """Find the best matching UI element by name or automation_id."""
    needle = str(name or "").strip().lower()
    if not needle:
        return None
    want_type = _normalize_control_type(control_type).lower() if control_type else ""
    candidates = [
        el
        for el in elements
        if el.get("enabled", True)
        and (not want_type or str(el.get("control_type") or "").lower() == want_type)
    ]
    for el in candidates:
        if str(el.get("name") or "").strip().lower() == needle:
            return el
    for el in candidates:
        if str(el.get("automation_id") or "").strip().lower() == needle:
            return el
    if exact:
        return None
    partial = [el for el in candidates if needle in str(el.get("name") or "").lower()]
    if not partial:
        return None
    partial.sort(
        key=lambda el: (
            0 if str(el.get("control_type") or "").lower() in _INTERACTIVE_CONTROL_TYPES else 1,
            _rect_area(el),
        )
    )
    return partial[0]


def _build_ui_tree_script(
    *,
    pid: int | None = None,
    title_contains: str | None = None,
    control_type: str | None = None,
    max_elements: int = 60,
) -> str:
    cap = clamp_max_elements(max_elements)
    canonical_ct = _canonical_uia_control_type(control_type)

    if pid is not None:
        p_int = strict_int(pid)
        target_block = rf"""
$proc = Get-Process -Id {p_int} -ErrorAction SilentlyContinue | Where-Object {{ $_.MainWindowHandle -ne 0 }} | Select-Object -First 1
if (-not $proc -or $proc.MainWindowHandle -eq 0) {{ (@{{ error = 'window_not_found' }} | ConvertTo-Json -Compress); exit 0 }}
$hwnd = $proc.MainWindowHandle
"""
    elif title_contains and title_contains.strip():
        match_expr = _ps_title_match_expr(title_contains)
        target_block = rf"""
$proc = Get-Process | Where-Object {{ $_.MainWindowHandle -ne 0 -and {match_expr} }} | Select-Object -First 1
if (-not $proc -or $proc.MainWindowHandle -eq 0) {{ (@{{ error = 'window_not_found' }} | ConvertTo-Json -Compress); exit 0 }}
$hwnd = $proc.MainWindowHandle
"""
    else:
        target_block = r"""
Add-Type -MemberDefinition '[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow(); [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);' -Name Win32UiaFg -Namespace Elora -ErrorAction SilentlyContinue
$fg = [Elora.Win32UiaFg]::GetForegroundWindow()
if ($fg -eq [IntPtr]::Zero) { (@{ error = 'no_foreground_window' } | ConvertTo-Json -Compress); exit 0 }
[uint32]$fgPid = 0
[void][Elora.Win32UiaFg]::GetWindowThreadProcessId($fg, [ref]$fgPid)
$proc = Get-Process -Id $fgPid -ErrorAction SilentlyContinue
$hwnd = $fg
"""

    ct_cond_block = ""
    if canonical_ct:
        ct_cond_block = rf"""
$condType = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::{canonical_ct})
$cond = New-Object System.Windows.Automation.AndCondition($cond, $condType)
"""

    return _PS_DPI_PREAMBLE + rf"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
{target_block}
$root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
$condEnabled = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::IsEnabledProperty, $true)
$condOnscreen = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::IsOffscreenProperty, $false)
$cond = New-Object System.Windows.Automation.AndCondition($condEnabled, $condOnscreen)
{ct_cond_block}
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
$maxOut = {cap}
$maxScan = {_MAX_SCAN_ELEMENTS}
$maxField = {_MAX_FIELD_CHARS}
$maxId = {_MAX_ID_CHARS}
$items = New-Object System.Collections.ArrayList
$truncated = $false
$i = 0
foreach ($el in $all) {{
  $i++
  if ($i -gt $maxScan -or $items.Count -ge $maxOut) {{ $truncated = $true; break }}
  try {{
    $c = $el.Current
    $nm = [string]$c.Name
    $aid = [string]$c.AutomationId
    if (-not $nm.Trim() -and -not $aid.Trim()) {{ continue }}
    $r = $c.BoundingRectangle
    if ([double]::IsInfinity($r.Left) -or [double]::IsNaN($r.Left) -or
        [double]::IsInfinity($r.Top) -or [double]::IsNaN($r.Top) -or
        [double]::IsInfinity($r.Right) -or [double]::IsNaN($r.Right) -or
        [double]::IsInfinity($r.Bottom) -or [double]::IsNaN($r.Bottom) -or
        $r.Width -le 0 -or $r.Height -le 0) {{ continue }}
    $ct = [string]$c.ControlType.ProgrammaticName
    if ($ct.StartsWith('ControlType.')) {{ $ct = $ct.Substring(12) }}
    if ($nm.Length -gt $maxField) {{ $nm = $nm.Substring(0, $maxField) }}
    if ($aid.Length -gt $maxId) {{ $aid = $aid.Substring(0, $maxId) }}
    [void]$items.Add(@{{
      name = $nm
      control_type = $ct
      automation_id = $aid
      enabled = [bool]$c.IsEnabled
      rect = @{{
        left = [int][math]::Round($r.Left)
        top = [int][math]::Round($r.Top)
        right = [int][math]::Round($r.Right)
        bottom = [int][math]::Round($r.Bottom)
      }}
    }})
  }} catch {{ continue }}
}}
$title = [string]$root.Current.Name
if ($title.Length -gt $maxField) {{ $title = $title.Substring(0, $maxField) }}
$outObj = @{{
  window = @{{
    pid = if ($proc) {{ [int]$proc.Id }} else {{ $null }}
    process = if ($proc) {{ [string]$proc.ProcessName }} else {{ '' }}
    title = $title
    hwnd = [string]$hwnd
  }}
  truncated = $truncated
  elements = @($items.ToArray())
}}
$outObj | ConvertTo-Json -Depth 4 -Compress
"""


def ui_tree(
    pid: int | None = None,
    title_contains: str | None = None,
    *,
    control_type: str | None = None,
    max_elements: int = 60,
    ps_runner=None,
) -> dict[str, Any]:
    """Read visible enabled Windows UI Automation elements for a window."""
    if sys.platform != "win32" and ps_runner is None:
        return {"ok": False, "error_code": "windows_only", "elements": []}
    if pid is not None and (strict_int(pid) is None or int(pid) <= 0):
        return {"ok": False, "error_code": "invalid_pid", "elements": []}
    if control_type and not _canonical_uia_control_type(control_type):
        return {"ok": False, "error_code": "invalid_control_type", "elements": []}

    _init_win32()
    script = _build_ui_tree_script(
        pid=pid,
        title_contains=title_contains,
        control_type=control_type,
        max_elements=max_elements,
    )
    runner = ps_runner or _run_ps
    rc, out, err = runner(script, timeout_s=12.0)
    if rc != 0 or not out:
        code, detail = _sanitize_ps_error(rc, err)
        _audit("desktop.ui_tree", False, pid=pid, title=title_contains, error_code=code)
        return {"ok": False, "error_code": code, "detail": detail, "elements": []}
    parsed = parse_ui_tree_json(out)
    win = parsed.get("window") or {}
    _audit(
        "desktop.ui_tree",
        bool(parsed.get("ok")),
        pid=win.get("pid"),
        title=win.get("title"),
        count=parsed.get("count", 0),
        error_code=None if parsed.get("ok") else parsed.get("error_code"),
    )
    return parsed


def invoke_element(
    name: str,
    *,
    automation_id: str | None = None,
    control_type: str | None = None,
    pid: int | None = None,
    hwnd: int | str | None = None,
    title_contains: str | None = None,
    exact: bool = False,
    ps_runner=None,
) -> dict[str, Any]:
    """Invoke a named UIA element directly via Invoke/Toggle/SelectionItem patterns."""
    if sys.platform != "win32" and ps_runner is None:
        return {"ok": False, "error_code": "windows_only"}
    needle = str(name or "").strip()
    aid_needle = str(automation_id or "").strip()
    if not needle and not aid_needle:
        return {"ok": False, "error_code": "missing_name"}
    canonical_ct = _canonical_uia_control_type(control_type)
    if control_type and not canonical_ct:
        return {"ok": False, "error_code": "invalid_control_type"}

    if hwnd is not None and str(hwnd).strip() != "":
        hwnd_str = str(hwnd).strip()
        if not hwnd_str.isdigit() or int(hwnd_str) <= 0:
            return {"ok": False, "error_code": "invalid_hwnd"}
        target_block = f"$hwnd = [IntPtr]::new([long]{int(hwnd_str)})"
    elif pid is not None and strict_int(pid) is not None and int(pid) > 0:
        target_block = rf"""
$proc = Get-Process -Id {int(pid)} -ErrorAction SilentlyContinue | Where-Object {{ $_.MainWindowHandle -ne 0 }} | Select-Object -First 1
if (-not $proc -or $proc.MainWindowHandle -eq 0) {{ (@{{ ok = $false; error_code = 'window_not_found' }} | ConvertTo-Json -Compress); exit 0 }}
$hwnd = $proc.MainWindowHandle
"""
    elif title_contains and title_contains.strip():
        match_expr = _ps_title_match_expr(title_contains)
        target_block = rf"""
$proc = Get-Process | Where-Object {{ $_.MainWindowHandle -ne 0 -and {match_expr} }} | Select-Object -First 1
if (-not $proc -or $proc.MainWindowHandle -eq 0) {{ (@{{ ok = $false; error_code = 'window_not_found' }} | ConvertTo-Json -Compress); exit 0 }}
$hwnd = $proc.MainWindowHandle
"""
    else:
        target_block = r"""
Add-Type -MemberDefinition '[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();' -Name Win32UiaInv -Namespace Elora -ErrorAction SilentlyContinue
$hwnd = [Elora.Win32UiaInv]::GetForegroundWindow()
if ($hwnd -eq [IntPtr]::Zero) { (@{ ok = $false; error_code = 'no_foreground_window' } | ConvertTo-Json -Compress); exit 0 }
"""

    escaped_name_expr = _ps_b64_expr(needle)
    escaped_aid_expr = _ps_b64_expr(aid_needle)
    exact_flag = "$true" if exact else "$false"
    ct_cond = ""
    if canonical_ct:
        ct_cond = rf"""
$condType = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::{canonical_ct})
$cond = New-Object System.Windows.Automation.AndCondition($cond, $condType)
"""

    script = _PS_DPI_PREAMBLE + rf"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
{target_block}
$root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
$condEnabled = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::IsEnabledProperty, $true)
$condOnscreen = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::IsOffscreenProperty, $false)
$cond = New-Object System.Windows.Automation.AndCondition($condEnabled, $condOnscreen)
{ct_cond}
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
$needle = ({escaped_name_expr}).ToLowerInvariant()
$aidNeedle = ({escaped_aid_expr}).ToLowerInvariant()
$exactOnly = {exact_flag}
$aidMatch = $null
$exactMatch = $null
$partial = $null
$i = 0
foreach ($el in $all) {{
  $i++
  if ($i -gt {_MAX_SCAN_ELEMENTS}) {{ break }}
  try {{
    $nm = ([string]$el.Current.Name).Trim().ToLowerInvariant()
    $aid = ([string]$el.Current.AutomationId).Trim().ToLowerInvariant()
    if ($aidNeedle -and $aid -eq $aidNeedle -and (-not $needle -or $nm -eq $needle)) {{ $aidMatch = $el; break }}
    if ($needle -and $nm -eq $needle -and -not $exactMatch) {{ $exactMatch = $el }}
    if (-not $exactOnly -and $needle -and -not $partial -and $nm.Contains($needle)) {{ $partial = $el }}
  }} catch {{ continue }}
}}
$target = if ($aidMatch) {{ $aidMatch }} elseif ($exactMatch) {{ $exactMatch }} else {{ $partial }}
if (-not $target) {{ (@{{ ok = $false; error_code = 'element_not_found' }} | ConvertTo-Json -Compress); exit 0 }}
$outName = [string]$target.Current.Name
if ($outName.Length -gt {_MAX_FIELD_CHARS}) {{ $outName = $outName.Substring(0, {_MAX_FIELD_CHARS}) }}
$pat = $null
if ($target.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pat)) {{
  $pat.Invoke()
  (@{{ ok = $true; method = 'uia_invoke'; name = $outName }} | ConvertTo-Json -Compress); exit 0
}}
if ($target.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$pat)) {{
  $pat.Toggle()
  (@{{ ok = $true; method = 'uia_toggle'; name = $outName }} | ConvertTo-Json -Compress); exit 0
}}
if ($target.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$pat)) {{
  $pat.Select()
  (@{{ ok = $true; method = 'uia_select'; name = $outName }} | ConvertTo-Json -Compress); exit 0
}}
(@{{ ok = $false; error_code = 'pattern_not_supported'; name = $outName }} | ConvertTo-Json -Compress)
"""
    runner = ps_runner or _run_ps
    rc, out, err = runner(script, timeout_s=10.0)
    if rc != 0 or not out:
        code, detail = _sanitize_ps_error(rc, err)
        return {"ok": False, "error_code": code, "detail": detail}
    try:
        res = json.loads(out)
    except json.JSONDecodeError:
        return {"ok": False, "error_code": "invalid_uia_json"}
    if not isinstance(res, dict):
        return {"ok": False, "error_code": "invalid_uia_payload"}
    if "name" in res:
        res["name"] = _truncate(res["name"], _MAX_FIELD_CHARS)
    _audit(
        "desktop.invoke_element",
        bool(res.get("ok")),
        name=res.get("name") or needle,
        method=res.get("method"),
        error_code=None if res.get("ok") else res.get("error_code"),
    )
    return res


def click_element(
    name: str,
    *,
    control_type: str | None = None,
    pid: int | None = None,
    title_contains: str | None = None,
    exact: bool = False,
    button: str = "left",
    double: bool = False,
    prefer_invoke: bool = True,
    auto_focus: bool = True,
    abort_on_user_move: bool = True,
    tree_fn=None,
    invoke_fn=None,
    focus_fn=None,
    owner_fn=None,
    click_fn=None,
    cursor_fn=None,
) -> dict[str, Any]:
    """Invoke or safely coordinate-click a named UI Automation element.

    - Validates inputs before calling ``ui_tree``.
    - When ``prefer_invoke=True`` (left single-click), tries UIA
      ``InvokePattern`` / ``TogglePattern`` / ``SelectionItemPattern`` first.
    - Before coordinate-clicking, focuses the target window if requested and
      verifies ``WindowFromPoint(cx, cy)`` matches the target window so an
      occluded/background window is never clicked by mistake.
    - Forwards ``cursor_fn`` cleanly into ``click_screen`` and logs to
      ``state/actions.jsonl``.
    """
    needle = str(name or "").strip()
    if not needle:
        return {"ok": False, "error_code": "missing_name"}
    if button not in ("left", "right"):
        return {"ok": False, "error_code": "invalid_button"}
    if control_type and not _canonical_uia_control_type(control_type):
        return {"ok": False, "error_code": "invalid_control_type"}

    start_pos: tuple[int, int] | None = None
    if abort_on_user_move:
        cur_start = (cursor_fn or get_cursor_pos)()
        if cur_start.get("ok"):
            start_pos = (int(cur_start["x"]), int(cur_start["y"]))

    tree = (tree_fn or ui_tree)(
        pid=pid,
        title_contains=title_contains,
        control_type=control_type,
        max_elements=120,
    )
    if not tree.get("ok"):
        code = str(tree.get("error_code") or "uia_failed")
        _audit("desktop.click_element", False, name=needle, error_code=code)
        return {"ok": False, "error_code": code, "window": tree.get("window")}

    el = match_ui_element(tree.get("elements") or [], needle, control_type=control_type, exact=exact)
    if not el:
        _audit("desktop.click_element", False, name=needle, error_code="element_not_found")
        return {
            "ok": False,
            "error_code": "element_not_found",
            "query": needle,
            "window": tree.get("window"),
            "scanned": tree.get("count", 0),
        }

    win = tree.get("window") or {}
    target_hwnd = win.get("hwnd") or None
    target_pid = strict_int(win.get("pid"))

    # 1. Preferred path: programmatic UIA Invoke/Toggle/SelectionItem (no cursor hijack).
    if prefer_invoke and button == "left" and not double:
        invoker = invoke_fn or (invoke_element if tree_fn is None else None)
        if invoker is not None:
            if abort_on_user_move and start_pos is not None:
                ovr = check_user_override(start_pos, cursor_fn=cursor_fn)
                if ovr.get("override"):
                    _audit("desktop.click_element", False, name=el.get("name") or needle, error_code="user_override")
                    return {"ok": False, "error_code": "user_override", "window": win, "element": el, **ovr}
            el_name = str(el.get("name") or needle)
            is_truncated = el_name.endswith("\u2026") and len(el_name) >= _MAX_FIELD_CHARS
            inv_query = el_name[:-1] if is_truncated else el_name
            inv_res = invoker(
                inv_query,
                automation_id=el.get("automation_id") or None,
                control_type=el.get("control_type") or control_type,
                pid=target_pid,
                hwnd=target_hwnd,
                title_contains=title_contains,
                exact=not is_truncated,
            )
            if inv_res.get("ok"):
                _audit(
                    "desktop.click_element",
                    True,
                    name=el.get("name") or needle,
                    method=inv_res.get("method", "uia_invoke"),
                    pid=target_pid,
                )
                return {"ok": True, "method": inv_res.get("method", "uia_invoke"), "window": win, "element": el}
            inv_err = str(inv_res.get("error_code") or "")
            if inv_err and inv_err != "pattern_not_supported":
                _audit("desktop.click_element", False, name=el.get("name") or needle, error_code=inv_err)
                return {"ok": False, "error_code": inv_err, "window": win, "element": el}

    # 2. Fallback path: verify foreground & unoccluded point before coordinate click.
    cx = int(el["rect"]["cx"])
    cy = int(el["rect"]["cy"])

    check_owner = owner_fn or verify_point_owner
    owner = check_owner(cx, cy, target_hwnd, expected_pid=target_pid)
    if not owner.get("ok") and auto_focus and (target_hwnd or target_pid is not None):
        f_res = (focus_fn or focus_window)(pid=target_pid, hwnd=target_hwnd)
        if f_res.get("ok"):
            time.sleep(0.08)
        owner = check_owner(cx, cy, target_hwnd, expected_pid=target_pid)
    if not owner.get("ok"):
        code = str(owner.get("error_code") or "target_occluded")
        _audit("desktop.click_element", False, name=el.get("name") or needle, x=cx, y=cy, error_code=code)
        return {"ok": False, "error_code": code, "window": win, "element": el, "owner": owner}

    click_res = (click_fn or click_screen)(
        cx,
        cy,
        button=button,
        double=double,
        abort_on_user_move=abort_on_user_move,
        expected_cursor=start_pos,
        cursor_fn=cursor_fn,
    )
    if not click_res.get("ok"):
        code = str(click_res.get("error_code") or "click_failed")
        _audit("desktop.click_element", False, name=el.get("name") or needle, x=cx, y=cy, error_code=code)
        return {"ok": False, "error_code": code, "window": win, "element": el, "click": click_res}

    _audit(
        "desktop.click_element",
        True,
        name=el.get("name") or needle,
        method="coordinate_click",
        x=cx,
        y=cy,
        pid=target_pid,
    )
    return {"ok": True, "method": "coordinate_click", "window": win, "element": el, "click": click_res}
