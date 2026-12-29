"""Self-healing: detect broken daemon state and repair it (GOD Goal slice 8 / HEAL).

The healer inspects the daemon's durable state (heartbeat, goal queue, learning
episodes) and reports concrete problems. It never kills processes and never
mutates user files: repairs are (a) recommending/triggering a daemon restart via
an injected launcher, and (b) quarantining a corrupt state file by moving it
aside so a fresh one can be written.

Stdlib only. No network.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Callable

from elora.daemon import _now

STALE_HEARTBEAT_S = 120
QUARANTINE_SUFFIX = ".corrupt"


class Healer:
    """Inspect daemon state; produce a diagnosis and safe repairs."""

    def __init__(
        self,
        state_dir: Path,
        *,
        stale_heartbeat_s: int = STALE_HEARTBEAT_S,
        failure_threshold: int = 3,
    ):
        self.state_dir = Path(state_dir)
        self.stale_heartbeat_s = stale_heartbeat_s
        self.failure_threshold = failure_threshold

    # ----- diagnosis -----

    def _read(self, name: str) -> tuple[dict[str, Any] | None, str]:
        path = self.state_dir / name
        if not path.is_file():
            return None, "missing"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return None, f"corrupt: {exc}"
        if not isinstance(data, dict):
            return None, "corrupt: not a JSON object"
        return data, "ok"

    def diagnose(self) -> list[dict[str, Any]]:
        """Return a list of concrete problems; empty list means healthy."""
        problems: list[dict[str, Any]] = []

        status, status_state = self._read("status.json")
        if status_state.startswith("corrupt"):
            problems.append({
                "key": "corrupt_status",
                "message": f"state/status.json is corrupt ({status_state}); a fresh heartbeat will be written on restart.",
                "severity": "high",
            })
        elif status_state == "missing":
            problems.append({
                "key": "no_heartbeat",
                "message": "No daemon heartbeat found — the daemon has never run or its state was wiped.",
                "severity": "medium",
            })
        elif status is not None:
            age = int(_now()) - int(status.get("updated_ts") or 0)
            if age > self.stale_heartbeat_s:
                problems.append({
                    "key": "stale_heartbeat",
                    "message": f"Daemon heartbeat is {age}s old (limit {self.stale_heartbeat_s}s) — the daemon may have died or stalled.",
                    "severity": "high",
                    "age_s": age,
                    "pid": status.get("pid"),
                })
            streak = int(status.get("consecutive_failures") or 0)
            if streak >= self.failure_threshold:
                problems.append({
                    "key": "failure_streak",
                    "message": f"{streak} consecutive goal failures — the executor or providers are degraded.",
                    "severity": "high",
                    "streak": streak,
                })

        goals, goals_state = self._read("goals.json")
        if goals_state.startswith("corrupt"):
            problems.append({
                "key": "corrupt_goals",
                "message": "state/goals.json is corrupt (unparseable JSON) — queued goals are at risk.",
                "severity": "high",
            })
        elif goals is not None:
            items = goals.get("goals") or []
            running = [g for g in items if g.get("status") == "running"]
            if running:
                problems.append({
                    "key": "orphaned_running",
                    "message": f"{len(running)} goal(s) left in 'running' state — a crash may have interrupted them.",
                    "severity": "medium",
                })

        return problems

    # ----- repairs -----

    def quarantine(self, name: str) -> str | None:
        """Move a corrupt state file aside (never deletes). Returns the backup path."""
        path = self.state_dir / name
        if not path.is_file():
            return None
        stem, _, ext = name.rpartition(".")
        if ext:
            backup = self.state_dir / f"{stem}.{_now()}{QUARANTINE_SUFFIX}.{ext}"
        else:
            backup = self.state_dir / f"{name}.{_now()}{QUARANTINE_SUFFIX}"
        shutil.move(str(path), str(backup))
        self._audit("quarantine", name, str(backup))
        return str(backup)

    def repair(
        self,
        *,
        restart_fn: Callable[[], Any] | None = None,
    ) -> dict[str, Any]:
        """Diagnose, then apply safe repairs. Returns a structured report."""
        problems = self.diagnose()
        keys = {p["key"] for p in problems}
        actions: list[str] = []

        corrupt = {"corrupt_status": "status.json", "corrupt_goals": "goals.json"}
        for key, filename in corrupt.items():
            if key in keys:
                backup = self.quarantine(filename)
                if backup:
                    actions.append(f"quarantined {filename} -> {Path(backup).name}")

        needs_restart = bool(keys & {"stale_heartbeat", "no_heartbeat", "orphaned_running", "failure_streak"})
        restarted = False
        if needs_restart and restart_fn is not None:
            try:
                restart_fn()
                restarted = True
                actions.append("invoked daemon restart")
            except Exception as exc:  # noqa: BLE001
                actions.append(f"restart failed: {type(exc).__name__}: {exc}")

        self._audit("repair", ",".join(sorted(keys)) or "healthy", "; ".join(actions)[:800])
        return {
            "ts": _now(),
            "problems": problems,
            "actions": actions,
            "restarted": restarted,
            "healthy": not problems,
        }

    def _audit(self, action: str, detail: str, extra: str = "") -> None:
        record = {"ts": _now(), "action": action, "detail": detail[:300], "extra": extra[:500]}
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            with (self.state_dir / "heal.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass
