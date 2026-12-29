"""Tests for the supervisor watchdog + startup script (GOD Goal slice 8b)."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from elora.supervisor import Supervisor, write_startup_script


class SupervisorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.launches: list[int] = []
        self.sup = Supervisor(
            self.dir,
            root=self.dir,
            stale_heartbeat_s=120,
            check_interval_s=0.01,
            relaunch_cooldown_s=0.0,
            launcher=lambda: self.launches.append(1),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _heartbeat(self, age_s: int = 0) -> None:
        (self.dir / "status.json").write_text(
            json.dumps({"pid": 1, "updated_ts": int(time.time()) - age_s, "cycles": 1, "last_outcome": "idle", "consecutive_failures": 0}),
            encoding="utf-8",
        )

    def test_fresh_heartbeat_needs_no_restart(self) -> None:
        self._heartbeat(0)
        needed, reason = self.sup.needs_restart()
        self.assertFalse(needed)
        self.assertEqual(self.launches, [])

    def test_stale_heartbeat_triggers_relaunch(self) -> None:
        self._heartbeat(999)
        result = self.sup.check_once()
        self.assertTrue(result["relaunched"])
        self.assertEqual(result["reason"], "stale_heartbeat")
        self.assertEqual(len(self.launches), 1)

    def test_missing_heartbeat_triggers_relaunch(self) -> None:
        result = self.sup.check_once()
        self.assertTrue(result["relaunched"])
        self.assertEqual(result["reason"], "no_heartbeat")

    def test_cooldown_prevents_relaunch_storm(self) -> None:
        self._heartbeat(999)
        self.sup.relaunch_cooldown_s = 9999
        first = self.sup.check_once()
        second = self.sup.check_once()
        self.assertTrue(first["relaunched"])
        self.assertEqual(second["action"], "cooldown")
        self.assertEqual(len(self.launches), 1)

    def test_launcher_failure_is_captured(self) -> None:
        self._heartbeat(999)

        def boom() -> None:
            raise RuntimeError("cannot spawn")

        self.sup.launcher = boom
        result = self.sup.check_once()
        self.assertFalse(result["relaunched"])
        self.assertIn("cannot spawn", result["error"])

    def test_run_forever_max_ticks(self) -> None:
        self._heartbeat(999)
        self.sup.run_forever(max_ticks=3)
        self.assertEqual(len(self.launches), 3)

    def test_audit_log_written(self) -> None:
        self._heartbeat(999)
        self.sup.check_once()
        self.assertTrue((self.dir / "supervisor.jsonl").is_file())
        lines = (self.dir / "supervisor.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(lines[-1])["action"], "relaunch")

    def test_relaunch_command_enables_perception_and_wake(self) -> None:
        cmd = self.sup._daemon_command()
        self.assertIn("daemon", cmd)
        self.assertIn("run", cmd)
        self.assertIn("--perceive", cmd)
        self.assertIn("--wake", cmd)

    def test_relaunch_command_can_disable_wake(self) -> None:
        sup = Supervisor(self.dir, root=self.dir, wake=False)
        self.assertNotIn("--wake", sup._daemon_command())

    def test_startup_script_written_to_selected_dir(self) -> None:
        startup = self.dir / "Startup"
        script = write_startup_script(self.dir, state_dir=self.dir / "state", startup_dir=startup)
        self.assertTrue(script.is_file())
        self.assertEqual(script.name, "elora-daemon.vbs")
        text = script.read_text(encoding="utf-8")
        self.assertIn("supervisor run", text)
        self.assertIn("elora.py", text)
        self.assertIn("CurrentDirectory", text)
        self.assertIn("--wake", text)


if __name__ == "__main__":
    unittest.main()
