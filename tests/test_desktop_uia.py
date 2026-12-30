"""Unit tests for ELORA Windows UI Automation hands and physical-input override."""

from __future__ import annotations

import json
import sys
import unittest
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
                "name": "Save As...",
                "control_type": "MenuItem",
                "automation_id": "menuSaveAs",
                "enabled": True,
                "rect": {"left": 10, "top": 20, "right": 110, "bottom": 50},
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
        ],
    }
)


class DesktopUiaTests(unittest.TestCase):
    def test_parse_ui_tree_json_normalizes_and_filters_empty_rects(self) -> None:
        parsed = desktop.parse_ui_tree_json(SAMPLE_UIA_JSON)
        self.assertTrue(parsed["ok"])
        self.assertEqual(parsed["window"]["process"], "explorer")
        self.assertEqual(parsed["count"], 3)
        first = parsed["elements"][0]
        self.assertEqual(first["control_type"], "Button")
        self.assertEqual(first["rect"]["cx"], 140)
        self.assertEqual(first["rect"]["cy"], 220)

    def test_parse_ui_tree_json_handles_errors_and_bad_json(self) -> None:
        self.assertFalse(desktop.parse_ui_tree_json("")["ok"])
        self.assertEqual(desktop.parse_ui_tree_json("{bad")["error_code"], "invalid_uia_json")
        err = desktop.parse_ui_tree_json(json.dumps({"error": "window_not_found"}))
        self.assertFalse(err["ok"])
        self.assertEqual(err["error_code"], "window_not_found")

    def test_match_ui_element_prefers_exact_then_automation_id_then_partial(self) -> None:
        elements = desktop.parse_ui_tree_json(SAMPLE_UIA_JSON)["elements"]
        self.assertEqual(desktop.match_ui_element(elements, "save")["automation_id"], "btnSave")
        self.assertEqual(desktop.match_ui_element(elements, "menuSaveAs")["name"], "Save As...")
        self.assertIsNone(desktop.match_ui_element(elements, "Save A", exact=True))
        self.assertEqual(desktop.match_ui_element(elements, "Save A")["automation_id"], "menuSaveAs")
        self.assertIsNone(desktop.match_ui_element(elements, "Disabled OK"))
        self.assertIsNone(desktop.match_ui_element(elements, "save", control_type="Edit"))

    def test_check_user_override_detects_cursor_delta_and_recent_input(self) -> None:
        moved = desktop.check_user_override(
            (100, 100),
            threshold_px=25,
            cursor_fn=lambda: {"ok": True, "x": 140, "y": 100},
            last_input_fn=lambda: {"ok": True, "age_ms": 5000},
        )
        self.assertTrue(moved["override"])
        self.assertEqual(moved["reason"], "cursor_moved")
        self.assertEqual(moved["dx"], 40)

        still = desktop.check_user_override(
            (100, 100),
            threshold_px=25,
            min_idle_ms=200,
            cursor_fn=lambda: {"ok": True, "x": 105, "y": 104},
            last_input_fn=lambda: {"ok": True, "age_ms": 5000},
        )
        self.assertFalse(still["override"])

        recent = desktop.check_user_override(
            (100, 100),
            threshold_px=25,
            min_idle_ms=500,
            cursor_fn=lambda: {"ok": True, "x": 100, "y": 100},
            last_input_fn=lambda: {"ok": True, "age_ms": 80},
        )
        self.assertTrue(recent["override"])
        self.assertEqual(recent["reason"], "recent_input")

    def test_click_element_forwards_center_and_expected_cursor(self) -> None:
        captured: dict[str, object] = {}

        def fake_click(x, y, **kw):
            captured["x"] = x
            captured["y"] = y
            captured.update(kw)
            return {"ok": True, "x": x, "y": y}

        res = desktop.click_element(
            "Save",
            tree_fn=lambda **_: desktop.parse_ui_tree_json(SAMPLE_UIA_JSON),
            click_fn=fake_click,
            cursor_fn=lambda: {"ok": True, "x": 500, "y": 600},
        )
        self.assertTrue(res["ok"])
        self.assertEqual(captured["x"], 140)
        self.assertEqual(captured["y"], 220)
        self.assertEqual(captured["expected_cursor"], (500, 600))
        self.assertTrue(captured["abort_on_user_move"])

    def test_click_element_reports_override_and_missing(self) -> None:
        missing = desktop.click_element(
            "Nonexistent Button",
            tree_fn=lambda **_: desktop.parse_ui_tree_json(SAMPLE_UIA_JSON),
            click_fn=lambda *a, **kw: {"ok": True},
            cursor_fn=lambda: {"ok": True, "x": 10, "y": 10},
        )
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["error_code"], "element_not_found")

        overridden = desktop.click_element(
            "Save",
            tree_fn=lambda **_: desktop.parse_ui_tree_json(SAMPLE_UIA_JSON),
            click_fn=lambda *a, **kw: {"ok": False, "error_code": "user_override", "reason": "cursor_moved"},
            cursor_fn=lambda: {"ok": True, "x": 10, "y": 10},
        )
        self.assertFalse(overridden["ok"])
        self.assertEqual(overridden["error_code"], "user_override")

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_click_screen_aborts_before_click_when_user_moved_cursor(self) -> None:
        with mock.patch.object(desktop.ctypes.windll.user32, "SetCursorPos") as set_pos, mock.patch.object(
            desktop.ctypes.windll.user32, "mouse_event"
        ) as mouse_ev:
            res = desktop.click_screen(
                200,
                200,
                abort_on_user_move=True,
                expected_cursor=(100, 100),
                threshold_px=20,
                cursor_fn=lambda: {"ok": True, "x": 160, "y": 100},
            )
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "user_override")
        set_pos.assert_not_called()
        mouse_ev.assert_not_called()

    def test_registry_and_policy_include_new_uia_tools(self) -> None:
        reg = build_default_registry()
        caps = reg.capabilities_for(reg.all_groups())
        self.assertIn("desktop.ui_tree", caps)
        self.assertIn("desktop.click_element", caps)
        self.assertEqual(len(caps), 22)

        policy = load_policy(Path(__file__).resolve().parent.parent / "config" / "policy.json")
        from dataclasses import replace

        restricted = replace(policy, full_authority=False)
        full = replace(policy, full_authority=True)
        for cap in ("desktop.ui_tree", "desktop.click_element"):
            self.assertEqual(authorize_capability(cap, {}, restricted).status, "deny")
            self.assertEqual(authorize_capability(cap, {}, full).status, "allow")

        self.assertFalse(desktop_hands.click_element({}, full)["ok"])


if __name__ == "__main__":
    unittest.main()
