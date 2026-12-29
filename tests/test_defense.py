"""Tests for the defensive self-audit (GOD Goal slice 5 / DEFEND)."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from elora.config import Policy, ServerLimits
from elora.defense import DefenseAudit


def _policy(td: Path) -> Policy:
    return Policy(
        allowed_roots=[td],
        writable_roots=[td],
        archive_root=td / "archive",
        secret_roots=[td / "secrets"],
        blocked_secret_globs=["*.env", "*.key"],
        cooldown_s=60,
        max_cooldown_s=600,
        request_deadline_s=5.0,
        max_loop_steps=4,
        max_tool_output_chars=2000,
        lane_max_tokens={"fast": 512, "coding": 1024, "reasoning": 1024, "vision": 512},
        ledger_max_bytes=4096,
        ledger_max_backups=1,
        server_limits=ServerLimits(
            max_body_bytes=4096,
            max_threads=4,
            max_sessions=3,
            session_idle_ttl_s=60,
            max_history_turns=2,
            max_history_bytes=256,
            read_timeout_s=5,
        ),
        temp_dir=td,
    )


class DefenseAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.td = Path(self._td.name)
        self.state_dir = self.td / "state"
        self.state_dir.mkdir()
        (self.state_dir / "status.json").write_text(
            json.dumps({"updated_ts": 1000, "consecutive_failures": 0}), encoding="utf-8"
        )
        self.server_dir = self.td / "elora"
        self.server_dir.mkdir()
        (self.server_dir / "server.py").write_text(
            "# /api/shutdown\n# _handle_shutdown\n", encoding="utf-8"
        )
        self.policy = _policy(self.td)
        self.clean_snapshot = {
            "listeners": [{"port": 8765, "addr": "127.0.0.1", "pid": 1, "process": "python"}],
            "defender": {"realtime": True, "antivirus": True},
            "firewall": [{"name": "Domain", "enabled": True}],
            "probe_error": "",
        }

    def _audit(self, snapshot=None, *, now: int = 1500, record: bool = True) -> dict:
        audit = DefenseAudit(
            self.td,
            self.state_dir,
            self.policy,
            observatory_fn=(lambda: snapshot if snapshot is not None else self.clean_snapshot),
            clock=lambda: float(now),
        )
        return audit.audit(record=record)

    def test_clean_state_is_healthy_and_records_audit_line(self) -> None:
        report = self._audit(now=1010)
        self.assertTrue(report["healthy"], report)
        self.assertEqual(report["findings"], [])
        self.assertIn("policy_gates", report["checks"])
        self.assertIn("network_exposure", report["checks"])
        log_path = self.state_dir / "defense.jsonl"
        self.assertTrue(log_path.is_file())
        row = json.loads(log_path.read_text(encoding="utf-8").splitlines()[-1])
        self.assertTrue(row["healthy"])
        self.assertEqual(row["finding_keys"], [])

    def test_secret_material_is_flagged_without_leaking_value(self) -> None:
        fake_key = "sk-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"
        (self.td / "notes.md").write_text(f"my key is {fake_key}\n", encoding="utf-8")
        report = self._audit(now=1010)
        self.assertFalse(report["healthy"])
        hits = [f for f in report["findings"] if f["key"] == "secret_material"]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["path"], "notes.md")
        self.assertEqual(hits[0]["pattern"], "provider_key")
        self.assertNotIn(fake_key, json.dumps(report))

    def test_placeholder_test_keys_are_not_flagged(self) -> None:
        (self.td / "test_sample.py").write_text(
            'KEY = "sk-1234567890abcdefghij"\nOTHER = "sk-test-secret-value-99999"\n', encoding="utf-8"
        )
        report = self._audit(now=1010)
        self.assertFalse([f for f in report["findings"] if f["key"] == "secret_material"], report)

    def test_secret_file_inside_repo_is_flagged(self) -> None:
        (self.td / "local.env").write_text("PLACEHOLDER=1\n", encoding="utf-8")
        report = self._audit(now=1010)
        keys = [f["key"] for f in report["findings"]]
        self.assertIn("secret_file_in_repo", keys)

    def test_stale_heartbeat_and_failure_streak_flagged(self) -> None:
        report = self._audit(now=5000)
        keys = [f["key"] for f in report["findings"]]
        self.assertIn("stale_heartbeat", keys)

        (self.state_dir / "status.json").write_text(
            json.dumps({"updated_ts": 4990, "consecutive_failures": 4}), encoding="utf-8"
        )
        report2 = self._audit(now=5000)
        keys2 = [f["key"] for f in report2["findings"]]
        self.assertIn("failure_streak", keys2)
        self.assertNotIn("stale_heartbeat", keys2)

    def test_missing_or_corrupt_heartbeat_flagged(self) -> None:
        (self.state_dir / "status.json").write_text("{not json", encoding="utf-8")
        keys = [f["key"] for f in self._audit(now=1010)["findings"]]
        self.assertIn("corrupt_heartbeat", keys)

        (self.state_dir / "status.json").unlink()
        keys2 = [f["key"] for f in self._audit(now=1010)["findings"]]
        self.assertIn("no_heartbeat", keys2)

    def test_exposed_elora_listener_flagged_and_loopback_ok(self) -> None:
        exposed = dict(self.clean_snapshot)
        exposed["listeners"] = [
            {"port": 8765, "addr": "0.0.0.0", "pid": 1, "process": "python"},
            {"port": 5000, "addr": "0.0.0.0", "pid": 2, "process": "other"},
        ]
        keys = [f["key"] for f in self._audit(exposed, now=1010)["findings"]]
        self.assertEqual(keys, ["exposed_listener"])

    def test_host_defense_off_flagged(self) -> None:
        weak = dict(self.clean_snapshot)
        weak["defender"] = {"realtime": False, "antivirus": True}
        weak["firewall"] = [{"name": "Public", "enabled": False}]
        keys = [f["key"] for f in self._audit(weak, now=1010)["findings"]]
        self.assertIn("defender_realtime_off", keys)
        self.assertIn("firewall_profile_off", keys)

    def test_missing_kill_switch_is_flagged(self) -> None:
        (self.server_dir / "server.py").write_text("# nothing here\n", encoding="utf-8")
        keys = [f["key"] for f in self._audit(now=1010)["findings"]]
        self.assertIn("kill_switch_missing", keys)

    def test_probe_failure_is_a_note_not_a_crash(self) -> None:
        report = self._audit({"probe_error": "TimeoutExpired"}, now=1010)
        self.assertTrue(any("probe error" in n for n in report["notes"]))

    def test_observatory_exception_is_contained(self) -> None:
        def boom():
            raise RuntimeError("probe down")

        audit = DefenseAudit(self.td, self.state_dir, self.policy, observatory_fn=boom, clock=lambda: 1010.0)
        report = audit.audit(record=False)
        self.assertTrue(any("observatory probe failed" in n for n in report["notes"]))

    def test_audit_timestamps_recorded(self) -> None:
        self._audit(now=1234)
        row = json.loads((self.state_dir / "defense.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(row["ts"], 1234)
        self.assertLessEqual(time.time(), time.time())


if __name__ == "__main__":
    unittest.main()
