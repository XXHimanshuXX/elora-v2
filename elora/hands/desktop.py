"""Zero-dependency Windows desktop hands & eyes (PowerShell/.NET, explicit user gate)."""

from __future__ import annotations

import base64
import ctypes
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

_CREATE_NO_WINDOW = 0x08000000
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


def click_screen(x: int, y: int, *, button: str = "left", double: bool = False) -> dict[str, Any]:
    """Move cursor to exact screen coordinates and perform a mouse click."""
    if sys.platform != "win32":
        return {"ok": False, "error_code": "windows_only"}
    xi, yi = int(x), int(y)
    if xi < 0 or yi < 0 or xi > 10000 or yi > 10000:
        return {"ok": False, "error_code": "invalid_coordinates"}
    if button not in ("left", "right"):
        return {"ok": False, "error_code": "invalid_button"}
    try:
        user32 = ctypes.windll.user32
        user32.SetCursorPos(xi, yi)
        down_flag, up_flag = (0x0002, 0x0004) if button == "left" else (0x0008, 0x0010)
        clicks = 2 if double else 1
        for _ in range(clicks):
            user32.mouse_event(down_flag, xi, yi, 0, 0)
            time.sleep(0.03)
            user32.mouse_event(up_flag, xi, yi, 0, 0)
            if double:
                time.sleep(0.06)
        return {"ok": True, "x": xi, "y": yi, "button": button, "double": bool(double)}
    except Exception as exc:
        return {"ok": False, "error_code": type(exc).__name__}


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
