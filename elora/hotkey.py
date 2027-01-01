"""Global Win32 hotkey listener + push-to-talk pipeline for ELORA (stdlib + ctypes).

- Registers ``Ctrl+Alt+Space`` by default, falling back to ``Ctrl+Shift+Alt+E`` on collision.
- Single-instance lock (Windows named mutex with PID lockfile fallback).
- Reads foreground window metadata read-only and applies privacy redaction before cloud prompts.
- Push-to-talk capture capped at 12.0s (never always-on) with instant <500ms barge-in / halt abort.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

DEFAULT_CHORD = "Ctrl+Alt+Space"
FALLBACK_CHORD = "Ctrl+Shift+Alt+E"
MAX_CAPTURE_S = 12.0
HOTKEY_ID = 0xE10A
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
MUTEX_NAME = "Local\\EloraHotkeyListener"

DEFAULT_REDACT_PATTERNS: tuple[str, ...] = (
    "1password",
    "bitwarden",
    "keepass",
    "lastpass",
    "dashlane",
    "inprivate",
    "incognito",
    "private browsing",
    "bank",
    "banking",
    "netbanking",
    "paypal",
    "stripe",
    "chase",
    "wells fargo",
    "hdfc",
    "icici",
    "sbi",
    "axis bank",
    "credit card",
)

_VK_MAP: dict[str, int] = {
    "SPACE": 0x20,
    "TAB": 0x09,
    "ENTER": 0x0D,
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{chr(c): c for c in range(ord("0"), ord("9") + 1)},
    **{f"F{i}": 0x6F + i for i in range(1, 13)},
}


def parse_chord(chord: str) -> tuple[int, int]:
    """Parse chord string (e.g. ``Ctrl+Alt+Space``) into ``(modifiers, vk)``."""
    parts = [p.strip().upper() for p in str(chord or "").split("+") if p.strip()]
    if len(parts) < 2:
        raise ValueError(f"Invalid hotkey chord: {chord!r}")
    mods = MOD_NOREPEAT
    vk = 0
    for part in parts:
        if part in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif part == "ALT":
            mods |= MOD_ALT
        elif part == "SHIFT":
            mods |= MOD_SHIFT
        elif part in ("WIN", "SUPER", "META"):
            mods |= MOD_WIN
        elif part in _VK_MAP and vk == 0:
            vk = _VK_MAP[part]
        else:
            raise ValueError(f"Unsupported key token {part!r} in chord {chord!r}")
    if vk == 0:
        raise ValueError(f"Chord missing main key: {chord!r}")
    return mods, vk


def redact_window_context(
    ctx: dict[str, Any] | None,
    *,
    patterns: tuple[str, ...] = DEFAULT_REDACT_PATTERNS,
) -> dict[str, Any]:
    """Redact sensitive foreground window titles/processes before attaching to prompts."""
    if not isinstance(ctx, dict):
        return {"title": "", "process": "", "rect": None, "redacted": False}
    title = str(ctx.get("title") or "")
    proc = str(ctx.get("process") or "")
    haystack = f"{title} {proc}".lower()
    for pat in patterns:
        p = str(pat or "").strip().lower()
        if not p:
            continue
        if re.search(rf"(?<![a-z0-9]){re.escape(p)}(?![a-z0-9])", haystack) if p.isascii() else (p in haystack):
            return {
                "title": "[REDACTED_SENSITIVE_WINDOW]",
                "process": "[redacted]",
                "rect": None,
                "redacted": True,
                "matched_rule": p,
            }
    return {
        "title": title[:160],
        "process": proc[:64],
        "rect": ctx.get("rect"),
        "redacted": False,
    }


def get_foreground_window_info() -> dict[str, Any]:
    """Read foreground window title, process name, and rect via Win32 ctypes (read-only)."""
    if sys.platform != "win32":
        return {"hwnd": "", "title": "", "process": "", "rect": None}
    try:
        import ctypes
        import ctypes.wintypes as wt

        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return {"hwnd": "", "title": "", "process": "", "rect": None}
        length = int(user32.GetWindowTextLengthW(hwnd))
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
        rect = wt.RECT()
        rect_dict = None
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            rect_dict = {
                "x": int(rect.left),
                "y": int(rect.top),
                "w": max(0, int(rect.right - rect.left)),
                "h": max(0, int(rect.bottom - rect.top)),
            }
        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        pname = _process_basename(int(pid.value))
        return {"hwnd": str(int(hwnd)), "title": title, "process": pname, "rect": rect_dict}
    except Exception:
        return {"hwnd": "", "title": "", "process": "", "rect": None}


def _process_basename(pid: int) -> str:
    if pid <= 0 or sys.platform != "win32":
        return ""
    try:
        import ctypes
        import ctypes.wintypes as wt

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return ""
        try:
            size = wt.DWORD(260)
            buf = ctypes.create_unicode_buffer(260)
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name
            return ""
        finally:
            k32.CloseHandle(h)
    except Exception:
        return ""


class SingleInstanceLock:
    """Windows named mutex with PID lockfile fallback to prevent colliding hotkey listeners."""

    def __init__(self, state_dir: Path, name: str = MUTEX_NAME):
        self.state_dir = Path(state_dir)
        self.lock_path = self.state_dir / "hotkey.pid"
        self.name = name
        self._mutex: Any = None
        self._acquired = False

    def acquire(self) -> bool:
        if self._acquired:
            return True
        if sys.platform == "win32":
            try:
                import ctypes

                k32 = ctypes.windll.kernel32
                ERROR_ALREADY_EXISTS = 183
                handle = k32.CreateMutexW(None, False, self.name)
                if not handle:
                    return False
                if k32.GetLastError() == ERROR_ALREADY_EXISTS:
                    k32.CloseHandle(handle)
                    return False
                self._mutex = handle
            except Exception:
                pass
        self.state_dir.mkdir(parents=True, exist_ok=True)
        if self.lock_path.is_file() and self._mutex is None:
            try:
                existing = json.loads(self.lock_path.read_text(encoding="utf-8"))
                old_pid = int(existing.get("pid") or 0)
                if old_pid > 0 and old_pid != os.getpid() and _pid_alive(old_pid):
                    return False
            except (OSError, ValueError, json.JSONDecodeError):
                pass
        try:
            self.lock_path.write_text(json.dumps({"pid": os.getpid(), "ts": int(time.time())}), encoding="utf-8")
        except OSError:
            pass
        self._acquired = True
        return True

    def release(self) -> None:
        if self._mutex is not None and sys.platform == "win32":
            try:
                import ctypes

                ctypes.windll.kernel32.CloseHandle(self._mutex)
            except Exception:
                pass
            self._mutex = None
        if self._acquired:
            try:
                if self.lock_path.is_file():
                    self.lock_path.unlink()
            except OSError:
                pass
            self._acquired = False


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class _RealWin32HotkeyOps:
    def __init__(self) -> None:
        import ctypes
        import ctypes.wintypes as wt

        self.ctypes = ctypes
        self.wt = wt
        self.user32 = ctypes.windll.user32
        self.k32 = ctypes.windll.kernel32

    def current_thread_id(self) -> int:
        return int(self.k32.GetCurrentThreadId())

    def register(self, hotkey_id: int, mods: int, vk: int) -> bool:
        return bool(self.user32.RegisterHotKey(None, hotkey_id, mods, vk))

    def unregister(self, hotkey_id: int) -> None:
        self.user32.UnregisterHotKey(None, hotkey_id)

    def poll_message(self, timeout_s: float = 0.05) -> int | None:
        PM_REMOVE = 0x0001
        msg = self.wt.MSG()
        if self.user32.PeekMessageW(self.ctypes.byref(msg), None, 0, 0, PM_REMOVE):
            return int(msg.message)
        time.sleep(max(0.005, min(0.05, timeout_s)))
        return None

    def post_quit(self, thread_id: int) -> None:
        if thread_id:
            self.user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0)


def _default_capture(timeout_s: float, abort_event: threading.Event) -> str:
    """Capture a short push-to-talk clip (<=12s) via existing offline voice/Vosk stack."""
    capped = max(0.5, min(MAX_CAPTURE_S, float(timeout_s)))
    if abort_event.is_set():
        return ""
    try:
        from elora import voice as voice_mod

        res = voice_mod.listen(timeout_s=capped)
        if abort_event.is_set():
            return ""
        return str(res.get("text") or "").strip() if res.get("ok") else ""
    except Exception:
        return ""


def _default_speak(text: str, abort_event: threading.Event) -> dict[str, Any]:
    if abort_event.is_set() or not text.strip():
        return {"ok": False, "aborted": True}
    try:
        from elora import voice_studio

        return voice_studio.speak_with_profile(text, play=True, play_async=True)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _default_stop_tts() -> dict[str, Any]:
    try:
        from elora import voice_studio

        return voice_studio.stop_speaking()
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


class HotkeyListener:
    """Dedicated Win32 hotkey thread with single-instance lock, redaction, PTT, and barge-in."""

    def __init__(
        self,
        *,
        state_dir: Path,
        primary_chord: str = DEFAULT_CHORD,
        fallback_chord: str = FALLBACK_CHORD,
        capture_timeout_s: float = MAX_CAPTURE_S,
        redact_patterns: tuple[str, ...] = DEFAULT_REDACT_PATTERNS,
        event_emit: Callable[..., Any] | None = None,
        foreground_reader: Callable[[], dict[str, Any]] = get_foreground_window_info,
        capture_fn: Callable[[float, threading.Event], str] = _default_capture,
        loop_fn: Callable[[str, dict[str, Any], threading.Event], str] | None = None,
        speak_fn: Callable[[str, threading.Event], dict[str, Any]] = _default_speak,
        stop_tts_fn: Callable[[], dict[str, Any]] = _default_stop_tts,
        win32_ops: Any = None,
        dry_run: bool = False,
        lock: SingleInstanceLock | None = None,
    ):
        self.state_dir = Path(state_dir)
        self.primary_chord = primary_chord
        self.fallback_chord = fallback_chord
        self.capture_timeout_s = max(0.5, min(MAX_CAPTURE_S, float(capture_timeout_s)))
        self.redact_patterns = redact_patterns
        self._emit = event_emit
        self._fg_reader = foreground_reader
        self._capture_fn = capture_fn
        self._loop_fn = loop_fn
        self._speak_fn = speak_fn
        self._stop_tts_fn = stop_tts_fn
        self._ops = win32_ops
        self.dry_run = bool(dry_run)
        self._lock_guard = lock or SingleInstanceLock(self.state_dir)
        self._state_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._abort_event = threading.Event()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._worker: threading.Thread | None = None
        self._thread_id = 0
        self.active_chord: str = ""
        self.presence: str = "standby"
        self.transitions: list[str] = []
        self.last_error: str = ""

    def _set_presence(self, state: str, payload: dict[str, Any] | None = None) -> None:
        with self._state_lock:
            self.presence = state
            self.transitions.append(state)
        if self._emit is not None:
            try:
                self._emit("hotkey", f"presence.{state}", severity="info", payload=payload or {}, ttl_s=30)
            except Exception:
                pass

    def start(self) -> bool:
        if not self._lock_guard.acquire():
            self.last_error = "already_running"
            return False
        if self._ops is None and sys.platform == "win32":
            self._ops = _RealWin32HotkeyOps()
        if self._ops is None:
            self.last_error = "win32_required"
            self._lock_guard.release()
            return False
        self._stop_event.clear()
        self._ready.clear()
        self._thread = threading.Thread(target=self._pump, name="elora-hotkey", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)
        return bool(self.active_chord)

    def _pump(self) -> None:
        registered = False
        try:
            self._thread_id = int(self._ops.current_thread_id())
            for chord in (self.primary_chord, self.fallback_chord):
                mods, vk = parse_chord(chord)
                if self._ops.register(HOTKEY_ID, mods, vk):
                    self.active_chord = chord
                    registered = True
                    break
            if not registered:
                self.last_error = "hotkey_registration_failed"
                return
            self._emit_event("hotkey.bound", {"chord": self.active_chord, "dry_run": self.dry_run})
            self._ready.set()
            while not self._stop_event.is_set():
                msg = self._ops.poll_message(0.04)
                if msg == WM_QUIT:
                    break
                if msg == WM_HOTKEY:
                    self.on_hotkey_press()
        finally:
            if registered:
                try:
                    self._ops.unregister(HOTKEY_ID)
                except Exception:
                    pass
            self._ready.set()

    def _emit_event(self, etype: str, payload: dict[str, Any], severity: str = "info") -> None:
        if self._emit is not None:
            try:
                self._emit("hotkey", etype, severity=severity, payload=payload, ttl_s=30)
            except Exception:
                pass

    def abort_active(self, reason: str = "barge_in") -> float:
        """Immediately abort active capture, loop execution, and TTS playback (<500ms)."""
        t0 = time.monotonic()
        self._abort_event.set()
        try:
            self._stop_tts_fn()
        except Exception:
            pass
        worker = self._worker
        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=0.35)
        self._set_presence("standby", {"aborted": reason})
        return (time.monotonic() - t0) * 1000.0

    def on_hotkey_press(self) -> str:
        """Handle chord press: barge-in if busy, else run push-to-talk capture pipeline."""
        with self._state_lock:
            busy = self.presence in ("listening", "thinking", "speaking", "acting")
        if busy:
            self.abort_active(reason="barge_in")
            return "aborted"
        self._abort_event.clear()
        self._worker = threading.Thread(target=self._run_turn, name="elora-ptt", daemon=True)
        self._worker.start()
        return "started"

    def _run_turn(self) -> None:
        try:
            ctx = redact_window_context(self._fg_reader(), patterns=self.redact_patterns)
            self._set_presence("listening", {"context": ctx, "max_capture_s": self.capture_timeout_s})
            if self.dry_run:
                self._emit_event("hotkey.dry_run", {"context": ctx})
                self._set_presence("standby", {"dry_run": True})
                return
            text = self._capture_fn(self.capture_timeout_s, self._abort_event)
            if self._abort_event.is_set() or not text:
                self._set_presence("standby", {"reason": "aborted" if self._abort_event.is_set() else "empty"})
                return
            self._set_presence("thinking", {"chars": len(text), "redacted": ctx["redacted"]})
            reply = ""
            if self._loop_fn is not None:
                reply = str(self._loop_fn(text, ctx, self._abort_event) or "")
            if self._abort_event.is_set():
                self._set_presence("standby", {"reason": "aborted"})
                return
            if reply:
                self._set_presence("speaking", {"chars": len(reply)})
                self._speak_fn(reply, self._abort_event)
            self._set_presence("standby", {"completed": True})
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"{type(exc).__name__}: {exc}"
            self._emit_event("hotkey.error", {"error": self.last_error}, severity="error")
            self._set_presence("standby", {"error": self.last_error})

    def halt(self) -> float:
        """Halt handler compatible with ``/api/v2/halt`` (<500ms)."""
        return self.abort_active(reason="halt")

    def stop(self, timeout_s: float = 0.2) -> float:
        """Post WM_QUIT, unregister hotkey, release lock, and return elapsed ms."""
        t0 = time.monotonic()
        self._stop_event.set()
        self._abort_event.set()
        try:
            if self._ops is not None and self._thread_id:
                self._ops.post_quit(self._thread_id)
        except Exception:
            pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout_s)
        try:
            self._stop_tts_fn()
        except Exception:
            pass
        self._lock_guard.release()
        self._emit_event("hotkey.stopped", {"chord": self.active_chord})
        return (time.monotonic() - t0) * 1000.0
