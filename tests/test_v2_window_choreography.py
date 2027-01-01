"""Slice 2 tests: Win32 window choreography (move/snap/close), gates, and audit logging."""

from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from elora import authority as auth_mod
from elora.config import Policy, ServerLimits
from elora.hands import desktop
from elora.router import RequestPolicy, Router
from elora.server import create_server

UI_DIR = Path(__file__).resolve().parent.parent / "ui"


class _FakeWin32Ops:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def move(self, **kw):
        self.calls.append(("move", kw))
        return {"ok": True, "hwnd": str(kw.get("hwnd") or "123"), "x": kw["x"], "y": kw["y"], "w": kw["w"], "h": kw["h"]}

    def snap(self, **kw):
        self.calls.append(("snap", kw))
        return {"ok": True, "slot": kw["slot"], "hwnd": str(kw.get("hwnd") or "123")}

    def close(self, **kw):
        self.calls.append(("close", kw))
        return {"ok": True, "method": "WM_CLOSE", "hwnd": str(kw.get("hwnd") or "123")}


class WindowChoreographyUnitTests(unittest.TestCase):
    def test_filters_elora_browser_window_and_keeps_rects(self) -> None:
        fake = [
            {"pid": 1, "process": "brave", "title": "ELORA - Brave", "hwnd": "100", "x": 0, "y": 0, "w": 1440, "h": 900, "minimized": False},
            {"pid": 2, "process": "brave", "title": "ELORA", "hwnd": "101", "x": 0, "y": 0, "w": 1440, "h": 900, "minimized": False},
            {"pid": 3, "process": "notepad", "title": "Untitled - Notepad", "hwnd": "102", "x": 50, "y": 60, "w": 640, "h": 480, "minimized": False},
        ]
        with mock.patch.object(desktop, "_run_ps", return_value=(0, json.dumps(fake), "")):
            wins = desktop.list_windows()
        self.assertEqual(len(wins), 1)
        self.assertEqual(wins[0]["process"], "notepad")
        self.assertEqual((wins[0]["x"], wins[0]["y"], wins[0]["w"], wins[0]["h"], wins[0]["minimized"]), (50, 60, 640, 480, False))

    def test_filters_spatial_bench_v2_brave_while_keeping_normal_brave(self) -> None:
        fake = [
            {"pid": 10, "process": "brave", "title": "ELORA // Spatial Bench v2 - Brave", "hwnd": "201", "x": 0, "y": 0, "w": 1440, "h": 900, "minimized": False},
            {"pid": 11, "process": "chrome", "title": "127.0.0.1:8765/v2 - Google Chrome", "hwnd": "202", "x": 0, "y": 0, "w": 1200, "h": 800, "minimized": False},
            {"pid": 12, "process": "msedge", "title": "localhost:8765 - Edge", "hwnd": "203", "x": 0, "y": 0, "w": 1200, "h": 800, "minimized": False},
            {"pid": 13, "process": "brave", "title": "GitHub - Brave", "hwnd": "204", "x": 120, "y": 80, "w": 1280, "h": 720, "minimized": False},
        ]
        with mock.patch.object(desktop, "_run_ps", return_value=(0, json.dumps(fake), "")):
            wins = desktop.list_windows()
        self.assertEqual([w["title"] for w in wins], ["GitHub - Brave"])
        self.assertTrue(desktop._is_elora_browser_window("ELORA // Spatial Bench v2 - Brave", "brave"))
        self.assertTrue(desktop._is_elora_browser_window("Spatial Bench - Notes", "notepad"))
        self.assertFalse(desktop._is_elora_browser_window("Google Gemini - Brave", "brave"))

    def test_filters_task_switching_and_program_manager(self) -> None:
        fake = [
            {"pid": 20, "process": "explorer", "title": "Task Switching", "hwnd": "301", "x": 0, "y": 0, "w": 1920, "h": 1080, "minimized": False},
            {"pid": 21, "process": "explorer", "title": "Program Manager", "hwnd": "302", "x": 0, "y": 0, "w": 1920, "h": 1080, "minimized": False},
            {"pid": 22, "process": "notepad", "title": "notes.txt - Notepad", "hwnd": "303", "x": 80, "y": 80, "w": 640, "h": 480, "minimized": False},
        ]
        with mock.patch.object(desktop, "_run_ps", return_value=(0, json.dumps(fake), "")):
            wins = desktop.list_windows()
        self.assertEqual([w["title"] for w in wins], ["notes.txt - Notepad"])

    def test_move_snap_close_validate_audit_and_respect_override(self) -> None:
        ops = _FakeWin32Ops()
        with tempfile.TemporaryDirectory() as td:
            audit_file = Path(td) / "actions.jsonl"
            with mock.patch.object(desktop, "_audit_path", return_value=audit_file):
                # Invalid geometry rejected before hitting Win32
                bad_geo = desktop.move_window(hwnd="102", x=10, y=10, w=20, h=20, win32_ops=ops)
                self.assertFalse(bad_geo["ok"])
                self.assertEqual(bad_geo["error_code"], "invalid_geometry")

                # Invalid snap slot rejected
                bad_slot = desktop.snap_window("diagonal", hwnd="102", win32_ops=ops)
                self.assertFalse(bad_slot["ok"])
                self.assertEqual(bad_slot["error_code"], "invalid_slot")

                # Valid move, snap, close succeed and audit
                m = desktop.move_window(hwnd="102", x=100, y=80, w=800, h=600, abort_on_user_move=False, win32_ops=ops)
                s = desktop.snap_window("left", hwnd="102", abort_on_user_move=False, win32_ops=ops)
                c = desktop.close_window(hwnd="102", abort_on_user_move=False, win32_ops=ops)
                self.assertTrue(m["ok"] and s["ok"] and c["ok"])
                self.assertEqual(c["method"], "WM_CLOSE")

                # Mouse-move override aborts cleanly
                with mock.patch.object(desktop, "check_user_override", return_value={"aborted": True, "reason": "user_override"}):
                    ov = desktop.close_window(hwnd="102", abort_on_user_move=True, expected_cursor=(10, 10), win32_ops=ops)
                self.assertFalse(ov["ok"])
                self.assertEqual(ov["error_code"], "user_override")

            lines = [json.loads(ln) for ln in audit_file.read_text(encoding="utf-8").splitlines()]
            caps = [ln["capability"] for ln in lines]
            self.assertEqual(caps, ["desktop.move_window", "desktop.snap_window", "desktop.close_window", "desktop.close_window"])


