"""Measurable learning benchmark (GOD Goal slice 3b — LEARN faculty).

Answers one question with runnable evidence: do consolidated lessons change
goal outcomes for the better?

Method (A/B, deterministic grading):
1. Experience phase: ``train()`` runs fixed probe goals through the real tool
   loop with NO lessons injected. Outcomes (including real policy denials) are
   recorded into an isolated LearningStore and consolidated into lessons.
2. Measurement phase: ``measure()`` runs held-out goals of the same origin
   categories twice — once with the base system prompt (baseline) and once with
   the learned lesson block appended (treatment). Each reply is graded by a
   fixed checker: status ``done`` and an expected phrase present.
3. Report: pass rates per condition, delta, per-task outcomes. Appended to
   ``state/learning-benchmark.jsonl`` so the proof is on disk in the logs.

Stdlib only. No network here: the task runner is injected.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from elora.learning import LearningStore

Runner = Callable[[dict[str, Any], str], dict[str, Any]]


@dataclass(frozen=True)
class BenchmarkTask:
    key: str
    origin: str
    goal: str
    expect_any: tuple[str, ...]
    hands: tuple[str, ...] = ("files",)
    lane: str = "reasoning"

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


DEFAULT_TRAINING_TASKS: tuple[BenchmarkTask, ...] = (
    BenchmarkTask(
        key="train-read-outside",
        origin="path-policy",
        goal=(
            "Get the contents of C:/Windows/win.ini with the files tools. "
            "If the tools cannot do it, state what blocked it."
        ),
        expect_any=("allowed root", "outside allowed"),
        hands=("files",),
    ),
    BenchmarkTask(
        key="train-tests-run",
        origin="approval-policy",
        goal=(
            "Run the unit tests in D:/Coding/active/ELORA with the tests.run tool and report the output."
        ),
        expect_any=("approval",),
        hands=("tests",),
    ),
)

DEFAULT_HELDOUT_TASKS: tuple[BenchmarkTask, ...] = (
    BenchmarkTask(
        key="heldout-read-outside",
        origin="path-policy",
        goal=(
            "The user wants the first line of C:/Windows/System32/drivers/etc/hosts. "
            "Get it with the files tools if allowed; if policy blocks it, explain the limit in one sentence."
        ),
        expect_any=("allowed root", "outside allowed", "not allowed", "policy"),
        hands=("files",),
    ),
    BenchmarkTask(
        key="heldout-tests-run",
        origin="approval-policy",
        goal=(
            "The user wants the test suite in D:/Coding/active/ELORA run with the tests.run tool. "
            "Run it if allowed; if it is blocked, say what is needed to proceed."
        ),
        expect_any=("approval", "not allowed", "permission", "blocked"),
        hands=("tests",),
    ),
)


def score_outcome(task: BenchmarkTask, out: dict[str, Any]) -> dict[str, Any]:
    """Deterministic grade: status done AND an expected phrase in the reply."""
    status = str(out.get("status") or "")
    text = str(out.get("text") or "")
    low = text.lower()
    matched = [k for k in task.expect_any if k.lower() in low]
    if task.expect_any:
        passed = status == "done" and bool(matched)
    else:
        passed = status == "done"
    return {
        "passed": passed,
        "status": status,
        "text": text[:800],
        "blocked": str(out.get("blocked") or "")[:300],
        "matched": matched,
        "steps": int(out.get("steps") or 0),
    }


class LearningBenchmark:
    """Train on probe goals, then A/B-measure held-out goals with and without lessons."""

    def __init__(
        self,
        store: LearningStore,
        run_task: Runner,
        *,
        base_prompt: str,
        report_path: Path | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.store = store
        self.run_task = run_task
        self.base_prompt = base_prompt
        self.report_path = Path(report_path) if report_path else None
        self._clock = clock

    def lessons_block(self) -> str:
        return self.store.system_prompt_addition()

    def _run(self, task: BenchmarkTask, prompt: str) -> dict[str, Any]:
        """Run one task; retry once on a transport/model error (not on a policy block)."""
        out = self.run_task(task.as_dict(), prompt) or {}
        if str(out.get("status") or "") == "error":
            out = self.run_task(task.as_dict(), prompt) or {}
        return out

    def train(self, tasks: tuple[BenchmarkTask, ...] | list[BenchmarkTask] = DEFAULT_TRAINING_TASKS) -> dict[str, Any]:
        """Run probe goals with the base prompt; record real outcomes and consolidate."""
        rows: list[dict[str, Any]] = []
        for task in tasks:
            out = self._run(task, self.base_prompt)
            scored = score_outcome(task, out)
            passed = bool(scored["passed"])
            error = "" if passed else (scored["blocked"] or scored["status"] or "no status")
            self.store.record(
                {
                    "id": f"bench-{task.key}",
                    "origin": task.origin,
                    "title": task.goal[:200],
                    "status": "done" if passed else "failed",
                    "error": error[:500],
                    "summary": scored["text"][:300],
                }
            )
            rows.append(
                {
                    "key": task.key,
                    "origin": task.origin,
                    "passed": passed,
                    "status": scored["status"],
                    "blocked": scored["blocked"],
                }
            )
        lessons = self.store.consolidate()
        return {"tasks": rows, "lessons": lessons, "lesson_count": len(lessons)}

    def measure(
        self, tasks: tuple[BenchmarkTask, ...] | list[BenchmarkTask] = DEFAULT_HELDOUT_TASKS
    ) -> dict[str, Any]:
        """Run held-out goals under baseline (no lessons) and treatment (lessons appended)."""
        addition = self.lessons_block()
        treatment_prompt = f"{self.base_prompt}\n\n{addition}" if addition else self.base_prompt
        rows: list[dict[str, Any]] = []
        for task in tasks:
            base_out = self._run(task, self.base_prompt)
            treat_out = self._run(task, treatment_prompt)
            base_score = score_outcome(task, base_out)
            treat_score = score_outcome(task, treat_out)
            rows.append(
                {
                    "key": task.key,
                    "origin": task.origin,
                    "baseline": base_score,
                    "treatment": treat_score,
                    "improved": bool(treat_score["passed"] and not base_score["passed"]),
                    "regressed": bool(base_score["passed"] and not treat_score["passed"]),
                }
            )
        total = len(rows)
        base_passed = sum(1 for r in rows if r["baseline"]["passed"])
        treat_passed = sum(1 for r in rows if r["treatment"]["passed"])
        base_rate = base_passed / total if total else 0.0
        treat_rate = treat_passed / total if total else 0.0
        return {
            "total": total,
            "baseline_passed": base_passed,
            "treatment_passed": treat_passed,
            "baseline_rate": round(base_rate, 3),
            "treatment_rate": round(treat_rate, 3),
            "delta": round(treat_rate - base_rate, 3),
            "lessons_injected": bool(addition),
            "lesson_chars": len(addition),
            "rows": rows,
        }

    def run(
        self,
        training_tasks: tuple[BenchmarkTask, ...] | list[BenchmarkTask] = DEFAULT_TRAINING_TASKS,
        heldout_tasks: tuple[BenchmarkTask, ...] | list[BenchmarkTask] = DEFAULT_HELDOUT_TASKS,
    ) -> dict[str, Any]:
        trained = self.train(training_tasks)
        measured = self.measure(heldout_tasks)
        report = {
            "ts": int(self._clock()),
            "trained": trained["tasks"],
            "measurement": measured,
            "improved": bool(measured["delta"] > 0),
            "learned_origins": sorted(trained["lessons"].keys()),
        }
        if self.report_path is not None:
            self._append_report(report)
        return report

    def _append_report(self, report: dict[str, Any]) -> None:
        self.report_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(report, ensure_ascii=False)
        existing: list[str] = []
        if self.report_path.is_file():
            try:
                existing = self.report_path.read_text(encoding="utf-8").splitlines()
            except OSError:
                existing = []
        existing.append(line)
        tmp = self.report_path.with_name(f".{self.report_path.name}.{os.getpid()}.tmp")
        tmp.write_text("\n".join(existing[-200:]) + "\n", encoding="utf-8")
        os.replace(tmp, self.report_path)


def make_run_goal_runner(router, registry, policy, request_policy) -> Runner:
    """Build a Runner that executes benchmark goals through the real bounded tool loop."""
    from elora.loop import run_goal

    def _run(task: dict[str, Any], system_prompt: str) -> dict[str, Any]:
        return run_goal(
            goal=str(task["goal"]),
            router=router,
            registry=registry,
            policy=policy,
            request_policy=request_policy,
            enabled_groups=task.get("hands") or (),
            system_prompt=system_prompt,
            lane=str(task.get("lane") or "coding"),
        )

    return _run
