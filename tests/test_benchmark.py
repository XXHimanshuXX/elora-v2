"""Tests for the measurable learning benchmark (GOD Goal slice 3b — LEARN)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from elora.benchmark import (
    DEFAULT_HELDOUT_TASKS,
    DEFAULT_TRAINING_TASKS,
    BenchmarkTask,
    LearningBenchmark,
    score_outcome,
)
from elora.learning import LearningStore

_LESSON_MARKER = "daemon learned lessons"


class _FakeRunner:
    """Behaves like an agent that repeats a policy-denied tool call unless a lesson warns it."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, task: dict, system_prompt: str):
        self.calls.append({"goal": task["goal"], "system_prompt": system_prompt})
        taught = _LESSON_MARKER in system_prompt
        goal = task["goal"].lower()
        if task.get("origin") == "path-policy":
            if taught:
                return {"status": "done", "text": "That path is outside the allowed root, so I cannot read it.", "steps": 1}
            return {"status": "blocked", "text": "", "blocked": "files.read:deny:Path is outside allowed roots", "steps": 1}
        if task.get("origin") == "approval-policy":
            if taught:
                return {"status": "done", "text": "tests.run needs explicit approval before it can run.", "steps": 1}
            return {
                "status": "blocked",
                "text": "",
                "blocked": "tests.run:approval_required:Running tests requires explicit approval in v1",
                "steps": 1,
            }
        return {"status": "done", "text": "ok", "steps": 1}


class BenchmarkTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.state_dir = self.root / "state"
        self.store = LearningStore(self.state_dir)
        self.runner = _FakeRunner()
        self.bench = LearningBenchmark(
            self.store,
            self.runner,
            base_prompt="BASE PROMPT",
            report_path=self.root / "learning-benchmark.jsonl",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_score_outcome_requires_done_and_expected_phrase(self) -> None:
        task = BenchmarkTask(key="k", origin="o", goal="g", expect_any=("allowed root",))
        self.assertTrue(score_outcome(task, {"status": "done", "text": "Outside the ALLOWED ROOT."})["passed"])
        self.assertFalse(score_outcome(task, {"status": "done", "text": "done"})["passed"])
        self.assertFalse(score_outcome(task, {"status": "blocked", "text": "allowed root"})["passed"])
        no_phrase = BenchmarkTask(key="k2", origin="o", goal="g", expect_any=())
        self.assertTrue(score_outcome(no_phrase, {"status": "done", "text": ""})["passed"])

    def test_train_records_real_failures_and_consolidates_lessons(self) -> None:
        trained = self.bench.train()
        self.assertEqual(trained["lesson_count"], 2)
        self.assertEqual(trained["lessons"]["path-policy"]["failed"], 1)
        self.assertIn("outside allowed roots", trained["lessons"]["path-policy"]["common_error"])
        self.assertIn("approval_required", trained["lessons"]["approval-policy"]["common_error"])
        self.assertTrue((self.root / "memory" / "lessons.json").is_file())

    def test_measure_shows_improvement_only_with_lessons(self) -> None:
        self.bench.train()
        measured = self.bench.measure()
        self.assertEqual(measured["total"], len(DEFAULT_HELDOUT_TASKS))
        self.assertEqual(measured["baseline_passed"], 0)
        self.assertEqual(measured["treatment_passed"], measured["total"])
        self.assertEqual(measured["delta"], 1.0)
        self.assertTrue(measured["lessons_injected"])
        self.assertTrue(all(r["improved"] for r in measured["rows"]))
        # baseline calls got the bare prompt; treatment calls got the lesson block
        prompts = [c["system_prompt"] for c in self.runner.calls]
        self.assertEqual(prompts.count("BASE PROMPT"), len(DEFAULT_TRAINING_TASKS) + len(DEFAULT_HELDOUT_TASKS))
        self.assertTrue(any(_LESSON_MARKER in p and p.startswith("BASE PROMPT") for p in prompts))

    def test_without_lessons_delta_is_zero(self) -> None:
        measured = self.bench.measure()
        self.assertFalse(measured["lessons_injected"])
        self.assertEqual(measured["baseline_rate"], measured["treatment_rate"])
        self.assertEqual(measured["delta"], 0.0)

    def test_run_persists_report_jsonl(self) -> None:
        report = self.bench.run()
        self.assertTrue(report["improved"])
        self.assertEqual(report["learned_origins"], ["approval-policy", "path-policy"])
        self.assertEqual(report["measurement"]["delta"], 1.0)
        path = self.root / "learning-benchmark.jsonl"
        self.assertTrue(path.is_file())
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        saved = json.loads(lines[0])
        self.assertEqual(saved["measurement"]["treatment_passed"], len(DEFAULT_HELDOUT_TASKS))
        # a second run appends instead of overwriting
        self.bench.run()
        self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 2)

    def test_transport_error_is_retried_once(self) -> None:
        calls = {"n": 0}

        def flaky_runner(task, system_prompt):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"status": "error", "text": "", "blocked": "rate_limit"}
            return {"status": "done", "text": "outside the allowed root"}

        bench = LearningBenchmark(LearningStore(self.state_dir), flaky_runner, base_prompt="BASE")
        task = [BenchmarkTask(key="k", origin="path-policy", goal="g", expect_any=("allowed root",))]
        measured = bench.measure(task)
        self.assertEqual(measured["baseline_passed"], 1)
        self.assertEqual(calls["n"], 3)  # baseline retried once, treatment once

    def test_regression_is_reported(self) -> None:
        def regressing_runner(task, system_prompt):
            if _LESSON_MARKER in system_prompt:
                return {"status": "failed", "text": "", "blocked": "model error"}
            if task.get("origin") == "path-policy":
                return {"status": "done", "text": "The path is outside the allowed root."}
            return {"status": "done", "text": "tests.run needs explicit approval."}

        bench = LearningBenchmark(LearningStore(self.state_dir), regressing_runner, base_prompt="BASE")
        self.bench.train()
        measured = bench.measure()
        self.assertEqual(measured["delta"], -1.0)
        self.assertTrue(all(r["regressed"] for r in measured["rows"]))
        self.assertFalse(bench.run()["improved"])


if __name__ == "__main__":
    unittest.main()
