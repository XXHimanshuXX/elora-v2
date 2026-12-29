"""Tests for continuous perception + self-generated goals (GOD Goal slice 2)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from elora.daemon import Daemon, GoalQueue
from elora.hands.registry import build_default_registry
from elora.loop import _looks_like_leaked_tool_syntax, run_goal
from elora.perception import Perception, _strip_code_fence, make_model_reflex
from elora.policy import GateDecision, authorize_capability
from elora.router import RequestPolicy, RouterResult


def _clean_env() -> dict:
    return {"ram_free_mb": 8000.0, "ram_total_mb": 16000.0, "c_free_gb": 100.0, "c_total_gb": 500.0}


class PerceptionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.queue = GoalQueue(self.dir / "goals.json")
        self.status_path = self.dir / "status.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _perception(self, env: dict | None = None, **kw) -> Perception:
        return Perception(
            self.queue,
            state_dir=self.dir,
            checklist=lambda: dict(_clean_env() if env is None else env),
            **kw,
        )

    def test_healthy_observation_generates_no_goals(self) -> None:
        p = self._perception()
        obs = p.perceive()
        self.assertEqual(obs["findings"], [])
        self.assertEqual(self.queue.list(), [])
        self.assertEqual(obs["generated_keys"], {})

    def test_low_ram_finding_generates_one_goal_with_origin(self) -> None:
        p = self._perception(env={**_clean_env(), "ram_free_mb": 120.0})
        obs = p.perceive()
        self.assertEqual([f["key"] for f in obs["findings"]], ["low-ram"])
        goals = self.queue.list()
        self.assertEqual(len(goals), 1)
        self.assertEqual(goals[0]["origin"], "low-ram")
        self.assertEqual(goals[0]["status"], "queued")
        self.assertEqual(goals[0]["lane"], "reasoning")
        self.assertEqual(goals[0]["hands"], ["system"])
        self.assertIn("system.observe", goals[0]["title"])

    def test_low_disk_finding(self) -> None:
        p = self._perception(env={**_clean_env(), "c_free_gb": 0.4})
        obs = p.perceive()
        self.assertEqual([f["key"] for f in obs["findings"]], ["low-disk"])
        self.assertEqual(self.queue.list()[0]["origin"], "low-disk")

    def test_repeated_failures_finding(self) -> None:
        p = self._perception(failure_streak_threshold=3)
        self.status_path.write_text(json.dumps({"last_outcome": "failed", "consecutive_failures": 3, "updated_ts": 1}), encoding="utf-8")
        obs = p.perceive()
        self.assertIn("repeated-failures", [f["key"] for f in obs["findings"]])
        self.assertEqual([g["origin"] for g in self.queue.list()], ["repeated-failures"])

    def test_below_failure_threshold_no_goal(self) -> None:
        p = self._perception(failure_streak_threshold=3)
        self.status_path.write_text(json.dumps({"last_outcome": "failed", "consecutive_failures": 2, "updated_ts": 1}), encoding="utf-8")
        obs = p.perceive()
        self.assertEqual(obs["findings"], [])
        self.assertEqual(self.queue.list(), [])

    def test_policy_denied_goal_is_surfaced(self) -> None:
        g = self.queue.enqueue("blocked thing", hands=["files"])
        self.queue.claim(g["id"])
        self.queue.fail(g["id"], "files.read:deny:Path is outside allowed roots", permanent=True)
        p = self._perception()
        obs = p.perceive()
        self.assertIn(f"policy-deny:{g['id']}", [f["key"] for f in obs["findings"]])
        self.assertEqual(len(self.queue.list()), 2)  # original + generated

    def test_goal_cooldown_prevents_spam(self) -> None:
        p = self._perception(env={**_clean_env(), "ram_free_mb": 50.0}, goal_cooldown_s=9999)
        p.perceive()
        self.assertEqual(len(self.queue.list()), 1)
        p.perceive()  # second cycle within cooldown
        self.assertEqual(len(self.queue.list()), 1)

    def test_goal_cooldown_expiry_regenerates(self) -> None:
        p = self._perception(env={**_clean_env(), "ram_free_mb": 50.0}, goal_cooldown_s=0)
        g = p.perceive()["generated_keys"]
        self.assertIn("low-ram", g)
        self.queue.claim(self.queue.list()[0]["id"])
        self.queue.complete(self.queue.list()[0]["id"], "done")
        p.perceive()
        self.assertEqual(len(self.queue.list()), 2)

    def test_dedupe_against_active_goal(self) -> None:
        # An active goal with the same origin is never duplicated even after cooldown.
        self.queue.enqueue("existing", origin="low-ram")
        p = self._perception(env={**_clean_env(), "ram_free_mb": 50.0}, goal_cooldown_s=0)
        obs = p.perceive()
        self.assertEqual(obs["generated_keys"], {})
        self.assertEqual(len(self.queue.list()), 1)

    def test_only_one_goal_generated_per_cycle(self) -> None:
        p = self._perception(env={**_clean_env(), "ram_free_mb": 50.0, "c_free_gb": 0.2})
        obs = p.perceive()
        self.assertEqual(len(obs["findings"]), 2)
        self.assertEqual(len(obs["generated_keys"]), 1)
        self.assertEqual(len(self.queue.list()), 1)

    def test_checklist_exception_is_captured_not_raised(self) -> None:
        def boom() -> dict:
            raise RuntimeError("probe exploded")

        p = Perception(self.queue, state_dir=self.dir, checklist=boom)
        obs = p.perceive()
        self.assertIn("probe exploded", obs.get("env_error", ""))
        self.assertEqual(obs["findings"], [])

    def test_episodes_persist_bounded_and_reloadable(self) -> None:
        p = self._perception()
        for _ in range(205):
            p.perceive()
        lines = (self.dir / "perception.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 200)
        self.assertEqual(json.loads(lines[-1])["ts"] > 0, True)
        self.assertEqual(len(p.recent_episodes(5)), 5)
        self.assertFalse((self.dir / "reflections.md").is_file())  # idle cycles do not bloat scratchpad
        # cooldown state survives restart via episodes
        p2 = self._perception(env={**_clean_env(), "ram_free_mb": 10.0}, goal_cooldown_s=9999)
        p2._last_generated["low-ram"] = 9_999_999_999
        self.assertEqual(len(p2.perceive()["generated_keys"]), 0)
        self.assertTrue((self.dir / "reflections.md").is_file())  # findings DO write reflections

    def test_reflex_goal_is_added_when_model_returns_one(self) -> None:
        p = self._perception()
        obs = p.perceive(reflex_fn=lambda o: {"key": "disk-health", "message": "SMART warning", "goal": "Check drive health"})
        self.assertIn("disk-health", [f["key"] for f in obs["findings"]])
        self.assertEqual(self.queue.list()[0]["origin"], "disk-health")

    def test_reflex_exception_is_captured(self) -> None:
        p = self._perception()

        def bad(_o):
            raise ValueError("model down")

        obs = p.perceive(reflex_fn=bad)
        self.assertIn("model down", obs.get("reflex_error", ""))
        self.assertEqual(obs["findings"], [])

    def test_model_reflex_parses_json(self) -> None:
        class R:
            ok = True
            text = '```json\n{"key": "ram", "message": "high pressure", "goal": "free memory"}\n```'

        class Router:
            def ask(self, messages, lane, request_policy):
                return R()

        reflex = make_model_reflex(Router(), None)
        out = reflex({"queue": {}, "env": _clean_env()})
        self.assertEqual(out, {"key": "ram", "message": "high pressure", "goal": "free memory"})

    def test_model_reflex_empty_or_invalid_returns_empty(self) -> None:
        class R:
            ok = True
            text = "{}"

        class Router:
            def ask(self, messages, lane, request_policy):
                return R()

        reflex = make_model_reflex(Router(), None)
        self.assertEqual(reflex({"env": _clean_env()}), {})
        self.assertEqual(_strip_code_fence("```json\nx\n```"), "x")
        self.assertEqual(_strip_code_fence("plain"), "plain")

    def test_model_reflex_failed_call_returns_empty(self) -> None:
        class R:
            ok = False
            text = ""

        class Router:
            def ask(self, messages, lane, request_policy):
                return R()

        reflex = make_model_reflex(Router(), None)
        self.assertEqual(reflex({"env": _clean_env()}), {})


class SystemObserveAndLoopGuardTests(unittest.TestCase):
    def test_observe_ram_and_disks_return_real_readings(self) -> None:
        from elora.hands.system import observe_system

        ram = observe_system({"name": "ram"}, None)
        self.assertTrue(ram["ok"])
        self.assertIn("free_mb", ram)
        self.assertIn("total_mb", ram)
        disks = observe_system({"name": "disks"}, None)
        self.assertTrue(disks["ok"])
        self.assertIn("C:", disks)
        self.assertIn("D:", disks)

    def test_observe_rejects_unknown_name(self) -> None:
        from elora.hands.system import observe_system

        out = observe_system({"name": "shutdown"}, None)
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], "deny")

    def test_policy_allows_only_read_only_names(self) -> None:
        self.assertEqual(authorize_capability("system.observe", {"name": "ram"}, None).status, "allow")
        self.assertEqual(authorize_capability("system.observe", {"name": "disks"}, None).status, "allow")
        self.assertEqual(authorize_capability("system.observe", {"name": "anything_else"}, None).status, "deny")
        self.assertEqual(authorize_capability("system.observe", {}, None).status, "deny")

    def test_registry_executes_observe_only_when_system_hand_enabled(self) -> None:
        reg = build_default_registry()
        self.assertIn("system.observe", reg.capabilities_for(["system"]))
        self.assertEqual(reg.schemas_for([]), [])
        ok = reg.execute("system.observe", {"name": "ram"}, None, enabled_groups=["system"])
        self.assertTrue(ok["ok"], ok)
        denied = reg.execute("system.observe", {"name": "ram"}, None, enabled_groups=[])
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["error"], "hand_not_enabled")

    def test_leaked_tool_syntax_detection(self) -> None:
        self.assertTrue(_looks_like_leaked_tool_syntax('<|tool_call>call:googlecloud:mcp:list_processes<|tool_call|>'))
        self.assertTrue(_looks_like_leaked_tool_syntax("x </|tool_call> y"))
        self.assertFalse(_looks_like_leaked_tool_syntax("Free RAM is 396 MB, which is low."))
        self.assertFalse(_looks_like_leaked_tool_syntax(""))

    def test_run_goal_treats_leaked_syntax_as_failure_not_done(self) -> None:
        from tests.test_loop import _make_policy

        with tempfile.TemporaryDirectory() as td:
            pol = _make_policy(Path(td))
            reg = build_default_registry()

            class R:
                def ask(self, *a, **k):
                    return RouterResult(ok=True, text='<|tool_call>call:foo<|tool_call|>', provider="p", model="m", outcome="ok")

            out = run_goal("diagnose", R(), reg, pol, RequestPolicy(frozenset({"p"})), ["system"], "SYS")
            self.assertEqual(out["status"], "error")
            self.assertEqual(out["blocked"], "leaked_tool_syntax")

    def test_run_goal_with_system_hand_executes_observe_for_real(self) -> None:
        from tests.test_loop import _make_policy

        with tempfile.TemporaryDirectory() as td:
            pol = _make_policy(Path(td))
            reg = build_default_registry()

            class R:
                def __init__(self):
                    self.calls = 0

                def ask(self, messages, *a, **k):
                    self.calls += 1
                    if self.calls == 1:
                        return RouterResult(
                            ok=True,
                            tool_calls=[{"id": "t1", "type": "function", "function": {"name": "system.observe", "arguments": '{"name":"ram"}'}}],
                        )
                    return RouterResult(ok=True, text="Free RAM observed above.", provider="p", model="m", outcome="ok")

            r = R()
            out = run_goal("check ram", r, reg, pol, RequestPolicy(frozenset({"p"})), ["system"], "SYS")
            self.assertEqual(out["status"], "done")
            self.assertIn("Free RAM", out["text"])


class DaemonPerceptionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.queue = GoalQueue(self.dir / "goals.json")
        self.daemon = Daemon(self.queue, self.dir / "status.json")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_perceive_hook_runs_and_heartbeat_records_findings(self) -> None:
        p = Perception(
            self.queue,
            state_dir=self.dir,
            checklist=lambda: {**_clean_env(), "ram_free_mb": 42.0},
            goal_cooldown_s=9999,
        )
        # Perception runs first, so a goal it generates is picked up in the same cycle.
        r1 = self.daemon.run_once(lambda g: {"status": "done", "text": "recovered"}, perceive=p.perceive)
        self.assertEqual(r1["outcome"], "done")
        self.assertEqual(len(self.queue.list()), 1)
        self.assertEqual(self.queue.list()[0]["status"], "done")
        st = self.daemon.read_status()
        self.assertEqual(len(st["perception"]["findings"]), 1)
        self.assertEqual(st["perception"]["generated_keys"].keys(), {"low-ram"})

    def test_broken_perception_hook_does_not_stall_daemon(self) -> None:
        def boom():
            raise RuntimeError("perception exploded")

        r = self.daemon.run_once(lambda g: {"status": "done"}, perceive=boom)
        self.assertEqual(r["outcome"], "idle")
        st = self.daemon.read_status()
        self.assertIn("perception exploded", st["perception"]["error"])

    def test_consecutive_failures_counter(self) -> None:
        self.queue.enqueue("will fail")
        self.daemon.run_once(lambda g: {"status": "failed", "error": "nope"})
        self.assertEqual(self.daemon.read_status()["consecutive_failures"], 1)
        self.queue.retry(self.queue.list()[0]["id"])
        self.daemon.run_once(lambda g: {"status": "failed", "error": "nope"})
        self.assertEqual(self.daemon.read_status()["consecutive_failures"], 2)
        self.queue.retry(self.queue.list()[0]["id"])
        self.daemon.run_once(lambda g: {"status": "done", "text": "ok"})
        self.assertEqual(self.daemon.read_status()["consecutive_failures"], 0)

    def test_policy_denied_goal_retires_after_one_attempt(self) -> None:
        self.queue.enqueue("read a blocked path", hands=["files"], max_attempts=5)
        r = self.daemon.run_once(lambda g: {"status": "failed", "error": "files.read:deny:Path is outside allowed roots"})
        self.assertEqual(r["outcome"], "failed")
        goal = self.queue.list()[0]
        self.assertEqual(goal["status"], "failed")
        self.assertEqual(goal["attempts"], 1)
        # next cycle must not pick it up again
        r2 = self.daemon.run_once(lambda g: {"status": "done"})
        self.assertEqual(r2["outcome"], "idle")

    def test_transient_failure_still_retries(self) -> None:
        self.queue.enqueue("flaky goal", max_attempts=3)
        self.daemon.run_once(lambda g: {"status": "failed", "error": "timeout talking to provider"})
        self.assertEqual(self.queue.list()[0]["status"], "queued")
        self.assertEqual(self.queue.list()[0]["attempts"], 1)

    def test_end_to_end_self_heal_goal_from_failures(self) -> None:
        p = Perception(self.queue, state_dir=self.dir, checklist=_clean_env, failure_streak_threshold=1, goal_cooldown_s=9999)
        # Simulate a prior failure streak on disk; the next daemon cycle self-generates a repair goal.
        (self.dir / "status.json").write_text(json.dumps({"last_outcome": "failed", "consecutive_failures": 2}), encoding="utf-8")
        r1 = self.daemon.run_once(lambda g: {"status": "done", "text": "diagnosed"}, perceive=p.perceive)
        self.assertEqual(r1["outcome"], "done")
        goals = self.queue.list()
        self.assertEqual(len(goals), 1)
        self.assertEqual(goals[0]["origin"], "repeated-failures")
        self.assertEqual(goals[0]["status"], "done")


if __name__ == "__main__":
    unittest.main()
