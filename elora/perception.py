"""Continuous perception for the ELORA daemon (GOD Goal slice 2).

Turns the daemon from "queue drainer" into a loop that observes its own
condition on a cadence, notices changes (new failures, pressure on RAM/disk,
degraded router) and *writes its own next goals* when it finds a concrete
problem. Observations are appended to a bounded episodic log and reflections to
a scratchpad memory file, so experience survives restarts.

Design constraints (kept deliberately narrow):
- Observations and pertidy checks are deterministic; no network calls here.
- Goal generation is bounded (max 1 per observation cycle, cooldown, dedupe) so
  the daemon cannot spiral or flood its own queue.
- The reflector can be a lightweight model call via ``reflex_fn``; if it fails
  or returns nothing, deterministic rules still work.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from elora.daemon import GoalQueue, _atomic_write, _now

_EPISODE_LIMIT = 200

Observation = dict[str, Any]
Reflex = Callable[[Observation], dict[str, Any]]


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


class Perception:
    """Observes daemon/queue state; derives bounded, deduped self-generated goals."""

    def __init__(
        self,
        queue: GoalQueue,
        *,
        state_dir: Path,
        checklist: Callable[[], Observation] | None = None,
        reflex_fn: Reflex | None = None,
        ram_free_floor_mb: float = 400.0,
        c_free_floor_gb: float = 2.0,
        failure_streak_threshold: int = 2,
        goal_cooldown_s: int = 900,
        max_goals_per_cycle: int = 1,
    ):
        self.queue = queue
        self.state_dir = Path(state_dir)
        self.checklist = checklist or (lambda: {})
        self.reflex_fn = reflex_fn
        self.ram_free_floor_mb = ram_free_floor_mb
        self.c_free_floor_gb = c_free_floor_gb
        self.failure_streak_threshold = failure_streak_threshold
        self.goal_cooldown_s = goal_cooldown_s
        self.max_goals_per_cycle = max_goals_per_cycle
        self.episodes_path = self.state_dir / "perception.jsonl"
        self.reflections_path = self.state_dir / "reflections.md"
        self._lock = threading.Lock()
        self._last_generated: dict[str, int] = {}
        self._load_generated()

    # ----- persistence helpers -----

    def _load_generated(self) -> None:
        if not self.episodes_path.is_file():
            return
        try:
            lines = self.episodes_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        for line in lines:
            try:
                ep = json.loads(line)
            except json.JSONDecodeError:
                continue
            for key, ts in (ep.get("generated_keys") or {}).items():
                self._last_generated[key] = int(ts)

    def _append_episode(self, episode: Observation) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        line = json.dumps(episode, ensure_ascii=False)
        with self._lock:
            existing: list[str] = []
            if self.episodes_path.is_file():
                try:
                    existing = self.episodes_path.read_text(encoding="utf-8").splitlines()
                except OSError:
                    existing = []
            existing.append(line)
            if len(existing) > _EPISODE_LIMIT:
                existing = existing[-_EPISODE_LIMIT:]
            tmp = self.episodes_path.with_name(f".{self.episodes_path.name}.{os.getpid()}.tmp")
            tmp.write_text("\n".join(existing) + "\n", encoding="utf-8")
            os.replace(tmp, self.episodes_path)
        # scratchpad reflection (bounded; only record cycles with findings or decisions)
        findings = episode.get("findings") or []
        gen_keys = episode.get("generated_keys") or {}
        if findings or gen_keys:
            try:
                self.state_dir.mkdir(parents=True, exist_ok=True)
                block = [f"\n## {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(episode['ts']))}"]
                block.append(f"- queue: {episode.get('queue')}")
                for f in findings:
                    block.append(f"- noticed: {f.get('message')}")
                for key in gen_keys:
                    block.append(f"- decided: queued goal for {key}")
                existing_md = ""
                if self.reflections_path.is_file():
                    existing_md = self.reflections_path.read_text(encoding="utf-8", errors="replace")
                combined = (existing_md + "\n".join(block) + "\n").splitlines()
                if len(combined) > 200:
                    combined = combined[-200:]
                tmp_md = self.reflections_path.with_name(f".{self.reflections_path.name}.{os.getpid()}.tmp")
                tmp_md.write_text("\n".join(combined) + "\n", encoding="utf-8")
                os.replace(tmp_md, self.reflections_path)
            except OSError:
                pass

    # ----- observation -----

    def observe(self, *, reflex_fn: Reflex | None = None) -> Observation:
        """Collect a snapshot of daemon/queue/internal state. Never raises."""
        stats = self.queue.stats()
        snapshot: Observation = {
            "ts": _now(),
            "queue": stats,
            "last_outcome": "",
            "consecutive_failures": 0,
            "failed_goals": [],
            "status_age_s": None,
        }
        try:
            status = _read_json(self.state_dir / "status.json")
            if isinstance(status, dict):
                snapshot["last_outcome"] = str(status.get("last_outcome") or "")
                ts = status.get("updated_ts")
                if isinstance(ts, (int, float)):
                    snapshot["status_age_s"] = int(max(0, time.time() - ts))
        except Exception:  # noqa: BLE001
            pass
        failed = [g for g in self.queue.list() if g.get("status") == "failed"]
        snapshot["failed_goals"] = [{"id": g["id"], "title": g["title"], "error": g.get("error", "")} for g in failed[:5]]
        snapshot["consecutive_failures"] = 0
        try:
            if isinstance(status, dict):
                snapshot["consecutive_failures"] = int(status.get("consecutive_failures") or 0)
        except Exception:  # noqa: BLE001
            pass
        try:
            extra = self.checklist() or {}
            if isinstance(extra, dict):
                snapshot["env"] = extra
        except Exception as exc:  # noqa: BLE001
            snapshot["env_error"] = f"{type(exc).__name__}: {exc}"
        if reflex_fn is not None:
            try:
                reflected = reflex_fn(snapshot) or {}
                snapshot["reflex"] = reflected if isinstance(reflected, dict) else {}
            except Exception as exc:  # noqa: BLE001
                snapshot["reflex_error"] = f"{type(exc).__name__}: {exc}"
        return snapshot

    def findings(self, observation: Observation) -> list[dict[str, Any]]:
        """Deterministic rules: turn observations into concrete, actionable problems."""
        out: list[dict[str, Any]] = []
        env = observation.get("env") or {}
        ram_free = env.get("ram_free_mb")
        if isinstance(ram_free, (int, float)) and ram_free < self.ram_free_floor_mb:
            out.append({
                "key": "low-ram",
                "message": f"Free RAM is down to {ram_free:.0f} MB (floor {self.ram_free_floor_mb:.0f} MB).",
                "goal": (
                    "Call system.observe(name='ram') to confirm the current free and total RAM, "
                    "then report a one-paragraph diagnosis: is free memory critically low, and what "
                    "kind of background processes typically consume it on Windows? Do not invent tool "
                    "results. If you cannot observe something, say so plainly."
                ),
            })
        c_free = env.get("c_free_gb")
        if isinstance(c_free, (int, float)) and c_free < self.c_free_floor_gb:
            out.append({
                "key": "low-disk",
                "message": f"Drive C: has only {c_free:.1f} GB free (floor {self.c_free_floor_gb:.1f} GB).",
                "goal": (
                    "Call system.observe(name='disks') to confirm free space on C: and D:, then "
                    "report a short diagnosis of the risk and the safe, reversible cleanup steps a "
                    "human should take. Do not delete anything; do not invent tool results."
                ),
            })
        if str(observation.get("last_outcome") or "") == "failed":
            streak = int(observation.get("consecutive_failures") or 0)
            if streak >= self.failure_streak_threshold:
                out.append({
                    "key": "repeated-failures",
                    "message": f"{streak} consecutive goal failures — the executor or providers may be degraded.",
                    "goal": (
                        "The daemon has had repeated failed goals. List the failed goals and their "
                        "error strings from this context, identify the most likely shared cause, and "
                        "state the one concrete repair step. Do not claim to have run commands you did not run."
                    ),
                })
        for fg in observation.get("failed_goals") or []:
            err = str(fg.get("error") or "")
            if "deny" in err.lower():
                out.append({
                    "key": f"policy-deny:{fg['id']}",
                    "message": f"Goal {fg['id']} was blocked by policy: {err}",
                    "goal": (
                        f"Goal {fg['id']} was blocked by policy with error: {err}. Explain in plain "
                        "language what permission was missing and how the goal could be rewritten to "
                        "stay within policy. Do not attempt the blocked action."
                    ),
                })
        reflex = observation.get("reflex") or {}
        if isinstance(reflex, dict) and reflex.get("goal") and reflex.get("message"):
            out.append({
                "key": str(reflex.get("key") or "reflex"),
                "message": str(reflex["message"]),
                "goal": str(reflex["goal"]),
            })
        return out

    # ----- self-generation -----

    def perceive(self, *, reflex_fn: Reflex | None = None, executor: Callable[[dict], Any] | None = None) -> Observation:
        """One full cycle: observe -> notice -> (optionally) enqueue own goals -> persist."""
        observation = self.observe(reflex_fn=reflex_fn or self.reflex_fn)
        now = _now()
        noticed = self.findings(observation)
        generated: dict[str, int] = {}
        try:
            for f in noticed[: self.max_goals_per_cycle]:
                key = str(f["key"])
                last = self._last_generated.get(key, 0)
                if now - last < self.goal_cooldown_s:
                    continue
                # dedupe against any still-active goal carrying the same origin key
                if any(g.get("origin") == key and g.get("status") in ("queued", "running") for g in self.queue.list()):
                    continue
                goal = self.queue.enqueue(
                    str(f["goal"]),
                    lane="reasoning",
                    hands=("system",),
                    origin=key,
                    origin_message=str(f["message"]),
                )
                self._last_generated[key] = now
                generated[key] = now
                if executor is not None:
                    try:
                        executor(goal)
                    except Exception:  # noqa: BLE001
                        pass
        except Exception as exc:  # noqa: BLE001
            observation["generation_error"] = f"{type(exc).__name__}: {exc}"
        observation["findings"] = noticed
        observation["generated_keys"] = generated
        try:
            self._append_episode(observation)
        except Exception:  # noqa: BLE001
            pass
        return observation

    def recent_episodes(self, limit: int = 20) -> list[Observation]:
        out: list[Observation] = []
        if not self.episodes_path.is_file():
            return out
        try:
            for line in self.episodes_path.read_text(encoding="utf-8").splitlines()[-max(1, int(limit)):]:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        except OSError:
            pass
        return out


_REFLEX_PROMPT = (
    "You are ELORA's perception reflex. Given this JSON snapshot of your own daemon, "
    "decide if there is one concrete problem worth acting on now. Reply with STRICT JSON: "
    '{"key": "short-slug", "message": "what you noticed", "goal": "one concrete action"} '
    "or {} if nothing is wrong. Do not invent problems that are not in the data. "
    "Never propose offensive, destructive/an irreversible action, or anything outside fixing "
    "the observed condition."
)


def _strip_code_fence(text: str) -> str:
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
    return t.strip()


def make_model_reflex(router, request_policy, *, lane: str = "fast") -> Reflex:
    """Build a bounded LLM reflector over a compact observation summary.

    Only the compact snapshot is sent (no queue titles, no file contents), and
    any parse/transport failure returns {} so perception stays robust offline.
    """

    def _reflex(observation: Observation) -> dict[str, Any]:
        env = observation.get("env") or {}
        compact = {
            "queue": observation.get("queue"),
            "last_outcome": observation.get("last_outcome"),
            "consecutive_failures": observation.get("consecutive_failures"),
            "failed_goals": [
                {"id": f.get("id"), "error": str(f.get("error") or "")[:120]}
                for f in (observation.get("failed_goals") or [])
            ][:3],
            "env": env,
        }
        res = router.ask(
            [
                {"role": "system", "content": _REFLEX_PROMPT},
                {"role": "user", "content": json.dumps(compact, ensure_ascii=True)},
            ],
            lane=lane,
            request_policy=request_policy,
        )
        if not getattr(res, "ok", False):
            return {}
        data = json.loads(_strip_code_fence(getattr(res, "text", "")) or "{}")
        if not isinstance(data, dict):
            return {}
        out: dict[str, Any] = {}
        if str(data.get("key") or "").strip() and str(data.get("goal") or "").strip():
            out["key"] = str(data["key"]).strip()[:80]
            out["message"] = str(data.get("message") or "").strip()[:300]
            out["goal"] = str(data["goal"]).strip()[:500]
        return out

    return _reflex


def make_system_checklist() -> Callable[[], dict[str, Any]]:
    """Lightweight, non-blocking environment snapshot for perception.

    Uses only cheap OS calls (no PowerShell probe) so a perception cycle never
    stalls the loop for seconds.
    """
    from elora.observatory import _disk_info_gb, _memory_info_mb

    def _check() -> dict[str, Any]:
        free_mb, total_mb = _memory_info_mb()
        c = _disk_info_gb("C:\\")
        return {
            "ram_free_mb": round(free_mb, 1) if free_mb is not None else None,
            "ram_total_mb": round(total_mb, 1) if total_mb is not None else None,
            "c_free_gb": c.get("free_gb"),
            "c_total_gb": c.get("total_gb"),
        }

    return _check
