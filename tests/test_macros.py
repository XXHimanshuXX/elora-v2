"""Slice C tests: declarative macro validation, exact routing, 0-LLM run, halt abort, and export safety."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from elora.macros import MacroEngine, validate_macro


class _FakeRegistry:
    def __init__(self, tools: dict[str, dict] | None = None, on_exec=None) -> None:
        self._specs = {k: object() for k in (tools or {"system.observe": {}, "desktop.windows": {}, "desktop.snap_window": {}})}
        self.calls: list[tuple[str, dict]] = []
        self._on_exec = on_exec

    def execute(self, tool: str, args: dict, policy) -> dict:
        self.calls.append((tool, dict(args)))
        if self._on_exec:
            return self._on_exec(tool, args)
        return {"ok": True, "tool": tool}


class MacroTests(unittest.TestCase):
    def test_rejects_unknown_tool_and_shell_injection(self) -> None:
        tools = {"system.observe", "shell.run"}
        with self.assertRaises(ValueError):
            validate_macro({"name": "bad", "triggers": [], "steps": [{"tool": "eval.code", "args": {}}]}, known_tools=tools)
        with self.assertRaises(ValueError):
            validate_macro({"name": "inj", "triggers": [], "steps": [{"tool": "shell.run", "args": {"cmd": "dir && del /q"}}]}, known_tools=tools)

        with tempfile.TemporaryDirectory() as td:
            md = Path(td) / "config" / "macros"
            md.mkdir(parents=True, exist_ok=True)
            (md / "echo.json").write_text(json.dumps({
                "name": "echo", "approved": True, "triggers": ["echo"],
                "params": {"msg": {"type": "str"}},
                "steps": [{"tool": "system.observe", "args": {"name": "{{msg}}"}}],
            }), encoding="utf-8")
            eng = MacroEngine(Path(td), registry=_FakeRegistry(), macros_dir=md, state_dir=Path(td) / "state")
            with self.assertRaises(ValueError):
                eng.preview("echo", {"msg": "ram; rm -rf /"})

    def test_exact_vs_ambiguous_trigger_routing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            md = Path(td) / "config" / "macros"
            md.mkdir(parents=True, exist_ok=True)
            (md / "a.json").write_text(json.dumps({
                "name": "a", "approved": True, "triggers": ["check vitals", "dup"],
                "steps": [{"tool": "system.observe", "args": {"name": "ram"}}],
            }), encoding="utf-8")
            (md / "b.json").write_text(json.dumps({
                "name": "b", "approved": True, "triggers": ["dup"],
                "steps": [{"tool": "desktop.windows", "args": {}}],
            }), encoding="utf-8")
            eng = MacroEngine(Path(td), registry=_FakeRegistry(), macros_dir=md, state_dir=Path(td) / "state")
            self.assertEqual(eng.match_exact_trigger("Check Vitals!")["name"], "a")
            self.assertIsNone(eng.match_exact_trigger("check vitals please"))
            self.assertIsNone(eng.match_exact_trigger("dup"))  # ambiguous -> fall through

    def test_zero_token_run_preview_disarmed_and_halt_abort(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            md = Path(td) / "config" / "macros"
            md.mkdir(parents=True, exist_ok=True)
            (md / "desk.json").write_text(json.dumps({
                "name": "desk", "approved": True, "triggers": ["tidy desk"],
                "steps": [
                    {"tool": "system.observe", "args": {"name": "ram"}},
                    {"tool": "desktop.snap_window", "args": {"slot": "left"}},
                ],
            }), encoding="utf-8")
            events: list[str] = []
            reg = _FakeRegistry()
            eng = MacroEngine(
                Path(td),
                registry=reg,
                macros_dir=md,
                state_dir=Path(td) / "state",
                event_emit=lambda organ, etype, severity="info", payload=None, ttl_s=60: events.append(etype),
            )
            prev = eng.preview("desk")
            self.assertTrue(prev["dry_run"])
            self.assertTrue(prev["requires_armed"])
            self.assertEqual(reg.calls, [])

            # Disarmed blocked
            dis = eng.run("desk", policy=None, owner_granted=True, desktop_armed=False)
            self.assertFalse(dis["ok"])
            self.assertEqual(dis["error_code"], "hands_disarmed")

            # Mid-macro halt aborts before step 2
            step_hits = [0]

            def halt_after_first() -> bool:
                return step_hits[0] >= 1

            def on_exec(tool, args):
                step_hits[0] += 1
                return {"ok": True}

            reg._on_exec = on_exec
            ab = eng.run("desk", policy=None, owner_granted=True, desktop_armed=True, halt_check=halt_after_first)
            self.assertTrue(ab["aborted"])
            self.assertEqual(ab["abort_reason"], "halted")
            self.assertEqual(len(ab["completed_steps"]), 1)
            self.assertIn("stage.intent", events)
            self.assertIn("stage.execute", events)
            self.assertIn("stage.verify", events)

            # Unblocked clean run
            reg._on_exec = None
            reg.calls.clear()
            ok = eng.run("desk", policy=None, owner_granted=True, desktop_armed=True)
            self.assertTrue(ok["ok"])
            self.assertTrue(ok["zero_token"])
            self.assertEqual(len(reg.calls), 2)

    def test_export_last_creates_unapproved_draft(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sd = Path(td) / "state"
            sd.mkdir(parents=True, exist_ok=True)
            (sd / "actions.jsonl").write_text(
                json.dumps({"capability": "system.observe", "args": {"name": "ram"}}) + "\n"
                + json.dumps({"capability": "desktop.snap_window", "args": {"slot": "left"}}) + "\n",
                encoding="utf-8",
            )
            eng = MacroEngine(Path(td), registry=_FakeRegistry(), macros_dir=Path(td) / "config" / "macros", state_dir=sd)
            exp = eng.export_last("my_draft")
            self.assertTrue(exp["ok"])
            self.assertFalse(exp["approved"])
            res = eng.run("my_draft", policy=None, owner_granted=True, desktop_armed=True)
            self.assertFalse(res["ok"])
            self.assertEqual(res["error_code"], "macro_not_approved")

    def test_failing_step_always_populates_non_empty_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            md = Path(td) / "config" / "macros"
            md.mkdir(parents=True, exist_ok=True)
            (md / "err_test.json").write_text(json.dumps({
                "name": "err_test", "approved": True, "triggers": [],
                "steps": [
                    {"tool": "system.observe", "args": {"name": "ram"}, "on_error": "continue"},
                    {"tool": "desktop.windows", "args": {}, "on_error": "continue"},
                ],
            }), encoding="utf-8")

            def fake_exec(tool, args):
                if tool == "system.observe":
                    return {"ok": False, "status": "deny", "error": "Desktop hands require owner full authority"}
                return {"ok": False}

            reg = _FakeRegistry(on_exec=fake_exec)
            eng = MacroEngine(Path(td), registry=reg, macros_dir=md, state_dir=Path(td) / "state")
            out = eng.run("err_test", policy=None, owner_granted=False, desktop_armed=False)
            self.assertFalse(out["ok"])
            self.assertEqual(out["completed_steps"][0]["error"], "Desktop hands require owner full authority")
            self.assertEqual(out["completed_steps"][1]["error"], "step_failed")
            self.assertTrue(all(s["error"] for s in out["completed_steps"]))

    def test_check_vitals_macro_succeeds_cleanly(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        reg = _FakeRegistry(on_exec=lambda tool, args: {"ok": True, "tool": tool})
        eng = MacroEngine(repo_root, registry=reg)
        out = eng.run("check_vitals", policy=None, owner_granted=True, desktop_armed=False)
        self.assertTrue(out["ok"])
        self.assertTrue(out["zero_token"])
        self.assertEqual([s["tool"] for s in out["completed_steps"]], ["system.observe", "desktop.windows"])
        self.assertTrue(all(s["ok"] for s in out["completed_steps"]))


if __name__ == "__main__":
    unittest.main()
