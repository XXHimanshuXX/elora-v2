"""Persistent autonomous daemon: a durable goal queue + run loop.

Slice 1 of the GOD Goal (docs/ELORA-GOD-GOAL.md). The daemon is the spine:
goals survive restarts, interrupted work is recovered, and every cycle leaves
a heartbeat on disk. Execution itself is injected as a callable so the loop is
testable offline; the real executor routes each goal through ``run_goal`` with
the goal's own lane and typed hand groups.

Stdlib only. Atomic writes (temp file + os.replace). No network code here.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

GOAL_STATES = ("queued", "running", "done", "failed")
DEFAULT_MAX_ATTEMPTS = 3
_ID_ALPHABET = "0123456789abcdef"


def _now() -> int:
    return int(time.time())


def _new_id() -> str:
    return "g-" + uuid.uuid4().hex[:8]


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


class GoalQueue:
    """Durable FIFO queue of goals stored as one atomically-replaced JSON file.

    Crash recovery: any goal found in ``running`` state on load was interrupted
    mid-execution, so it is returned to ``queued`` (attempts are preserved, so a
    goal that keeps crashing still exhausts ``max_attempts``).
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._goals: list[dict[str, Any]] = []
        self._load()

    # ----- persistence -----

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        goals = raw.get("goals") if isinstance(raw, dict) else None
        if not isinstance(goals, list):
            return
        recovered = False
        for g in goals:
            if not isinstance(g, dict):
                continue
            if g.get("status") == "running":
                g["status"] = "queued"
                g["updated_ts"] = _now()
                recovered = True
            if g.get("status") in GOAL_STATES:
                self._goals.append(g)
        if recovered:
            self._save()

    def _save(self) -> None:
        _atomic_write(self.path, {"version": 1, "goals": self._goals})

    # ----- operations -----

    def enqueue(
        self,
        title: str,
        *,
        lane: str = "coding",
        hands: list[str] | tuple[str, ...] = (),
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        origin: str = "",
        origin_message: str = "",
    ) -> dict[str, Any]:
        clean = " ".join(str(title or "").split())
        if not clean:
            raise ValueError("Goal title must not be empty")
        if max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        now = _now()
        goal = {
            "id": _new_id(),
            "title": clean[:500],
            "lane": lane,
            "hands": [str(h).strip() for h in hands if str(h).strip()],
            "origin": str(origin or ""),
            "origin_message": str(origin_message or "")[:500],
            "status": "queued",
            "attempts": 0,
            "max_attempts": int(max_attempts),
            "created_ts": now,
            "updated_ts": now,
            "started_ts": None,
            "finished_ts": None,
            "summary": "",
            "error": "",
        }
        with self._lock:
            self._goals.append(goal)
            self._save()
        return dict(goal)

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(g) for g in self._goals]

    def get(self, goal_id: str) -> dict[str, Any] | None:
        with self._lock:
            for g in self._goals:
                if g["id"] == goal_id:
                    return dict(g)
        return None

    def refresh(self) -> int:
        """Merge goals added by other processes (e.g. ``elora.py daemon add``).

        Only IDs not already known are merged, so in-process state updates are
        never overwritten. Returns the number of goals added.
        """
        with self._lock:
            if not self.path.is_file():
                return 0
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return 0
            goals = raw.get("goals") if isinstance(raw, dict) else None
            if not isinstance(goals, list):
                return 0
            known = {g.get("id") for g in self._goals}
            added = 0
            for g in goals:
                if not isinstance(g, dict) or g.get("id") in known:
                    continue
                if g.get("status") not in GOAL_STATES:
                    continue
                self._goals.append(g)
                added += 1
            return added

    def next_queued(self) -> dict[str, Any] | None:
        with self._lock:
            for g in self._goals:
                if g["status"] == "queued":
                    return dict(g)
        return None

    def claim(self, goal_id: str) -> dict[str, Any] | None:
        """Move a queued goal to running and increment its attempt counter."""
        with self._lock:
            for g in self._goals:
                if g["id"] == goal_id and g["status"] == "queued":
                    g["status"] = "running"
                    g["attempts"] = int(g.get("attempts", 0)) + 1
                    g["started_ts"] = _now()
                    g["updated_ts"] = g["started_ts"]
                    self._save()
                    return dict(g)
        return None

    def complete(self, goal_id: str, summary: str = "", *, judge: dict[str, Any] | None = None, plan: list[str] | None = None) -> None:
        with self._lock:
            for g in self._goals:
                if g["id"] == goal_id and g["status"] == "running":
                    g["status"] = "done"
                    g["summary"] = str(summary)[:4000]
                    g["error"] = ""
                    if judge is not None:
                        g["score"] = judge.get("score")
                        g["judge"] = judge
                    if plan is not None:
                        g["plan"] = plan
                    g["finished_ts"] = _now()
                    g["updated_ts"] = g["finished_ts"]
                    self._save()
                    return

    def fail(self, goal_id: str, error: str, *, permanent: bool = False) -> None:
        """Record a failed attempt; requeue while attempts remain, else give up.

        ``permanent=True`` retires the goal immediately: for errors retrying
        cannot fix (policy denial, misconfiguration) a retry only burns budget.
        """
        with self._lock:
            for g in self._goals:
                if g["id"] == goal_id and g["status"] == "running":
                    g["error"] = str(error)[:2000]
                    g["updated_ts"] = _now()
                    if not permanent and int(g.get("attempts", 0)) < int(g.get("max_attempts", DEFAULT_MAX_ATTEMPTS)):
                        g["status"] = "queued"
                    else:
                        g["status"] = "failed"
                        g["finished_ts"] = g["updated_ts"]
                    self._save()
                    return

    def retry(self, goal_id: str) -> dict[str, Any] | None:
        """Give a failed goal a fresh attempt budget and put it back in the queue."""
        with self._lock:
            for g in self._goals:
                if g["id"] == goal_id and g["status"] == "failed":
                    g["status"] = "queued"
                    g["attempts"] = 0
                    g["error"] = ""
                    g["finished_ts"] = None
                    g["updated_ts"] = _now()
                    self._save()
                    return dict(g)
        return None

    def stats(self) -> dict[str, int]:
        with self._lock:
            out = {s: 0 for s in GOAL_STATES}
            for g in self._goals:
                out[g["status"]] = out.get(g["status"], 0) + 1
            out["total"] = len(self._goals)
            return out


