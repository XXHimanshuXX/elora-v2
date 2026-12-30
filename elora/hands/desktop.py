"""Zero-dependency Windows desktop hands & eyes (PowerShell/.NET, explicit user gate)."""

from __future__ import annotations

import base64
import ctypes
import json
import math
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

_CREATE_NO_WINDOW = 0x08000000
_DEFAULT_OVERRIDE_THRESHOLD_PX = 25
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


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def get_cursor_pos() -> dict[str, Any]:
    """Return current screen cursor position (Win32 GetCursorPos)."""
    if sys.platform != "win32":
        return {"ok": False, "error_code": "windows_only"}
    try:
        pt = _POINT()
        if not ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return {"ok": False, "error_code": "cursor_query_failed"}
        return {"ok": True, "x": int(pt.x), "y": int(pt.y)}
    except Exception as exc:
        return {"ok": False, "error_code": type(exc).__name__}


def get_last_input_age_ms() -> dict[str, Any]:
    """Return milliseconds elapsed since the last physical keyboard/mouse input."""
    if sys.platform != "win32":
        return {"ok": False, "error_code": "windows_only"}
    try:
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            return {"ok": False, "error_code": "last_input_failed"}
        tick = int(ctypes.windll.kernel32.GetTickCount64()) & 0xFFFFFFFF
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
) -> dict[str, Any]:
    """Detect whether the user physically moved the mouse or just interacted.

    Injectable ``cursor_fn`` and ``last_input_fn`` keep override detection
    unit-testable without moving the real cursor.
    """
    cur = (cursor_fn or get_cursor_pos)()
    age = (last_input_fn or get_last_input_age_ms)()
    if start_pos is not None and cur.get("ok"):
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
                "age_ms": age.get("age_ms") if age.get("ok") else None,
            }
    if min_idle_ms is not None and age.get("ok"):
        if int(age["age_ms"]) < max(0, int(min_idle_ms)):
            return {
                "override": True,
                "reason": "recent_input",
                "age_ms": int(age["age_ms"]),
                "cursor": {"x": int(cur["x"]), "y": int(cur["y"])} if cur.get("ok") else None,
            }
    return {
        "override": False,
        "cursor": {"x": int(cur["x"]), "y": int(cur["y"])} if cur.get("ok") else None,
        "age_ms": age.get("age_ms") if age.get("ok") else None,
    }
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


def _run_ps(script: str, timeout_s: float = 8.0) -> tuple[int, str, str]:
    if sys.platform != "win32":
        return 1, "", "windows_only"
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            creationflags=_CREATE_NO_WINDOW,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except OSError as exc:
        return 1, "", type(exc).__name__


def list_windows() -> list[dict[str, Any]]:
    """List visible top-level desktop windows with title, PID, and process name."""
    script = r"""
$items = Get-Process | Where-Object { $_.MainWindowHandle -ne 0 -and $_.MainWindowTitle } |
  Sort-Object ProcessName | Select-Object -First 40 | ForEach-Object {
    [pscustomobject]@{
      pid = $_.Id
      process = $_.ProcessName
      title = $_.MainWindowTitle
      hwnd = [string]$_.MainWindowHandle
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
    if isinstance(data, dict):
        return [data]
    return data if isinstance(data, list) else []


def capture_screen(out_path: Path) -> dict[str, Any]:
    """Capture the primary screen to a PNG file using built-in .NET System.Drawing."""
    if sys.platform != "win32":
        return {"ok": False, "error_code": "windows_only"}
    out_path = Path(out_path).resolve()
    if out_path.drive and out_path.drive.upper() == "C:":
        return {"ok": False, "error_code": "forbidden_c_drive"}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Use a single-quoted PowerShell literal with doubled single quotes.
    ps_path = str(out_path).replace("'", "''")
    script = rf"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$bounds = [System.Windows.Forms.SystemInformation]::VirtualScreen
$primary = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$bmp = New-Object System.Drawing.Bitmap $primary.Width, $primary.Height
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($primary.Location, [System.Drawing.Point]::Empty, $primary.Size)
$bmp.Save('{ps_path}', [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose()
$bmp.Dispose()
[pscustomobject]@{{
  width = $primary.Width
  height = $primary.Height
  left = $primary.Left
  top = $primary.Top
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
    else:
        # Allow explicit .exe or .lnk or steam:// URI only.
        if key.startswith("steam://"):
            exe = raw
        else:
            p = Path(raw)
            if p.suffix.lower() not in (".exe", ".lnk") or not p.is_file():
                return {"ok": False, "error_code": "app_not_found"}
            exe = str(p.resolve())

    ps_exe = exe.replace("'", "''")
    script = f"Start-Process -FilePath '{ps_exe}'; 'OK'"
    rc, _, _ = _run_ps(script, timeout_s=6.0)
    if rc != 0:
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
    ps_url = raw.replace("'", "''")
    script = f"Start-Process '{ps_url}'; 'OK'"
    rc, _, _ = _run_ps(script, timeout_s=6.0)
    if rc != 0:
        return {"ok": False, "error_code": "open_failed"}
    return {"ok": True, "opened": raw}


def focus_window(pid: int | None = None, title_contains: str | None = None) -> dict[str, Any]:
    """Bring an open desktop window to the foreground by PID or title substring."""
    if sys.platform != "win32":
        return {"ok": False, "error_code": "windows_only"}
    if pid is None and not (title_contains and title_contains.strip()):
        return {"ok": False, "error_code": "missing_target"}

    cond = (
        f"$_.Id -eq {int(pid)}"
        if pid is not None
        else f"$_.MainWindowTitle -like '*{title_contains.strip().replace(chr(39), chr(39)*2)}*'"
    )
    script = rf"""