class V2DesktopGateHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "state").mkdir(parents=True, exist_ok=True)
        (self.root / "memory").mkdir(parents=True, exist_ok=True)
        persona = self.root / "memory" / "persona.md"
        persona.write_text("ELORA", encoding="utf-8")
        policy = Policy(
            allowed_roots=[self.root],
            writable_roots=[self.root],
            archive_root=self.root / "archive",
            secret_roots=[self.root / "secrets"],
            blocked_secret_globs=["*.env"],
            cooldown_s=60,
            max_cooldown_s=600,
            request_deadline_s=5.0,
            max_loop_steps=4,
            max_tool_output_chars=2000,
            lane_max_tokens={"fast": 512, "coding": 512, "reasoning": 512, "vision": 512},
            ledger_max_bytes=4096,
            ledger_max_backups=1,
            server_limits=ServerLimits(
                max_body_bytes=4096,
                max_threads=8,
                max_sessions=2,
                session_idle_ttl_s=60,
                max_history_turns=2,
                max_history_bytes=256,
                read_timeout_s=5,
            ),
            temp_dir=self.root,
        )
        router = Router({}, policy)
        rp = RequestPolicy(frozenset({"demo"}), frozenset({"chat", "memory"}))
        self.server, self.token = create_server(router, policy, rp, persona, ui_dir=UI_DIR, host="127.0.0.1", port=0)
        self.port = self.server.server_address[1]
        self.t = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.t.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None):
        hdrs = {
            "X-Elora-Client": "ui",
            "X-Elora-Token": self.token,
            "Origin": f"http://127.0.0.1:{self.port}",
            "Content-Type": "application/json",
        }
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=json.dumps(body).encode("utf-8") if body is not None else None, headers=hdrs)
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read().decode("utf-8"))
        finally:
            conn.close()

    def test_requires_both_owner_granted_and_desktop_armed(self) -> None:
        state_dir = self.root / "state"
        with mock.patch.dict("os.environ", {"ELORA_STATE_DIR": str(state_dir), "ELORA_AUTHORITY_PATH": str(state_dir / "authority.json")}):
            # Neither granted nor armed -> 403 authority_required
            code, body = self._req("POST", "/api/v2/desktop/action", {"kind": "desktop.snap_window", "args": {"slot": "left"}})
            self.assertEqual(code, 403)
            self.assertEqual(body["error_code"], "authority_required")

            # Cannot arm while owner authority revoked
            code_arm, body_arm = self._req("POST", "/api/v2/desktop/arm", {"armed": True})
            self.assertEqual(code_arm, 403)
            self.assertEqual(body_arm["error_code"], "authority_required")

            # Granted but not armed -> 403 hands_disarmed
            auth_mod.grant(state_dir / "authority.json", unrestricted=False)
            code2, body2 = self._req("POST", "/api/v2/desktop/action", {"kind": "desktop.snap_window", "args": {"slot": "left"}})
            self.assertEqual(code2, 403)
            self.assertEqual(body2["error_code"], "hands_disarmed")

            # Arm -> action executes cleanly
            code_arm2, _ = self._req("POST", "/api/v2/desktop/arm", {"armed": True})
            self.assertEqual(code_arm2, 200)
            with mock.patch("elora.hands.desktop_hands.snap_window", return_value={"ok": True, "slot": "left"}):
                code3, body3 = self._req("POST", "/api/v2/desktop/action", {"kind": "desktop.snap_window", "args": {"slot": "left"}})
            self.assertEqual(code3, 200)
            self.assertTrue(body3["ok"])

            # Halt immediately blocks again and disarms
            self._req("POST", "/api/v2/halt", {"reason": "test"})
            self.assertFalse(self.server.desktop_gate.is_armed())
            code4, body4 = self._req("POST", "/api/v2/desktop/action", {"kind": "desktop.snap_window", "args": {"slot": "left"}})
            self.assertEqual(code4, 403)
            self.assertEqual(body4["error_code"], "halted")


if __name__ == "__main__":
    unittest.main()
