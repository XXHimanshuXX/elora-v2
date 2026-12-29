"""Tests for self-healing: diagnosis + safe repairs (GOD Goal slice 8 / HEAL)."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from elora.daemon import Daemon, GoalQueue
from elora.healer import Healer


class HealerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.healer = Healer(self.dir, stale_heartbeat_s=120, failure_threshold=3)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_status(self, **kw) -> None:
        base = {"name": "elora-daemon", "pid": 1, "updated_ts": int(time.time()), "cycles": 1, "queue": {}, "last_outcome": "idle", "consecutive_failures": 0}
        base.update(kw)
        (self.dir / "status.json").write_text(json.dumps(base), encoding="utf-8")

    def test_healthy_state_has_no_problems(self) -> None:
        self._write_status()
        (self.dir / "goals.json").write_text(json.dumps({"version": 1, "goals": []}), encoding="utf-8")
        self.assertEqual(self.healer.diagnose(), [])

    def test_missing_heartbeat_detected(self) -> None:
        keys = [p["key"] for p in self.healer.diagnose()]
        self.assertIn("no_heartbeat", keys)

    def test_stale_heartbeat_detected(self) -> None:
        self._write_status(updated_ts=int(time.time()) - 999)
        keys = [p["key"] for p in self.healer.diagnose()]
        self.assertIn("stale_heartbeat", keys)

    def test_corrupt_status_detected(self) -> None:
        (self.dir / "status.json").write_text("{not valid json", encoding="utf-8")
        keys = [p["key"] for p in self.healer.diagnose()]
        self.assertIn("corrupt_status", keys)

    def test_corrupt_goals_detected(self) -> None:
        self._write_status()
        (self.dir / "goals.json").write_text("garbage", encoding="utf-8")
        keys = [p["key"] for p in self.healer.diagnose()]
        self.assertIn("corrupt_goals", keys)

    def test_failure_streak_detected(self) -> None:
        self._write_status(consecutive_failures=5)
        keys = [p["key"] for p in self.healer.diagnose()]
        self.assertIn("failure_streak", keys)

    def test_orphaned_running_goal_detected(self) -> None:
        self._write_status()
        (self.dir / "goals.json").write_text(json.dumps({"version": 1, "goals": [{"id": "g1", "status": "running"}]}), encoding="utf-8")
        keys = [p["key"] for p in self.healer.diagnose()]
        self.assertIn("orphaned_running", keys)

    def test_repair_quarantines_corrupt_state(self) -> None:
        self._write_status()
        (self.dir / "goals.json").write_text("garbage", encoding="utf-8")
        report = self.healer.repair(restart_fn=None)
        self.assertFalse(report["healthy"])
        self.assertTrue(any("quarantined goals.json" in a for a in report["actions"]))
        self.assertFalse((self.dir / "goals.json").exists())
        backups = list(self.dir.glob("goals.*.corrupt.json"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "garbage")

    def test_repair_calls_restart_for_stale_heartbeat(self) -> None:
        self._write_status(updated_ts=int(time.time()) - 999)
        calls = []
        report = self.healer.repair(restart_fn=lambda: calls.append("restart"))
        self.assertTrue(report["restarted"])
        self.assertEqual(calls, ["restart"])
        self.assertTrue(any("invoked daemon restart" in a for a in report["actions"]))

    def test_repair_restart_failure_is_captured(self) -> None:
        self._write_status(updated_ts=int(time.time()) - 999)

        def boom() -> None:
            raise RuntimeError("cannot spawn")

        report = self.healer.repair(restart_fn=boom)
        self.assertFalse(report["restarted"])
        self.assertTrue(any("restart failed" in a for a in report["actions"]))

    def test_repair_healthy_does_nothing(self) -> None:
        self._write_status()
        report = self.healer.repair(restart_fn=lambda: None)
        self.assertTrue(report["healthy"])
        self.assertEqual(report["actions"], [])

    def test_heal_audit_log_written(self) -> None:
        report = self.healer.repair(restart_fn=None)
        self.assertTrue((self.dir / "heal.jsonl").is_file())
        lines = (self.dir / "heal.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertGreater(len(lines), 0)
        self.assertEqual(json.loads(lines[-1])["action"], "repair")

    def test_daemon_heal_once_records_healthy_in_heartbeat(self) -> None:
        q = GoalQueue(self.dir / "goals.json")
        d = Daemon(q, self.dir / "status.json")
        d._write_status(last_outcome="idle")
        d._heal_once()
        st = d.read_status()
        self.assertEqual(st.get("heal"), {"healthy": True, "problems": []})

    def test_daemon_run_forever_with_heal_every(self) -> None:
        import threading

        q = GoalQueue(self.dir / "goals.json")
        d = Daemon(q, self.dir / "status.json")
        stop = threading.Event()
        d.run_forever(lambda g: {"status": "done"}, poll_interval_s=0.01, max_cycles=6, stop_event=stop, heal_every=5)
        st = d.read_status()
        self.assertIn("heal", st)
        self.assertTrue(st["heal"]["healthy"])
        self.assertEqual(st["cycles"], 6)


if __name__ == "__main__":
    unittest.main()