$p = Get-Process | Where-Object {{ $_.MainWindowHandle -ne 0 -and ({cond}) }} | Select-Object -First 1
if (-not $p) {{ 'NOT_FOUND'; exit 2 }}
Add-Type -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd); [DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr hWnd, int nCmdShow);' -Name Win32Focus -Namespace Elora
[Elora.Win32Focus]::ShowWindowAsync($p.MainWindowHandle, 9) | Out-Null
[Elora.Win32Focus]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
[pscustomobject]@{{ pid = $p.Id; process = $p.ProcessName; title = $p.MainWindowTitle }} | ConvertTo-Json -Compress
"""
    rc, out, _ = _run_ps(script, timeout_s=6.0)
    if rc == 2 or out == "NOT_FOUND":
        return {"ok": False, "error_code": "window_not_found"}
    if rc != 0:
        return {"ok": False, "error_code": "focus_failed"}
    info: dict[str, Any] = {}
    try:
        info = json.loads(out)
    except json.JSONDecodeError:
        pass
    return {"ok": True, "window": info}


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
) -> dict[str, Any]:
    """Move cursor to exact screen coordinates and perform a mouse click.

    Yields immediately with ``error_code: "user_override"`` if the user moves
    the physical mouse away from ``expected_cursor`` (before moving) or away
    from the target ``(x, y)`` (just before clicking or between double-clicks).
    """
    if sys.platform != "win32":
        return {"ok": False, "error_code": "windows_only"}
    xi, yi = int(x), int(y)
    if xi < 0 or yi < 0 or xi > 10000 or yi > 10000:
        return {"ok": False, "error_code": "invalid_coordinates"}
    if button not in ("left", "right"):
        return {"ok": False, "error_code": "invalid_button"}
    if abort_on_user_move and expected_cursor is not None:
        ovr = check_user_override(expected_cursor, threshold_px=threshold_px, cursor_fn=cursor_fn)
        if ovr.get("override"):
            return {"ok": False, "error_code": "user_override", **ovr}
    try:
        user32 = ctypes.windll.user32
        user32.SetCursorPos(xi, yi)
        down_flag, up_flag = (0x0002, 0x0004) if button == "left" else (0x0008, 0x0010)
        clicks = 2 if double else 1
        for i in range(clicks):
            if abort_on_user_move:
                ovr = check_user_override((xi, yi), threshold_px=threshold_px, cursor_fn=cursor_fn)
                if ovr.get("override"):
                    return {"ok": False, "error_code": "user_override", "clicks_completed": i, **ovr}
            user32.mouse_event(down_flag, xi, yi, 0, 0)
            time.sleep(0.03)
            user32.mouse_event(up_flag, xi, yi, 0, 0)
            if double and i == 0:
                time.sleep(0.06)
        return {"ok": True, "x": xi, "y": yi, "button": button, "double": bool(double)}
    except Exception as exc:
        return {"ok": False, "error_code": type(exc).__name__}


def _normalize_control_type(raw: str) -> str:
    val = str(raw or "").strip()
    if val.startswith("ControlType."):
        val = val.split(".", 1)[1]
    return val


def parse_ui_tree_json(raw: str) -> dict[str, Any]:
    """Parse UI Automation PowerShell JSON output into a normalized structure."""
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
        return {"ok": False, "error_code": str(data["error"]), "elements": []}
    raw_items = data.get("elements") or []
    if isinstance(raw_items, dict):
        raw_items = [raw_items]
    elements: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        rect = item.get("rect") if isinstance(item.get("rect"), dict) else {}
        try:
            left = int(round(float(rect.get("left", 0))))
            top = int(round(float(rect.get("top", 0))))
            right = int(round(float(rect.get("right", 0))))
            bottom = int(round(float(rect.get("bottom", 0))))
        except (TypeError, ValueError):
            continue
        if right <= left or bottom <= top:
            continue
        elements.append(
            {
                "name": str(item.get("name") or "").strip(),
                "control_type": _normalize_control_type(str(item.get("control_type") or "")),
                "automation_id": str(item.get("automation_id") or "").strip(),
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
            "process": str(window.get("process") or ""),
            "title": str(window.get("title") or ""),
            "hwnd": str(window.get("hwnd") or ""),
        },
        "count": len(elements),
        "truncated": bool(data.get("truncated", False)),
        "elements": elements,
    }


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
    # 1. Exact name match
    for el in candidates:
        if str(el.get("name") or "").strip().lower() == needle:
            return el
    # 2. Exact automation_id match
    for el in candidates:
        if str(el.get("automation_id") or "").strip().lower() == needle:
            return el
    if exact:
        return None
    # 3. Substring name match, preferring interactive control types and smaller boxes
    partial = [el for el in candidates if needle in str(el.get("name") or "").lower()]
    if not partial:
        return None
    partial.sort(
        key=lambda el: (
            0 if str(el.get("control_type") or "").lower() in _INTERACTIVE_CONTROL_TYPES else 1,
            (el["rect"]["right"] - el["rect"]["left"]) * (el["rect"]["bottom"] - el["rect"]["top"]),
        )
    )
    return partial[0]


def ui_tree(
    pid: int | None = None,
    title_contains: str | None = None,
    *,
    control_type: str | None = None,
    max_elements: int = 60,
) -> dict[str, Any]:
    """Read visible enabled Windows UI Automation elements for a window.

    When both ``pid`` and ``title_contains`` are omitted, inspects the current
    foreground window.
    """
    if sys.platform != "win32":
        return {"ok": False, "error_code": "windows_only", "elements": []}
    cap = max(1, min(200, int(max_elements)))
    want_type = _normalize_control_type(control_type).replace("'", "''") if control_type else ""
    if pid is not None:
        target_block = f"$proc = Get-Process -Id {int(pid)} -ErrorAction SilentlyContinue | Where-Object {{ $_.MainWindowHandle -ne 0 }} | Select-Object -First 1"
    elif title_contains and title_contains.strip():
        pat = title_contains.strip().replace("'", "''")
        target_block = f"$proc = Get-Process | Where-Object {{ $_.MainWindowHandle -ne 0 -and $_.MainWindowTitle -like '*{pat}*' }} | Select-Object -First 1"
    else:
        target_block = r"""
