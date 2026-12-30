"""Tests for Wave 3 Command Centre modules (events, approvals, schedules, connectors, backups, voice cfg)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from elora.connectors import create_backup, key_status_matrix, list_backups
from elora.daemon import Daemon, GoalQueue
from elora.events import (
    ApprovalQueue,
    ScheduleStore,
    collect_events,
    is_daemon_paused,
    set_daemon_paused,
)
from elora.router import CircuitBreaker
from elora.voice import get_tts_settings, set_tts_settings


class CommandCentreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.state = self.root / "state"
        self.memory = self.root / "memory"
        self.state.mkdir()
        self.memory.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_approval_queue_lifecycle(self) -> None:
        aq = ApprovalQueue(self.state / "approvals.json")
        item = aq.request("shell.run", "Run cleanup script", risk="high")
        self.assertEqual(item["status"], "pending")
        self.assertEqual(len(aq.list(status="pending")), 1)
        decided = aq.decide(item["id"], "approve", note="ok")
        self.assertEqual(decided["status"], "approved")
        self.assertEqual(aq.list(status="pending"), [])
        with self.assertRaises(ValueError):
            aq.decide(item["id"], "maybe")

    def test_schedule_store_and_daemon_pause(self) -> None:
        ss = ScheduleStore(self.state / "schedules.json")
        s = ss.add("Check disk space", 600, lane="coding")
        due = ss.due_and_mark(now=1000)
        self.assertEqual(len(due), 1)
        self.assertEqual(ss.due_and_mark(now=1200), [])
        self.assertEqual(len(ss.due_and_mark(now=1601)), 1)
        self.assertEqual(ss.toggle(s["id"], False)["enabled"], False)
        self.assertTrue(ss.delete(s["id"]))

        # Pause flag stops Daemon.run_once cleanly
        self.assertFalse(is_daemon_paused(self.state))
        set_daemon_paused(self.state, True)
        q = GoalQueue(self.state / "goals.json")
        q.enqueue("should wait")
        d = Daemon(q, self.state / "status.json")
        out = d.run_once(lambda g: {"status": "done", "text": "ran"})
        self.assertEqual(out["outcome"], "paused")
        self.assertEqual(q.stats()["queued"], 1)
        set_daemon_paused(self.state, False)
        self.assertFalse(is_daemon_paused(self.state))

    def test_collect_events_merges_and_filters(self) -> None:
        (self.state / "actions.jsonl").write_text(
            json.dumps({"ts": 100, "capability": "shell.run", "returncode": 0, "elapsed_ms": 12, "command": "echo hi"}) + "\n",
            encoding="utf-8",
        )
        (self.state / "defense.jsonl").write_text(
            json.dumps({"ts": 200, "healthy": True, "checks": ["a", "b"], "finding_keys": []}) + "\n",
            encoding="utf-8",
        )
        all_evs = collect_events(self.state, root=self.root)
        self.assertEqual(len(all_evs), 2)
        self.assertEqual(all_evs[0]["kind"], "defense")  # newest first
        only_actions = collect_events(self.state, root=self.root, kind="action")
        self.assertEqual(len(only_actions), 1)

    def test_key_matrix_and_backup(self) -> None:
        lanes_p = self.root / "lanes.json"
        lanes_p.write_text(
            json.dumps({"fast": [{"provider": "demo", "key_env": "ELORA_TEST_MISSING_KEY_XYZ"}]}),
            encoding="utf-8",
        )
        matrix = key_status_matrix(lanes_p)
        self.assertEqual(matrix[0]["status"], "missing")
        (self.memory / "notes").mkdir()
        (self.memory / "notes" / "hi.md").write_text("hello", encoding="utf-8")
        (self.state / "goals.json").write_text("{}", encoding="utf-8")
        bk = create_backup(self.root, out_dir=self.root / "backups")
        self.assertTrue(bk["ok"])
        self.assertEqual(bk["files"], 2)
        listed = list_backups(self.root, out_dir=self.root / "backups")
        self.assertEqual(len(listed), 1)

    def test_breaker_clear_and_tts_settings(self) -> None:
        cb = CircuitBreaker(cooldown_s=60, max_cooldown_s=300)
        cb.trip("demo:m1")
        self.assertEqual(cb.active_count(), 1)
        self.assertEqual(cb.clear(), 1)
        self.assertEqual(cb.active_count(), 0)

        sp = self.state / "voice.json"
        set_tts_settings(voice_name="Microsoft Zira Desktop", rate=2, settings_path=sp)
        cfg = get_tts_settings(sp)
        self.assertEqual(cfg["voice"], "Microsoft Zira Desktop")
        self.assertEqual(cfg["rate"], 2)


if __name__ == "__main__":
    unittest.main()