Executor = Callable[[dict[str, Any]], dict[str, Any]]


_PERMANENT_FAILURE_HINTS = (":deny:", "not allowed", "outside allowed roots", "not configured", "missing api key")


def _is_permanent_failure(error: str) -> bool:
    """Errors retrying cannot fix: policy denials and misconfiguration retire the goal at once."""
    low = str(error or "").lower()
    return any(hint in low for hint in _PERMANENT_FAILURE_HINTS)


class Daemon:
    """Runs queued goals one at a time and records a heartbeat after every cycle."""

    def __init__(self, queue: GoalQueue, status_path: Path | None = None, *, name: str = "elora-daemon"):
        self.queue = queue
        self.status_path = Path(status_path) if status_path else queue.path.with_name("status.json")
        self.name = name
        self.cycles = 0

    def _write_status(self, **extra: Any) -> dict[str, Any]:
        now = _now()
        status = {
            "name": self.name,
            "pid": os.getpid(),
            "updated_ts": now,
            "cycles": self.cycles,
            "queue": self.queue.stats(),
        }
        status.update(extra)
        if "consecutive_failures" not in extra:
            previous = self.read_status() or {}
            if extra.get("last_outcome") == "failed":
                status["consecutive_failures"] = int(previous.get("consecutive_failures") or 0) + 1
            elif extra.get("last_outcome") == "done":
                status["consecutive_failures"] = 0
            else:
                status["consecutive_failures"] = int(previous.get("consecutive_failures") or 0)
            if "heal" not in extra and "heal" in previous:
                status["heal"] = previous["heal"]
        _atomic_write(self.status_path, status)
        return status

    def read_status(self) -> dict[str, Any] | None:
        if not self.status_path.is_file():
            return None
        try:
            data = json.loads(self.status_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def _perceive(self, perceive: Callable[[], dict[str, Any]] | None, cycle: int) -> dict[str, Any] | None:
        """Run the perception hook safely; a broken observer must never stall the daemon."""
        if perceive is None:
            return None
        try:
            obs = perceive()
        except Exception as exc:  # noqa: BLE001
            return {"error": f"{type(exc).__name__}: {exc}", "cycle": cycle}
        return obs if isinstance(obs, dict) else {"value": obs, "cycle": cycle}

    def run_once(
        self,
        executor: Executor,
        *,
        perceive: Callable[[], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Claim the next queued goal and run it. Returns an outcome record.

        If ``perceive`` is given it is called at the start of every cycle; a goal
        it generates is picked up on the next cycle. Never raises for goal,
        perception or executor failures: they are recorded on the goal/heartbeat.
        """
        perception = self._perceive(perceive, self.cycles)
        extra: dict[str, Any] = {"perception": perception} if perception is not None else {}
        from elora.events import ScheduleStore, is_daemon_paused

        state_dir = self.status_path.parent
        if is_daemon_paused(state_dir):
            self.cycles += 1
            self._write_status(last_outcome="paused", paused=True, **extra)
            return {"outcome": "paused", "paused": True, "perception": perception}
        try:
            from elora.authority import load_authority
            from elora.reflexes import ReflexEngine

            auth_snap = load_authority(state_dir / "authority.json")
            ref_engine = ReflexEngine(state_dir.parent, state_dir=state_dir)
            ref_out = ref_engine.evaluate_all(
                halted=False,
                owner_granted=bool(auth_snap.get("granted")),
                desktop_armed=False,
            )
            fired = [r for r in ref_out if r.get("fired") or r.get("degraded")]
            if fired:
                extra["reflexes"] = fired
        except Exception:  # noqa: BLE001 - reflexes must never crash daemon
            pass
        try:
            for sched in ScheduleStore(state_dir / "schedules.json").due_and_mark():
                self.queue.enqueue(
                    sched["title"],
                    lane=sched.get("lane") or "coding",
                    origin=sched.get("origin") or "schedule",
                )
        except Exception:
            pass
        try:
            from elora.trainer import SelfTrainer

            trainer = SelfTrainer(state_dir.parent, state_dir=state_dir)
            if trainer.is_due():
                self.queue.enqueue(
                    "Run an autonomous self-training A/B benchmark cycle and consolidate winning lessons.",
                    lane="reasoning",
                    origin="self-training",
                )
                trainer.mark_run()
        except Exception:
            pass
        # Pick up goals queued by another process (daemon add) before choosing work.
        self.queue.refresh()
        goal = self.queue.next_queued()
        if goal is None:
            self.cycles += 1
            self._write_status(last_outcome="idle", **extra)
            return {"outcome": "idle", "perception": perception}
        claimed = self.queue.claim(goal["id"])
        if claimed is None:
            return {"outcome": "lost", "perception": perception}
        try:
            result = executor(dict(claimed)) or {}
        except Exception as exc:  # noqa: BLE001 - daemon must survive any executor failure
            self.queue.fail(claimed["id"], f"{type(exc).__name__}: {exc}", permanent=_is_permanent_failure(str(exc)))
            after = self.queue.get(claimed["id"]) or {}
            self.cycles += 1
            self._write_status(last_outcome="failed", last_goal=claimed["id"], last_error=str(exc), **extra)
            return {"outcome": "failed", "goal": after, "perception": perception}
        status = str(result.get("status") or "")
        if status in ("done", "ok", "success"):
            summary = str(result.get("text") or result.get("summary") or "")
            self.queue.complete(claimed["id"], summary, judge=result.get("judge"), plan=result.get("plan"))
            outcome = "done"
        else:
            error = str(result.get("error") or result.get("blocked") or status or "executor returned no status")
            self.queue.fail(claimed["id"], error, permanent=_is_permanent_failure(error))
            outcome = "failed"
        try:
            from elora import voice_studio

            msg = (
                f"Goal completed: {str(claimed.get('title') or '')[:80]}"
                if outcome == "done"
                else f"Goal failed: {str(claimed.get('title') or '')[:80]}"
            )
            voice_studio.announce_autonomous("goal_done" if outcome == "done" else "goal_failed", msg)
        except Exception:
            pass
        after = self.queue.get(claimed["id"]) or {}
        self.cycles += 1
        self._write_status(last_outcome=outcome, last_goal=claimed["id"], **extra)
        return {"outcome": outcome, "goal": after, "perception": perception}

    def run_forever(
        self,
        executor: Executor,
        *,
        poll_interval_s: float = 2.0,
        max_cycles: int | None = None,
        stop_event: threading.Event | None = None,
        idle_sleep: float | None = None,
        perceive: Callable[[], dict[str, Any]] | None = None,
        heal_every: int | None = None,
        wake: Any = None,
    ) -> None:
        """Drain the queue continuously; sleep only while idle. Stops on event or max_cycles.

        If ``heal_every`` is set, every N cycles the healer diagnoses the state
        directory and the result is recorded in the heartbeat (the daemon is
        already running, so it does not relaunch itself). If ``wake`` (a
        WakeListener) is given, it runs in a background thread next to the loop
        and queues goals from spoken wake-word commands.
        """
        stop = stop_event or threading.Event()
        sleep_s = poll_interval_s if idle_sleep is None else idle_sleep
        done_cycles = 0
        wake_thread = None
        if wake is not None:
            wake_thread = threading.Thread(target=wake.run, kwargs={"stop_event": stop}, name="elora-wake", daemon=True)
            wake_thread.start()
        try:
            while not stop.is_set():
                outcome = self.run_once(executor, perceive=perceive)
                done_cycles += 1
                if heal_every and heal_every > 0 and done_cycles % heal_every == 0:
                    self._heal_once()
                if outcome["outcome"] == "idle":
                    stop.wait(max(0.0, sleep_s))
                if max_cycles is not None and done_cycles >= max_cycles:
                    break
        finally:
            if wake_thread is not None:
                stop.set()
                wake_thread.join(timeout=5.0)

    def _heal_once(self) -> None:
        """Diagnose self-state; record a heal report in the heartbeat. Never raises."""
        try:
            from elora.healer import Healer

            healer = Healer(self.status_path.parent)
            problems = healer.diagnose()
            self._write_status(heal={"healthy": not problems, "problems": [p["key"] for p in problems]})
        except Exception:  # noqa: BLE001 - healing must never stall the daemon
            pass


def make_goal_executor(router, registry, policy, request_policy, system_prompt, learning_store=None) -> Executor:
    """Real executor: route a goal through the bounded tool loop with its own lane/hands.

    If ``learning_store`` is given, every outcome is recorded and lessons are injected.
    """
    from elora.loop import run_goal
    from elora.planner import decompose_goal, judge_result

    def _execute(goal: dict[str, Any]) -> dict[str, Any]:
        if goal.get("origin") == "self-training" and learning_store is not None:
            from elora.benchmark import make_run_goal_runner
            from elora.trainer import SelfTrainer

            state_dir = learning_store.episodes_path.parent
            trainer = SelfTrainer(state_dir.parent, state_dir=state_dir)
            probe_runner = make_run_goal_runner(router, registry, policy, request_policy)
            res = trainer.run_cycle(probe_runner, base_prompt=system_prompt)
            delta = float(res.get("delta") or 0.0)
            promoted = bool(res.get("promoted"))
            if promoted:
                try:
                    from elora import voice_studio

                    voice_studio.announce_autonomous(
                        "training_win",
                        f"Self-training complete. Promoted improved lessons with delta {delta:+.0%}.",
                    )
                except Exception:
                    pass
            summary = (
                f"Baseline {res.get('baseline_rate', 0):.0%} -> Treatment {res.get('treatment_rate', 0):.0%} "
                f"(delta {delta:+.0%}, {'promoted' if promoted else 'rejected'})."
            )
            return {"status": "done", "text": summary}
        plan = decompose_goal(goal["title"])
        # Inject learned lessons into the system prompt (bounded, untrusted reference).
        full_prompt = system_prompt
        if plan:
            plan_block = "Plan:\n" + "\n".join(f"{i+1}. {s}" for i, s in enumerate(plan))
            full_prompt = f"{full_prompt}\n\n{plan_block}".strip()
        if learning_store is not None:
            addition = learning_store.system_prompt_addition()
            if addition:
                full_prompt = f"{full_prompt}\n\n{addition}"
        groups = list(goal.get("hands") or [])
        if not groups and getattr(policy, "full_authority", False) and hasattr(registry, "all_groups"):
            # Owner full authority: goals with no explicit hands get every hand group.
            groups = registry.all_groups()
        out = run_goal(
            goal=goal["title"],
            router=router,
            registry=registry,
            policy=policy,
            request_policy=request_policy,
            enabled_groups=groups,
            system_prompt=full_prompt,
            lane=goal.get("lane") or "coding",
        )
        verdict = judge_result(goal["title"], out, trace=out.get("trace"))
        if out.get("status") == "done" and verdict["passed"]:
            if learning_store is not None:
                learning_store.record({**goal, "status": "done", "summary": str(out.get("text") or "")})
                learning_store.consolidate()
            return {"status": "done", "text": str(out.get("text") or ""), "judge": verdict, "plan": plan}
        if out.get("status") == "done" and not verdict["passed"]:
            error = f"rubric_gate_failed ({verdict['score']}/10): {'; '.join(verdict['reasons']) or 'below threshold'}"
        else:
            error = str(out.get("blocked") or out.get("status") or "run_goal failed")
        if learning_store is not None:
            learning_store.record({**goal, "status": "failed", "error": error})
            learning_store.consolidate()
        return {"status": "failed", "error": error, "judge": verdict, "plan": plan}

    return _execute