Add-Type -MemberDefinition '[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow(); [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);' -Name Win32UiaFg -Namespace Elora -ErrorAction SilentlyContinue
$fg = [Elora.Win32UiaFg]::GetForegroundWindow()
if ($fg -eq [IntPtr]::Zero) { (@{ error = 'no_foreground_window' } | ConvertTo-Json -Compress); exit 0 }
[uint32]$fgPid = 0
[void][Elora.Win32UiaFg]::GetWindowThreadProcessId($fg, [ref]$fgPid)
$proc = Get-Process -Id $fgPid -ErrorAction SilentlyContinue
"""
    script = rf"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
{target_block}
if (-not $proc -or $proc.MainWindowHandle -eq 0) {{
  (@{{ error = 'window_not_found' }} | ConvertTo-Json -Compress); exit 0
}}
$hwnd = $proc.MainWindowHandle
if ($fg -and $fg -ne [IntPtr]::Zero) {{ $hwnd = $fg }}
$root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
$condEnabled = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::IsEnabledProperty, $true)
$condOnscreen = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::IsOffscreenProperty, $false)
$cond = New-Object System.Windows.Automation.AndCondition($condEnabled, $condOnscreen)
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
$wantType = '{want_type}'.ToLowerInvariant()
$maxOut = {cap}
$maxScan = 800
$items = New-Object System.Collections.ArrayList
$truncated = $false
$i = 0
foreach ($el in $all) {{
  $i++
  if ($i -gt $maxScan -or $items.Count -ge $maxOut) {{ $truncated = $true; break }}
  try {{
    $c = $el.Current
    $ct = [string]$c.ControlType.ProgrammaticName
    if ($ct.StartsWith('ControlType.')) {{ $ct = $ct.Substring(12) }}
    if ($wantType -and $ct.ToLowerInvariant() -ne $wantType) {{ continue }}
    $nm = [string]$c.Name
    $aid = [string]$c.AutomationId
    if (-not $nm.Trim() -and -not $aid.Trim()) {{ continue }}
    $r = $c.BoundingRectangle
    if ([double]::IsInfinity($r.Left) -or [double]::IsNaN($r.Left) -or $r.Width -le 0 -or $r.Height -le 0) {{ continue }}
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
$outObj = @{{
  window = @{{
    pid = [int]$proc.Id
    process = [string]$proc.ProcessName
    title = [string]$root.Current.Name
    hwnd = [string]$hwnd
  }}
  truncated = $truncated
  elements = @($items.ToArray())
}}
$outObj | ConvertTo-Json -Depth 4 -Compress
"""
    rc, out, err = _run_ps(script, timeout_s=12.0)
    if rc != 0 or not out:
        return {"ok": False, "error_code": err or "uia_failed", "elements": []}
    return parse_ui_tree_json(out)


