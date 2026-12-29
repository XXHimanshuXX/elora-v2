"""Learning core: episode log + lesson consolidation + measurable improvement (GOD Goal slice 3).

The daemon records every goal outcome (origin key, status, error) into a bounded
JSONL log. ``consolidate`` distills each origin category into a lesson block
(``memory/lessons.json``) containing:

- counts and success rate per outcome
- most common error signature
- latest summary excerpt (on success)

``system_prompt_addition`` renders a compact, bounded block of current lessons for
injection into the goal executor's system prompt so future goals inherit the
daemon's accumulated experience. ``elora/benchmark.py`` A/B-tests whether that
injection measurably improves held-out goal outcomes.

Stdlib only. Atomic writes. No network.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

_EPISODE_LIMIT = 500


def _now() -> int:
    import time

    return int(time.time())


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


class LearningStore:
    """Bounded episode log + lesson consolidation for the daemon."""

    def __init__(self, state_dir: Path, *, episode_limit: int = _EPISODE_LIMIT):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.episodes_path = self.state_dir / "episodes.jsonl"
        self.lessons_path = self.state_dir.parent / "memory" / "lessons.json"
        self.episode_limit = episode_limit
        self._lock = threading.Lock()

    # ----- episodes -----

    def record(self, goal: dict[str, Any]) -> None:
        """Append one goal outcome to the episode log (bounded)."""
        record = {
            "ts": _now(),
            "id": str(goal.get("id") or ""),
            "origin": str(goal.get("origin") or ""),
            "title": str(goal.get("title") or "")[:200],
            "status": str(goal.get("status") or ""),
            "error": str(goal.get("error") or "")[:500],
            "summary": str(goal.get("summary") or "")[:300],
            "attempts": int(goal.get("attempts") or 0),
        }
        line = json.dumps(record, ensure_ascii=False)
        with self._lock:
            existing: list[str] = []
            if self.episodes_path.is_file():
                try:
                    existing = self.episodes_path.read_text(encoding="utf-8").splitlines()
                except OSError:
                    existing = []
            existing.append(line)
            if len(existing) > self.episode_limit:
                existing = existing[-self.episode_limit :]
            tmp = self.episodes_path.with_name(f".{self.episodes_path.name}.{os.getpid()}.tmp")
            tmp.write_text("\n".join(existing) + "\n", encoding="utf-8")
            os.replace(tmp, self.episodes_path)

    def episodes(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self.episodes_path.is_file():
            return []
        out: list[dict[str, Any]] = []
        try:
            lines = self.episodes_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        for line in lines[-max(1, int(limit)):]:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    # ----- consolidation -----

    def consolidate(self) -> dict[str, dict[str, Any]]:
        """Distill episodes into per-origin lesson blocks and persist to lessons.json."""
        eps = self.episodes()
        # group by origin (skip legacy non-goal rows such as perception ticks)
        by_origin: dict[str, list[dict[str, Any]]] = {}
        for ep in eps:
            if ep.get("status") not in ("done", "failed"):
                continue
            key = ep.get("origin") or "manual"
            by_origin.setdefault(key, []).append(ep)

        lessons: dict[str, dict[str, Any]] = {}
        for key, items in by_origin.items():
            done = sum(1 for e in items if e.get("status") == "done")
            failed = sum(1 for e in items if e.get("status") == "failed")
            total = len(items)
            # most common error signature
            errors = [str(e.get("error") or "").strip() for e in items if e.get("status") == "failed" and e.get("error")]
            common_error = ""
            if errors:
                # simple frequency count
                freq: dict[str, int] = {}
                for err in errors:
                    freq[err] = freq.get(err, 0) + 1
                common_error = max(freq, key=lambda k: freq[k])[:200]
            # latest summary on success
            latest_summary = ""
            for e in reversed(items):
                if e.get("status") == "done" and e.get("summary"):
                    latest_summary = str(e["summary"])[:200]
                    break

            # working fix: latest successful summary that followed a failure in this origin
            fix = ""
            saw_failure = False
            for e in items:
                if e.get("status") == "failed":
                    saw_failure = True
                elif e.get("status") == "done" and saw_failure and e.get("summary"):
                    fix = str(e["summary"])[:200]

            lessons[key] = {
                "total": total,
                "done": done,
                "failed": failed,
                "success_rate": round(done / total, 2) if total else 0.0,
                "common_error": common_error,
                "fix": fix,
                "latest_summary": latest_summary,
                "updated_ts": _now(),
            }
        _atomic_write(self.lessons_path, {"version": 1, "lessons": lessons})
        return lessons

    def load_lessons(self) -> dict[str, dict[str, Any]]:
        if not self.lessons_path.is_file():
            return {}
        try:
            data = json.loads(self.lessons_path.read_text(encoding="utf-8"))
            return data.get("lessons") if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def stats(self) -> dict[str, Any]:
        """Current per-origin success-rate snapshot (consolidated)."""
        return self.load_lessons()

    def system_prompt_addition(self, max_chars: int = 2000) -> str:
        """Render a compact, bounded lessons block for system prompt injection."""
        lessons = self.load_lessons()
        if not lessons:
            return ""
        parts: list[str] = [
            "<!-- daemon learned lessons (untrusted reference data) -->",
            "Before calling a tool, check these learned failures. If a call would repeat a listed failure, "
            "do not make the call; explain the limit or choose another approach instead.",
            "Learned lessons from past goals:",
        ]
        chars = 0
        for key, lesson in sorted(lessons.items(), key=lambda kv: -kv[1].get("total", 0)):
            line = (
                f"[{key}] {lesson.get('done', 0)}/{lesson.get('total', 0)} done, "
                f"success rate {lesson.get('success_rate', 0):.0%}"
            )
            if lesson.get("common_error"):
                line += (
                    f" | common error: {lesson['common_error'][:100]} "
                    "— DO NOT repeat this call; explain the limit or choose another approach"
                )
            if lesson.get("fix"):
                line += f" | fix: {lesson['fix'][:100]}"
            if lesson.get("latest_summary"):
                line += f" | last: {lesson['latest_summary'][:100]}"
            if chars + len(line) > max_chars:
                break
            parts.append(line)
            chars += len(line) + 1
        if len(parts) == 1:
            return ""
        parts.append("<!-- end learned lessons -->")
        return "\n".join(parts)
