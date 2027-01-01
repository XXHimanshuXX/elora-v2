"""Comprehensive unit tests for ELORA hardened Windows desktop hands & UIA."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from elora.config import load_policy
from elora.hands import desktop, desktop_hands
from elora.hands.registry import build_default_registry
from elora.policy import authorize_capability


SAMPLE_UIA_JSON = json.dumps(
    {
        "window": {"pid": 4321, "process": "explorer", "title": "File Explorer", "hwnd": "12345"},
        "truncated": False,
        "elements": [
            {
                "name": "Save",
                "control_type": "ControlType.Button",
                "automation_id": "btnSave",
                "enabled": True,
                "rect": {"left": 100, "top": 200, "right": 180, "bottom": 240},
            },
            {
                "name": "Save As\u2026",
                "control_type": "MenuItem",
                "automation_id": "menuSaveAs",
                "enabled": True,
                "rect": {"left": 10, "top": 20, "right": 110, "bottom": 50},
            },
            {
                "name": "Save Panel",
                "control_type": "Pane",
                "automation_id": "paneSave",
                "enabled": True,
                "rect": {"left": 0, "top": 0, "right": 500, "bottom": 500},
            },
            {
                "name": "Disabled OK",
                "control_type": "Button",
                "automation_id": "btnDisabled",
                "enabled": False,
                "rect": {"left": 300, "top": 300, "right": 360, "bottom": 330},
            },
            {
                "name": "Zero Box",
                "control_type": "Text",
                "automation_id": "",
                "enabled": True,
                "rect": {"left": 50, "top": 50, "right": 50, "bottom": 80},
            },
            {
                "name": "Left Monitor Button",
                "control_type": "Button",
                "automation_id": "btnNeg",
                "enabled": True,
                "rect": {"left": -400, "top": 100, "right": -200, "bottom": 160},
            },
        ],
    }
)


class DesktopValidationAndParsingTests(unittest.TestCase):
    def test_strict_coercers_reject_bool_and_string_false_trap(self) -> None:
        self.assertEqual(desktop.strict_int(42), 42)
        self.assertIsNone(desktop.strict_int(True))
        self.assertIsNone(desktop.strict_int(False))
        self.assertIsNone(desktop.strict_int(3.5))
        self.assertIsNone(desktop.strict_int("42"))
        self.assertFalse(desktop.strict_bool("false", True))
        self.assertFalse(desktop.strict_bool("0", True))
        self.assertTrue(desktop.strict_bool("true", False))
        self.assertTrue(desktop.strict_bool(True, False))
        self.assertEqual(desktop.clamp_max_elements(999), 200)
        self.assertEqual(desktop.clamp_max_elements(-5), 1)
        self.assertEqual(desktop.clamp_max_elements(True), 60)

    def test_parse_ui_tree_json_normalizes_bounds_unicode_and_caps_fields(self) -> None:
        long_name = "X" * 400
        long_id = "I" * 200
        raw = json.dumps(
            {
                "window": {"pid": 12, "process": "app", "title": "T" * 300, "hwnd": "99"},
                "truncated": True,
                "elements": [
                    {
                        "name": long_name,
                        "control_type": "ControlType.Button",
                        "automation_id": long_id,
                        "enabled": True,
                        "rect": {"left": -100, "top": 10, "right": 0, "bottom": 50},
                    },
                    {
                        "name": "Bad Infinity",
                        "control_type": "Button",
                        "automation_id": "bad",
                        "enabled": True,
                        "rect": {"left": float("inf"), "top": 0, "right": 10, "bottom": 10},
                    },
                    "not-a-dict",
                ],
            }
        )
        parsed = desktop.parse_ui_tree_json(raw)
        self.assertTrue(parsed["ok"])
        self.assertTrue(parsed["truncated"])
        self.assertEqual(parsed["count"], 1)
        self.assertLessEqual(len(parsed["window"]["title"]), 160)
        el = parsed["elements"][0]
        self.assertLessEqual(len(el["name"]), 160)
        self.assertLessEqual(len(el["automation_id"]), 80)
        self.assertEqual(el["rect"]["cx"], -50)
        self.assertEqual(el["rect"]["cy"], 30)

    def test_parse_ui_tree_json_handles_errors_single_dict_and_non_dict(self) -> None:
        self.assertEqual(desktop.parse_ui_tree_json("")["error_code"], "empty_uia_output")
        self.assertEqual(desktop.parse_ui_tree_json("{bad")["error_code"], "invalid_uia_json")
        self.assertEqual(desktop.parse_ui_tree_json("[1,2]")["error_code"], "invalid_uia_payload")
        err = desktop.parse_ui_tree_json(json.dumps({"error": "Window Not Found!"}))
        self.assertFalse(err["ok"])
        self.assertEqual(err["error_code"], "window_not_found")
        single = desktop.parse_ui_tree_json(
            json.dumps(
                {
                    "window": {"pid": 1, "process": "p", "title": "t", "hwnd": "2"},
                    "elements": {
                        "name": "OK",
                        "control_type": "Button",
                        "automation_id": "",
                        "enabled": True,
                        "rect": {"left": 0, "top": 0, "right": 10, "bottom": 10},
                    },
                }
            )
        )
        self.assertEqual(single["count"], 1)

    def test_match_ui_element_priority_and_tie_breakers(self) -> None:
        elements = desktop.parse_ui_tree_json(SAMPLE_UIA_JSON)["elements"]
        self.assertEqual(desktop.match_ui_element(elements, "save")["automation_id"], "btnSave")
        self.assertEqual(desktop.match_ui_element(elements, "menuSaveAs")["name"], "Save As\u2026")
        self.assertIsNone(desktop.match_ui_element(elements, "Save A", exact=True))
        # Partial match prefers interactive MenuItem over larger Pane.
        self.assertEqual(desktop.match_ui_element(elements, "Save A")["automation_id"], "menuSaveAs")
        partial_mix = [e for e in elements if e["automation_id"] != "btnSave"]
        self.assertEqual(desktop.match_ui_element(partial_mix, "Save")["automation_id"], "menuSaveAs")
        self.assertIsNone(desktop.match_ui_element(elements, "Disabled OK"))
        self.assertIsNone(desktop.match_ui_element(elements, "save", control_type="ControlType.Edit"))
        self.assertIsNone(desktop.match_ui_element(elements, "   "))

    def test_sanitize_ps_error_strips_clixml(self) -> None:
        code, detail = desktop._sanitize_ps_error(1, "<Objs><S S='Error'>Access is denied</S></Objs>")
        self.assertEqual(code, "access_denied")
        self.assertNotIn("<Objs>", detail)
        t_code, _ = desktop._sanitize_ps_error(124, "timeout")
        self.assertEqual(t_code, "uia_timeout")


class DesktopOverrideAndAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.audit_log = Path(self._tmp.name) / "actions.jsonl"
        self._env = mock.patch.dict(os.environ, {"ELORA_ACTION_LOG": str(self.audit_log)})
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def _read_audit(self) -> list[dict]:
        if not self.audit_log.is_file():
            return []
        return [json.loads(line) for line in self.audit_log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_check_user_override_cursor_boundary_fail_closed_and_synthetic_grace(self) -> None:
        # Exact threshold is NOT an override; 1 px over IS.
        edge = desktop.check_user_override(
            (100, 100),
            threshold_px=25,
            cursor_fn=lambda: {"ok": True, "x": 125, "y": 100},
        )
        self.assertFalse(edge["override"])
        moved = desktop.check_user_override(
            (100, 100),
            threshold_px=25,
            cursor_fn=lambda: {"ok": True, "x": 119, "y": 119},  # hypot = 26.87
        )
        self.assertTrue(moved["override"])
        self.assertEqual(moved["reason"], "cursor_moved")

        # Fails closed when GetCursorPos fails.
        closed = desktop.check_user_override(
            (100, 100),
            cursor_fn=lambda: {"ok": False, "error_code": "cursor_query_failed"},
        )
        self.assertTrue(closed["override"])
        self.assertEqual(closed["reason"], "cursor_query_failed")

        # GetLastInputInfo skipped inside synthetic grace window.
        called = {"last_input": False}

        def fake_last():
            called["last_input"] = True
            return {"ok": True, "age_ms": 10}

        in_grace = desktop.check_user_override(
            min_idle_ms=200,
            last_input_fn=fake_last,
            synthetic_grace_fn=lambda: True,
        )
        self.assertFalse(in_grace["override"])
        self.assertFalse(called["last_input"])

        # Outside grace window, small age_ms triggers override.
        outside_grace = desktop.check_user_override(
            min_idle_ms=200,
            last_input_fn=fake_last,
            synthetic_grace_fn=lambda: False,
        )
        self.assertTrue(outside_grace["override"])
        self.assertEqual(outside_grace["reason"], "recent_input")

    def test_ui_tree_script_fixes_wildcard_fg_and_control_type_filter(self) -> None:
        captured: dict[str, str] = {}

        def fake_ps(script: str, timeout_s: float = 8.0):
            captured["script"] = script
            return 0, SAMPLE_UIA_JSON, ""

        # Title with brackets/wildcards uses IndexOf, NOT -like.
        res = desktop.ui_tree(title_contains="[Admin]*Note's", control_type="Button", max_elements=500, ps_runner=fake_ps)
        self.assertTrue(res["ok"])
        self.assertIn("FromBase64String", captured["script"])
        self.assertNotIn("-like", captured["script"])
        self.assertIn("ControlTypeProperty", captured["script"])
        self.assertIn("$maxOut = 200", captured["script"])
        self.assertIn("[double]::IsInfinity($r.Bottom)", captured["script"])
        # Audit logged without dumping full element text.
        logs = self._read_audit()
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["capability"], "desktop.ui_tree")
        self.assertNotIn("Save As", json.dumps(logs[0]))

        # Foreground branch accepts valid $fg even when $proc.MainWindowHandle == 0.
        desktop.ui_tree(ps_runner=fake_ps)
        self.assertIn("$hwnd = $fg", captured["script"])
        self.assertNotIn("$proc.MainWindowHandle -eq 0", captured["script"])

        # Rejects invalid control_type and bad PID before invoking PowerShell.
        self.assertEqual(desktop.ui_tree(control_type="ExploitType", ps_runner=fake_ps)["error_code"], "invalid_control_type")
        self.assertEqual(desktop.ui_tree(pid=0, ps_runner=fake_ps)["error_code"], "invalid_pid")

    def test_ui_tree_sanitizes_ps_failure(self) -> None:
        res = desktop.ui_tree(ps_runner=lambda s, timeout_s=8.0: (1, "", "<Objs><S>Boom</S></Objs>"))
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "uia_failed")
        self.assertNotIn("<Objs>", res["detail"])

    def test_click_element_prefers_uia_invoke_and_verifies_occlusion(self) -> None:
        # 1. Direct UIA InvokePattern path avoids coordinate clicking entirely.
        res = desktop.click_element(
            "Save",
            tree_fn=lambda **_: desktop.parse_ui_tree_json(SAMPLE_UIA_JSON),
            invoke_fn=lambda *a, **kw: {"ok": True, "method": "uia_invoke", "name": "Save"},
            click_fn=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not click")),
            cursor_fn=lambda: {"ok": True, "x": 10, "y": 10},
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["method"], "uia_invoke")
        self.assertEqual(self._read_audit()[-1]["method"], "uia_invoke")

        # 2. Occluded target aborts cleanly without clicking wrong window.
        occluded = desktop.click_element(
            "Save",
            tree_fn=lambda **_: desktop.parse_ui_tree_json(SAMPLE_UIA_JSON),
            invoke_fn=lambda *a, **kw: {"ok": False, "error_code": "pattern_not_supported"},
            owner_fn=lambda x, y, hwnd, **kw: {"ok": False, "error_code": "target_occluded", "actual_pid": 9999},
            focus_fn=lambda **kw: {"ok": True},
            click_fn=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("must not click occluded")),
            cursor_fn=lambda: {"ok": True, "x": 10, "y": 10},
        )
        self.assertFalse(occluded["ok"])
        self.assertEqual(occluded["error_code"], "target_occluded")

        # 3. Coordinate fallback forwards cursor_fn cleanly and writes audit record.
        captured: dict[str, object] = {}

        def fake_cursor():
            return {"ok": True, "x": 500, "y": 600}

        def fake_click(x, y, **kw):
            captured.update({"x": x, "y": y, **kw})
            return {"ok": True, "x": x, "y": y}

        fallback = desktop.click_element(
            "Save",
            tree_fn=lambda **_: desktop.parse_ui_tree_json(SAMPLE_UIA_JSON),
            invoke_fn=lambda *a, **kw: {"ok": False, "error_code": "pattern_not_supported"},
            owner_fn=lambda x, y, hwnd, **kw: {"ok": True, "hwnd": str(hwnd)},
            click_fn=fake_click,
            cursor_fn=fake_cursor,
        )
        self.assertTrue(fallback["ok"])
        self.assertEqual(fallback["method"], "coordinate_click")
        self.assertEqual((captured["x"], captured["y"]), (140, 220))
        self.assertIs(captured["cursor_fn"], fake_cursor)
        self.assertEqual(captured["expected_cursor"], (500, 600))

        # 4. Invalid button rejected before calling ui_tree.
        bad_btn = desktop.click_element(
            "Save",
            button="middle",
            tree_fn=lambda **_: (_ for _ in ()).throw(AssertionError("should validate button first")),
        )
        self.assertEqual(bad_btn["error_code"], "invalid_button")

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_click_screen_override_negative_coords_uipi_and_button_up_safety(self) -> None:
        u32, _ = desktop._init_win32()
        # 1. Pre-move override aborts before SetCursorPos.
        with mock.patch.object(u32, "SetCursorPos") as set_pos, mock.patch.object(u32, "mouse_event") as mouse_ev:
            res = desktop.click_screen(
                200,
                200,
                expected_cursor=(100, 100),
                threshold_px=20,
                bounds=(-1920, 0, 2560, 1440),
                cursor_fn=lambda: {"ok": True, "x": 160, "y": 100},
            )
        self.assertEqual(res["error_code"], "user_override")
        set_pos.assert_not_called()
        mouse_ev.assert_not_called()

        # 2. SetCursorPos returning 0 reports cursor_move_failed (NOT fake user_override).
        with mock.patch.object(u32, "SetCursorPos", return_value=0), mock.patch.object(u32, "mouse_event") as mouse_ev:
            res = desktop.click_screen(-300, 120, bounds=(-1920, 0, 2560, 1440))
        self.assertEqual(res["error_code"], "cursor_move_failed")
        mouse_ev.assert_not_called()

        # 3. Double-click abort between click 1 and click 2 reports clicks_completed == 1.
        seq = iter([{"ok": True, "x": -300, "y": 120}, {"ok": True, "x": -100, "y": 120}])
        with mock.patch.object(u32, "SetCursorPos", return_value=1), mock.patch.object(u32, "mouse_event") as mouse_ev:
            res = desktop.click_screen(
                -300,
                120,
                double=True,
                bounds=(-1920, 0, 2560, 1440),
                cursor_fn=lambda: next(seq),
            )
        self.assertEqual(res["error_code"], "user_override")
        self.assertEqual(res["clicks_completed"], 1)
        self.assertEqual(mouse_ev.call_count, 2)  # down + up for click 1 only

        # 4. Exception during click sleep still releases mouse button via finally.
        with mock.patch.object(u32, "SetCursorPos", return_value=1), mock.patch.object(u32, "mouse_event") as mouse_ev, mock.patch(
            "elora.hands.desktop.time.sleep", side_effect=RuntimeError("boom")
        ):
            res = desktop.click_screen(100, 100, abort_on_user_move=False, bounds=(0, 0, 2560, 1440))
        self.assertFalse(res["ok"])
        self.assertEqual(mouse_ev.call_count, 2)  # down + guaranteed up

        # 5. Bool coords strictly rejected.
        self.assertEqual(desktop.click_screen(True, 100)["error_code"], "invalid_coordinates")

    def test_registry_schema_removes_llm_override_bypass_and_gates_policy(self) -> None:
        reg = build_default_registry()
        caps = reg.capabilities_for(reg.all_groups())
        self.assertIn("desktop.ui_tree", caps)
        self.assertIn("desktop.click_element", caps)
        self.assertIn("desktop.move_window", caps)
        self.assertIn("desktop.snap_window", caps)
        self.assertIn("desktop.close_window", caps)
        self.assertEqual(len(caps), 25)

        schemas = {s["function"]["name"]: s["function"] for s in reg.schemas_for(["desktop"])}
        click_el_props = schemas["desktop.click_element"]["parameters"]["properties"]
        self.assertNotIn("abort_on_user_move", click_el_props)
        self.assertIn("prefer_invoke", click_el_props)
        self.assertIn("auto_focus", click_el_props)
        self.assertFalse(schemas["desktop.click_element"]["parameters"]["additionalProperties"])

        policy = load_policy(Path(__file__).resolve().parent.parent / "config" / "policy.json")
        restricted = replace(policy, full_authority=False)
        full = replace(policy, full_authority=True)
        for cap in ("desktop.ui_tree", "desktop.click_element"):
            self.assertEqual(authorize_capability(cap, {}, restricted).status, "deny")
            self.assertEqual(authorize_capability(cap, {}, full).status, "allow")

        self.assertEqual(desktop_hands.click_element({}, full)["error_code"], "missing_name")
        self.assertEqual(desktop_hands.click({"x": True, "y": 10}, full)["error_code"], "invalid_coordinates")

    def test_ps_quote_and_url_audit_redaction(self) -> None:
        self.assertEqual(desktop._ps_quote("Don\u2019t Save 'All'"), "Don''t Save ''All''")
        self.assertIn("FromBase64String", desktop._ps_b64_expr("Don\u2019t Save"))
        self.assertEqual(
            desktop._redact_url_for_audit("https://user:pass@example.com/api?token=secret123#frag"),
            "https://<redacted>@example.com/api?<redacted>",
        )
        self.assertEqual(desktop._redact_url_for_audit("https://example.com/page"), "https://example.com/page")

    def test_invoke_element_script_guards_and_error_handling(self) -> None:
        captured: dict[str, str] = {}

        def fake_ps(script: str, timeout_s: float = 10.0):
            captured["script"] = script
            return 0, json.dumps({"ok": True, "method": "uia_invoke", "name": "N" * 300}), ""

        res = desktop.invoke_element(
            "Don\u2019t Save",
            automation_id="btnNo",
            control_type="Button",
            hwnd="12345",
            ps_runner=fake_ps,
        )
        self.assertTrue(res["ok"])
        self.assertLessEqual(len(res["name"]), 160)
        self.assertIn("SetProcessDpiAwarenessContext", captured["script"])
        self.assertIn("IsOffscreenProperty", captured["script"])
        self.assertIn("FromBase64String", captured["script"])
        self.assertIn("$aidNeedle = (", captured["script"])

        self.assertEqual(desktop.invoke_element("Save", hwnd="0", ps_runner=fake_ps)["error_code"], "invalid_hwnd")
        self.assertEqual(desktop.invoke_element("Save", hwnd="abc", ps_runner=fake_ps)["error_code"], "invalid_hwnd")
        self.assertEqual(
            desktop.invoke_element("Save", hwnd="1", ps_runner=lambda s, timeout_s=10.0: (0, "{bad", ""))["error_code"],
            "invalid_uia_json",
        )

    def test_focus_window_hwnd_branch_and_click_element_invoke_guards(self) -> None:
        captured: dict[str, str] = {}

        def fake_ps(script: str, timeout_s: float = 6.0):
            captured["script"] = script
            return 0, json.dumps({"hwnd": "555"}), ""

        res = desktop.focus_window(hwnd="555", ps_runner=fake_ps)
        self.assertTrue(res["ok"])
        self.assertIn("IsWindow($h)", captured["script"])

        # Pre-invoke user override aborts without invoking.
        seq = iter([{"ok": True, "x": 100, "y": 100}, {"ok": True, "x": 200, "y": 100}])
        ovr = desktop.click_element(
            "Save",
            tree_fn=lambda **_: desktop.parse_ui_tree_json(SAMPLE_UIA_JSON),
            invoke_fn=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("must not invoke after override")),
            cursor_fn=lambda: next(seq),
        )
        self.assertEqual(ovr["error_code"], "user_override")

        # Non-pattern invoke error (e.g. uia_timeout) surfaces instead of silently clicking.
        inv_err = desktop.click_element(
            "Save",
            tree_fn=lambda **_: desktop.parse_ui_tree_json(SAMPLE_UIA_JSON),
            invoke_fn=lambda *a, **kw: {"ok": False, "error_code": "uia_timeout"},
            click_fn=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("must not fall through on timeout")),
            cursor_fn=lambda: {"ok": True, "x": 10, "y": 10},
        )
        self.assertEqual(inv_err["error_code"], "uia_timeout")

    def test_ui_tree_includes_dpi_preamble(self) -> None:
        captured: dict[str, str] = {}
        desktop.ui_tree(ps_runner=lambda s, timeout_s=12.0: (captured.update({"script": s}) or (0, SAMPLE_UIA_JSON, "")))
        self.assertIn("SetProcessDpiAwarenessContext", captured["script"])

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_verify_point_owner_match_occluded_and_malformed_hwnd(self) -> None:
        u32, _ = desktop._init_win32()
        self.assertEqual(desktop.verify_point_owner(10, 10, "not-an-hwnd")["error_code"], "invalid_hwnd")
        # Malformed HWND fails closed even when expected_pid is supplied.
        self.assertEqual(desktop.verify_point_owner(10, 10, "not-an-hwnd", expected_pid=123)["error_code"], "invalid_hwnd")
        with mock.patch.object(u32, "WindowFromPoint", return_value=0):
            self.assertEqual(desktop.verify_point_owner(10, 10, "123")["error_code"], "no_window_at_point")
        with mock.patch.object(u32, "WindowFromPoint", return_value=999), mock.patch.object(
            u32, "GetAncestor", return_value=777
        ):
            self.assertEqual(desktop.verify_point_owner(10, 10, "123")["error_code"], "target_occluded")
            self.assertTrue(desktop.verify_point_owner(10, 10, "777")["ok"])

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_type_text_and_send_key_honor_user_override(self) -> None:
        with mock.patch("elora.hands.desktop.check_user_override", return_value={"override": True, "reason": "recent_input"}):
            self.assertEqual(desktop.type_text("hi", abort_on_user_input=True)["error_code"], "user_override")
            self.assertEqual(desktop.send_key("enter", abort_on_user_input=True)["error_code"], "user_override")

    def test_click_element_truncated_name_uses_prefix_not_exact(self) -> None:
        long_tree = json.dumps(
            {
                "window": {"pid": 1, "process": "app", "title": "t", "hwnd": "10"},
                "elements": [
                    {
                        "name": "A" * 200,
                        "control_type": "Button",
                        "automation_id": "btnLong",
                        "enabled": True,
                        "rect": {"left": 0, "top": 0, "right": 50, "bottom": 30},
                    }
                ],
            }
        )
        seen: dict[str, object] = {}

        def fake_inv(name, **kw):
            seen["name"] = name
            seen["exact"] = kw.get("exact")
            return {"ok": True, "method": "uia_invoke"}

        res = desktop.click_element(
            "AAA",
            tree_fn=lambda **_: desktop.parse_ui_tree_json(long_tree),
            invoke_fn=fake_inv,
            cursor_fn=lambda: {"ok": True, "x": 10, "y": 10},
        )
        self.assertTrue(res["ok"])
        self.assertFalse(seen["exact"])
        self.assertFalse(str(seen["name"]).endswith("\u2026"))

    def test_http_api_action_unarmed_ui_tree_allowed_and_click_element_denied(self) -> None:
        import urllib.error
        import urllib.request
        from elora.config import load_lanes
        from elora.router import RequestPolicy, Router
        from elora.server import create_server

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            persona = root / "persona.md"
            persona.write_text("ELORA test", encoding="utf-8")
            policy = load_policy(Path(__file__).resolve().parent.parent / "config" / "policy.json")
            lanes = load_lanes(Path(__file__).resolve().parent.parent / "config" / "lanes.json")
            router = Router(lanes, policy)
            srv, tok = create_server(
                router=router,
                policy=policy,
                request_policy=RequestPolicy(frozenset(), frozenset({"chat"})),
                persona_path=persona,
                profile_path=None,
                port=0,
            )
            import threading

            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                base = f"http://127.0.0.1:{srv.server_port}"
                headers = {
                    "Content-Type": "application/json",
                    "Origin": base,
                    "X-Elora-Token": tok,
                    "X-Elora-Client": "ui",
                }
                with mock.patch("elora.hands.desktop.ui_tree", return_value={"ok": True, "elements": [], "count": 0}):
                    req = urllib.request.Request(
                        f"{base}/api/action",
                        data=json.dumps({"kind": "desktop.ui_tree", "args": {}}).encode("utf-8"),
                        headers=headers,
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        self.assertEqual(resp.status, 200)
                req2 = urllib.request.Request(
                    f"{base}/api/action",
                    data=json.dumps({"kind": "desktop.click_element", "args": {"name": "Save"}}).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req2, timeout=5)
                self.assertEqual(ctx.exception.code, 403)
                self.assertEqual(json.loads(ctx.exception.read().decode("utf-8"))["error_code"], "hands_disarmed")
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