def click_element(
    name: str,
    *,
    control_type: str | None = None,
    pid: int | None = None,
    title_contains: str | None = None,
    exact: bool = False,
    button: str = "left",
    double: bool = False,
    abort_on_user_move: bool = True,
    tree_fn=None,
    click_fn=None,
    cursor_fn=None,
) -> dict[str, Any]:
    """Find a named UI Automation element and click its bounding-box center."""
    needle = str(name or "").strip()
    if not needle:
        return {"ok": False, "error_code": "missing_name"}
    cur_start = (cursor_fn or get_cursor_pos)()
    start_pos = (int(cur_start["x"]), int(cur_start["y"])) if cur_start.get("ok") else None
    tree = (tree_fn or ui_tree)(
        pid=pid,
        title_contains=title_contains,
        control_type=control_type,
        max_elements=120,
    )
    if not tree.get("ok"):
        return {"ok": False, "error_code": tree.get("error_code", "uia_failed"), "window": tree.get("window")}
    el = match_ui_element(tree.get("elements") or [], needle, control_type=control_type, exact=exact)
    if not el:
        return {
            "ok": False,
            "error_code": "element_not_found",
            "query": needle,
            "window": tree.get("window"),
            "scanned": tree.get("count", 0),
        }
    cx = int(el["rect"]["cx"])
    cy = int(el["rect"]["cy"])
    click_res = (click_fn or click_screen)(
        cx,
        cy,
        button=button,
        double=double,
        abort_on_user_move=abort_on_user_move,
        expected_cursor=start_pos,
    )
    if not click_res.get("ok"):
        return {
            "ok": False,
            "error_code": click_res.get("error_code", "click_failed"),
            "element": el,
            "click": click_res,
        }
    return {"ok": True, "window": tree.get("window"), "element": el, "click": click_res}


def type_text(text: str, *, press_enter: bool = False) -> dict[str, Any]:
    """Type literal text into the focused window via Windows SendKeys."""
    if sys.platform != "win32":
        return {"ok": False, "error_code": "windows_only"}
    raw = str(text or "")
    if not raw or len(raw) > 500:
        return {"ok": False, "error_code": "invalid_text"}
    # Escape SendKeys special characters so text types literally.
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
    ps_str = send_str.replace("'", "''")
    script = f"Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.SendKeys]::SendWait('{ps_str}'); 'OK'"
    rc, _, _ = _run_ps(script, timeout_s=6.0)
    if rc != 0:
        return {"ok": False, "error_code": "type_failed"}
    return {"ok": True, "chars": len(raw), "enter": bool(press_enter)}


def send_key(combo: str) -> dict[str, Any]:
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
    ps_str = mapping[key].replace("'", "''")
    script = f"Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.SendKeys]::SendWait('{ps_str}'); 'OK'"
    rc, _, _ = _run_ps(script, timeout_s=6.0)
    if rc != 0:
        return {"ok": False, "error_code": "key_failed"}
    return {"ok": True, "key": key}
