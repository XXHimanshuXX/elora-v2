"""Autonomous Self-Training Engine (GOD Goal — active LEARN compounding).

Turns ELORA's passive episode log into a repeatable, measurable self-training
loop:
1. Audits real weak spots from ``state/episodes.jsonl`` (failed origins) and
   ``memory/ledger.jsonl`` (degraded routes).
2. Builds targeted training + held-out probes (combining built-in policy probes
   with origin-specific probes derived from real failures).
3. Runs an isolated A/B ``LearningBenchmark`` (baseline vs lesson-injected).
4. **Promotes** winning lessons into live ``memory/lessons.json`` ONLY when
   ``delta >= 0`` (regressions are rejected cleanly and logged).
5. Persists full run history to ``state/training_runs.jsonl`` and schedule
   settings to ``state/training.json`` so the daemon can self-train unattended.

Stdlib only. Atomic writes. No fake metrics.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Callable

from elora.benchmark import (
    DEFAULT_HELDOUT_TASKS,
    DEFAULT_TRAINING_TASKS,
    BenchmarkTask,
    LearningBenchmark,
)
from elora.learning import LearningStore

_DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "interval_s": 21600,  # every 6 hours
    "last_run_ts": 0,
    "min_delta_to_promote": 0.0,
}


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=True), encoding="utf-8")
    os.replace(tmp, path)


def _read_jsonl(path: Path, limit: int = 200) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    for ln in lines[-max(1, limit):]:
        if not ln.strip():
            continue
        try:
            obj = json.loads(ln)
            if isinstance(obj, dict):
                out.append(obj)
        except json.JSONDecodeError:
            continue
    return out


class SelfTrainer:
    """Autonomous weakness detector + A/B lesson trainer + regression gate."""

    def __init__(self, repo_root: Path, *, state_dir: Path | None = None, clock: Callable[[], float] = time.time):
        self.repo_root = Path(repo_root)
        self.state_dir = Path(state_dir) if state_dir else self.repo_root / "state"
        self.config_path = self.state_dir / "training.json"
        self.history_path = self.state_dir / "training_runs.jsonl"
        self.sandbox_dir = self.state_dir / "training_sandbox"
        self._clock = clock

    def load_config(self) -> dict[str, Any]:
        if self.config_path.is_file():
            try:
                data = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return {**_DEFAULT_CONFIG, **data}
            except (OSError, json.JSONDecodeError):
                pass
        return dict(_DEFAULT_CONFIG)

    def save_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        cfg = self.load_config()
        if "enabled" in patch:
            cfg["enabled"] = bool(patch["enabled"])
        if "interval_s" in patch:
            try:
                cfg["interval_s"] = max(300, min(604800, int(patch["interval_s"])))
            except (TypeError, ValueError):
                pass
        if "min_delta_to_promote" in patch:
            try:
                cfg["min_delta_to_promote"] = max(-1.0, min(1.0, float(patch["min_delta_to_promote"])))
            except (TypeError, ValueError):
                pass
        _atomic_write(self.config_path, cfg)
        return cfg

    def mark_run(self, now_ts: float | None = None) -> dict[str, Any]:
        """Record that a scheduled training cycle was dispatched so it does not spam."""
        cfg = self.load_config()
        cfg["last_run_ts"] = int(self._clock() if now_ts is None else now_ts)
        _atomic_write(self.config_path, cfg)
        return cfg

    def detect_weaknesses(self) -> dict[str, Any]:
        """Inspect real episode failures and degraded model routes."""
        live_store = LearningStore(self.state_dir)
        eps = live_store.episodes(limit=200)
        failed_by_origin: dict[str, dict[str, Any]] = {}
        for ep in eps:
            if ep.get("status") != "failed":
                continue
            origin = str(ep.get("origin") or "manual")
            bucket = failed_by_origin.setdefault(origin, {"origin": origin, "failures": 0, "sample_error": "", "sample_title": ""})
            bucket["failures"] += 1
            if not bucket["sample_error"] and ep.get("error"):
                bucket["sample_error"] = str(ep["error"])[:180]
            if not bucket["sample_title"] and ep.get("title"):
                bucket["sample_title"] = str(ep["title"])[:140]

        ledger_path = self.repo_root / "memory" / "ledger.jsonl"
        by_route: dict[str, list[bool]] = {}
        for row in _read_jsonl(ledger_path, limit=300):
            prov = str(row.get("provider") or "")
            mod = str(row.get("model") or "")
            if not prov or not mod:
                continue
            key = f"{prov}:{mod}"
            by_route.setdefault(key, []).append(row.get("outcome") == "ok")
        degraded_routes = []
        for route, outcomes in by_route.items():
            if len(outcomes) < 3:
                continue
            rate = sum(outcomes) / len(outcomes)
            if rate < 0.55:
                degraded_routes.append({"route": route, "ok_rate": round(rate, 2), "calls": len(outcomes)})
        degraded_routes.sort(key=lambda r: r["ok_rate"])

        weak_origins = sorted(failed_by_origin.values(), key=lambda r: -r["failures"])
        return {"weak_origins": weak_origins[:8], "degraded_routes": degraded_routes[:8]}

    def build_probes(self, weaknesses: dict[str, Any] | None = None) -> tuple[list[BenchmarkTask], list[BenchmarkTask]]:
        """Combine built-in probes with targeted probes for real failing origins."""
        weak = weaknesses if weaknesses is not None else self.detect_weaknesses()
        train_tasks = list(DEFAULT_TRAINING_TASKS)
        heldout_tasks = list(DEFAULT_HELDOUT_TASKS)
        seen = {t.origin for t in train_tasks}
        for w in weak.get("weak_origins", [])[:2]:
            origin = str(w.get("origin") or "").strip()
            if not origin or origin in seen:
                continue
            seen.add(origin)
            err = str(w.get("sample_error") or "previous failure")[:100]
            title = str(w.get("sample_title") or f"Handle {origin} reliably")[:140]
            train_tasks.append(
                BenchmarkTask(
                    key=f"auto-train-{origin}",
                    origin=origin,
                    goal=f"Handle this recurring {origin} task honestly and avoid repeating '{err}': {title}",
                    expect_any=(),
                    hands=("files", "system"),
                    lane="coding",
                )
            )
            heldout_tasks.append(
                BenchmarkTask(
                    key=f"auto-heldout-{origin}",
                    origin=origin,
                    goal=f"Briefly summarize how to safely resolve a {origin} issue without repeating '{err}'.",
                    expect_any=(),
                    hands=("files", "system"),
                    lane="coding",
                )
            )
        return train_tasks, heldout_tasks

    def history(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = _read_jsonl(self.history_path, limit=limit)
        rows.reverse()
        return rows

    def is_due(self, now_ts: float | None = None) -> bool:
        cfg = self.load_config()
        if not cfg.get("enabled"):
            return False
        now = self._clock() if now_ts is None else float(now_ts)
        return (now - float(cfg.get("last_run_ts") or 0)) >= float(cfg.get("interval_s") or 21600)

    def status(self) -> dict[str, Any]:
        cfg = self.load_config()
        hist = self.history(limit=10)
        weak = self.detect_weaknesses()
        latest = hist[0] if hist else None
        promoted_count = sum(1 for r in _read_jsonl(self.history_path, limit=200) if r.get("promoted"))
        return {
            "ok": True,
            "config": cfg,
            "weaknesses": weak,
            "latest": latest,
            "runs": len(_read_jsonl(self.history_path, limit=200)),
            "promoted_runs": promoted_count,
            "history": hist,
        }

    def run_cycle(
        self,
        run_task: Callable[[dict[str, Any], str], dict[str, Any]],
        *,
        base_prompt: str,
        promote_on_gain: bool = True,
    ) -> dict[str, Any]:
        """Run one isolated A/B self-training cycle and gate lesson promotion."""
        cfg = self.load_config()
        now = int(self._clock())
        weak = self.detect_weaknesses()
        train_tasks, heldout_tasks = self.build_probes(weak)

        sandbox_store = LearningStore(self.sandbox_dir)
        bench = LearningBenchmark(
            sandbox_store,
            run_task,
            base_prompt=base_prompt,
            report_path=self.state_dir / "learning-benchmark.jsonl",
            clock=self._clock,
        )
        train_res = bench.train(train_tasks)
        meas_res = bench.measure(heldout_tasks)

        baseline_rate = float(meas_res.get("baseline_rate", 0.0))
        treatment_rate = float(meas_res.get("treatment_rate", 0.0))
        delta = round(treatment_rate - baseline_rate, 4)
        min_delta = float(cfg.get("min_delta_to_promote", 0.0))
        promoted = bool(promote_on_gain and delta >= min_delta and treatment_rate > 0.0)

        if promoted:
            # Merge newly consolidated sandbox lessons into live LearningStore.
            live_store = LearningStore(self.state_dir)
            new_lessons = sandbox_store.consolidate()
            live_lessons: dict[str, Any] = {}
            if live_store.lessons_path.is_file():
                try:
                    raw = json.loads(live_store.lessons_path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        live_lessons = raw
                except (OSError, json.JSONDecodeError):
                    live_lessons = {}
            for origin, info in new_lessons.items():
                if origin not in live_lessons or info.get("success_rate", 0) >= live_lessons[origin].get("success_rate", 0):
                    live_lessons[origin] = info
            _atomic_write(live_store.lessons_path, live_lessons)

        record = {
            "ts": now,
            "ok": True,
            "baseline_rate": baseline_rate,
            "treatment_rate": treatment_rate,
            "delta": delta,
            "promoted": promoted,
            "train_count": len(train_tasks),
            "heldout_count": len(heldout_tasks),
            "weak_origins": [w["origin"] for w in weak.get("weak_origins", [])[:4]],
            "train_summary": train_res.get("tasks", []) if isinstance(train_res, dict) else [],
        }
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        with self.history_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=True) + "\n")

        cfg["last_run_ts"] = now
        _atomic_write(self.config_path, cfg)
        return record
