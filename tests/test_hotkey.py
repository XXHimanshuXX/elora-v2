"""Slice B tests: Win32 hotkey fallback, single-instance lock, redaction, 12s cap, and <500ms barge-in/halt."""

from __future__ import annotations

import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path

from elora.hotkey import (
    DEFAULT_CHORD,
    FALLBACK_CHORD,
    MAX_CAPTURE_S,
    WM_QUIT,
    HotkeyListener,
    SingleInstanceLock,
    parse_chord,
    redact_window_context,
)


class _FakeWin32Ops:
    def __init__(self, fail_first: int = 0) -> None:
        self.fail_first = fail_first
        self.reg_calls: list[tuple[int, int, int]] = []
        self.unreg_calls: list[int] = []
        self.msgs: queue.Queue[int] = queue.Queue()
        self.quit_posted = False

    def current_thread_id(self) -> int:
        return 4242

    def register(self, hotkey_id: int, mods: int, vk: int) -> bool:
        self.reg_calls.append((hotkey_id, mods, vk))
        if len(self.reg_calls) <= self.fail_first:
            return False
        return True

    def unregister(self, hotkey_id: int) -> None:
        self.unreg_calls.append(hotkey_id)

    def poll_message(self, timeout_s: float = 0.05) -> int | None:
        try:
            return self.msgs.get(timeout=min(timeout_s, 0.02))
        except queue.Empty:
            return None

    def post_quit(self, thread_id: int) -> None:
        self.quit_posted = True
        self.msgs.put(WM_QUIT)


class HotkeyUnitTests(unittest.TestCase):
    def test_parse_chord_and_invalid(self) -> None:
        mods, vk = parse_chord("Ctrl+Alt+Space")
        self.assertEqual(vk, 0x20)
        self.assertTrue(mods & 0x0002 and mods & 0x0001)
        with self.assertRaises(ValueError):
            parse_chord("Space")

    def test_fallback_chord_on_collision_and_clean_unregister(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ops = _FakeWin32Ops(fail_first=1)
            hk = HotkeyListener(state_dir=Path(td), win32_ops=ops, dry_run=True, lock=SingleInstanceLock(Path(td), name="Local\\EloraTestHK1"))
            self.assertTrue(hk.start())
            self.assertEqual(hk.active_chord, FALLBACK_CHORD)
            self.assertEqual(len(ops.reg_calls), 2)
            elapsed_ms = hk.stop(timeout_s=0.2)
            self.assertLess(elapsed_ms, 250.0)
            self.assertTrue(ops.quit_posted)
            self.assertEqual(len(ops.unreg_calls), 1)

    def test_privacy_redaction_strips_sensitive_windows(self) -> None:
        s1 = redact_window_context({"title": "1Password Vault", "process": "1Password.exe", "rect": {"x": 0}})
        self.assertTrue(s1["redacted"])
        self.assertEqual(s1["title"], "[REDACTED_SENSITIVE_WINDOW]")
        s2 = redact_window_context({"title": "Chase Online - InPrivate", "process": "msedge.exe"})
        self.assertTrue(s2["redacted"])
        s3 = redact_window_context({"title": "notes.md - VS Code", "process": "Code.exe"})
        self.assertFalse(s3["redacted"])
        self.assertEqual(s3["title"], "notes.md - VS Code")

    def test_ptt_12s_cap_and_presence_sequence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            seen_cap: list[float] = []
            events: list[dict] = []

            def fake_cap(timeout_s: float, abort_ev: threading.Event) -> str:
                seen_cap.append(timeout_s)
                return "hello elora"

            hk = HotkeyListener(
                state_dir=Path(td),
                capture_timeout_s=99.0,  # must clamp to 12.0s
                foreground_reader=lambda: {"title": "notes.md", "process": "notepad.exe", "rect": None},
                capture_fn=fake_cap,
                loop_fn=lambda text, ctx, abort_ev: f"reply:{text}",
                speak_fn=lambda text, abort_ev: {"ok": True},
                stop_tts_fn=lambda: {"ok": True},
                event_emit=lambda organ, etype, severity="info", payload=None, ttl_s=30: events.append({"organ": organ, "type": etype}),
                win32_ops=_FakeWin32Ops(),
                lock=SingleInstanceLock(Path(td), name="Local\\EloraTestHK2"),
            )
            self.assertEqual(seen_cap, [])
            hk.on_hotkey_press()
            time.sleep(0.08)
            self.assertEqual(seen_cap, [MAX_CAPTURE_S])
            self.assertEqual(hk.transitions, ["listening", "thinking", "speaking", "standby"])

    def test_barge_in_and_halt_abort_under_500ms(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tts_stopped = [0]
            entered = threading.Event()

            def slow_cap(timeout_s: float, abort_ev: threading.Event) -> str:
                entered.set()
                abort_ev.wait(timeout=5.0)
                return ""

            hk = HotkeyListener(
                state_dir=Path(td),
                capture_fn=slow_cap,
                stop_tts_fn=lambda: (tts_stopped.__setitem__(0, tts_stopped[0] + 1), {"ok": True})[1],
                win32_ops=_FakeWin32Ops(),
                lock=SingleInstanceLock(Path(td), name="Local\\EloraTestHK3"),
            )
            self.assertEqual(hk.on_hotkey_press(), "started")
            self.assertTrue(entered.wait(timeout=1.0))
            t0 = time.monotonic()
            # Pressing hotkey while busy triggers instant barge-in abort
            self.assertEqual(hk.on_hotkey_press(), "aborted")
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            self.assertLess(elapsed_ms, 500.0)
            self.assertGreaterEqual(tts_stopped[0], 1)
            self.assertEqual(hk.presence, "standby")


if __name__ == "__main__":
    unittest.main()
