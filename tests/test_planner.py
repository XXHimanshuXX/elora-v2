"""Tests for the goal planner, rubric judge gate, and dynamic ledger router ranking."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from elora.config import LaneTarget, load_policy
from elora.daemon import GoalQueue, make_goal_executor
from elora.planner import decompose_goal, judge_result
from elora.router import MetadataLedger, RequestPolicy, Router


class PlannerTests(unittest.TestCase):
    def test_decompose_multi_part_goal(self) -> None:
        steps = decompose_goal("Check free RAM then check disk space then summarize findings")
        self.assertGreaterEqual(len(steps), 3)
        self.assertIn("Check free RAM", steps[0])

    def test_decompose_tool_goal(self) -> None:
        steps = decompose_goal("Inspect listening ports on this PC")
        self.assertGreaterEqual(len(steps), 2)
        self.assertTrue(any("tool" in s.lower() for s in steps))

    def test_judge_passes_grounded_tool_result(self) -> None:
        res = judge_result(
            "Check free RAM using system.observe",
            {"status": "done", "text": "RAM free is 620 MB out of 8064 MB total according to system.observe."},
            trace=[{"capability": "system.observe", "ok": True}],
        )
        self.assertTrue(res["passed"])
        self.assertEqual(res["score"], 10.0)

    def test_judge_blocks_ungrounded_tool_goal(self) -> None:
        res = judge_result(
            "Check current RAM and disk space",
            {"status": "done", "text": "Your system probably has enough RAM and disk space available."},
            trace=[],
        )
        self.assertTrue(res["score"] < 10.0)
        self.assertTrue(any("0 tools" in r for r in res["reasons"]))

    def test_judge_hard_fails_leaked_dsml_markup(self) -> None:
        res = judge_result(
            "Check RAM",
            {"status": "done", "text": "<｜DSML｜ invoke name=\"system.observe\">"},
            trace=[],
        )
        self.assertFalse(res["passed"])
        self.assertEqual(res["dimensions"]["cleanliness"], 0.0)

    def test_judge_passes_exact_reply_without_tools(self) -> None:
        res = judge_result(
            "Reply with exactly: ready",
            {"status": "done", "text": "ready"},
            trace=[],
        )
        self.assertTrue(res["passed"])
        self.assertGreaterEqual(res["score"], 8.0)


class DynamicRouterRankingTests(unittest.TestCase):
    def test_healthy_faster_target_ranked_above_degraded(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ledger_path = Path(td) / "ledger.jsonl"
            rows = [
                # slow/degraded primary (1/5 ok)
                *[{"lane": "coding", "provider": "bad", "model": "m1", "outcome": "timeout", "latency_ms": 18000}] * 4,
                {"lane": "coding", "provider": "bad", "model": "m1", "outcome": "ok", "latency_ms": 15000},
                # healthy secondary (4/4 ok, 2s)
                *[{"lane": "coding", "provider": "good", "model": "m2", "outcome": "ok", "latency_ms": 2000}] * 4,
            ]
            ledger_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            t1 = LaneTarget(
                provider="bad", base_url="https://a.example/v1", key_env="K1", model="m1", timeout_s=15,
                enabled=True, billing_verified_at="2026-12-29", data_policy_reviewed=True,
                allowed_data_categories=frozenset({"chat", "code"}),
            )
            t2 = LaneTarget(
                provider="good", base_url="https://b.example/v1", key_env="K2", model="m2", timeout_s=15,
                enabled=True, billing_verified_at="2026-12-29", data_policy_reviewed=True,
                allowed_data_categories=frozenset({"chat", "code"}),
            )
            policy = load_policy(Path(__file__).resolve().parent.parent / "config" / "policy.json")
            router = Router(
                {"coding": [t1, t2]},
                policy,
                ledger=MetadataLedger(ledger_path),
            )
            rp = RequestPolicy(frozenset({"bad", "good"}), frozenset({"chat", "code"}))
            ordered = router.eligible_targets("coding", rp)
            self.assertEqual([t.provider for t in ordered], ["good", "bad"])


if __name__ == "__main__":
    unittest.main()
