"""Tests for the learning core: episode log + lesson consolidation (GOD Goal slice 3)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from elora.learning import LearningStore


class LearningStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.state_dir = self.dir / "state"
        self.store = LearningStore(self.state_dir)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_record_and_load_episodes(self) -> None:
        self.store.record({"id": "g1", "origin": "low-ram", "title": "Fix RAM", "status": "done", "summary": "OK", "error": ""})
        self.store.record({"id": "g2", "origin": "low-ram", "title": "Fix RAM again", "status": "failed", "error": "timeout"})
        eps = self.store.episodes()
        self.assertEqual(len(eps), 2)
        self.assertEqual(eps[0]["origin"], "low-ram")
        self.assertEqual(eps[1]["status"], "failed")

    def test_consolidate_groups_by_origin(self) -> None:
        self.store.record({"id": "g1", "origin": "low-ram", "title": "Fix RAM", "status": "done", "summary": "RAM freed"})
        self.store.record({"id": "g2", "origin": "low-ram", "title": "Fix RAM again", "status": "done", "summary": "OK"})
        self.store.record({"id": "g3", "origin": "low-disk", "title": "Clean disk", "status": "failed", "error": "permission"})
        lessons = self.store.consolidate()
        self.assertEqual(len(lessons), 2)
        self.assertEqual(lessons["low-ram"]["done"], 2)
        self.assertEqual(lessons["low-ram"]["total"], 2)
        self.assertEqual(lessons["low-ram"]["success_rate"], 1.0)
        self.assertEqual(lessons["low-disk"]["done"], 0)
        self.assertEqual(lessons["low-disk"]["failed"], 1)
        self.assertEqual(lessons["low-disk"]["success_rate"], 0.0)
        self.assertIn("permission", lessons["low-disk"]["common_error"])

    def test_consolidate_persists_and_loads(self) -> None:
        self.store.record({"id": "g1", "origin": "x", "title": "Test", "status": "done", "summary": "ok"})
        self.store.consolidate()
        self.assertTrue((self.state_dir.parent / "memory" / "lessons.json").is_file())
        loaded = self.store.load_lessons()
        self.assertIn("x", loaded)
        self.assertEqual(loaded["x"]["success_rate"], 1.0)

    def test_system_prompt_addition_bounded_and_includes_stats(self) -> None:
        for i in range(10):
            self.store.record({"id": f"g{i}", "origin": "low-ram", "title": "Fix RAM", "status": "done", "summary": f"OK {i}"})
        self.store.record({"id": "g99", "origin": "low-ram", "title": "Fix RAM fail", "status": "failed", "error": "timeout"})
        self.store.consolidate()
        addition = self.store.system_prompt_addition(max_chars=2000)
        self.assertIn("low-ram", addition)
        self.assertIn("success rate", addition)
        self.assertLess(len(addition), 2100)
        self.assertIn("<!-- daemon learned lessons", addition)
        self.assertIn("<!-- end learned lessons -->", addition)

    def test_empty_store_returns_empty_prompt(self) -> None:
        self.assertEqual(self.store.system_prompt_addition(), "")

    def test_episode_limit_bounded(self) -> None:
        store = LearningStore(self.state_dir, episode_limit=5)
        for i in range(10):
            store.record({"id": f"g{i}", "origin": "x", "title": "Test", "status": "done"})
        eps = store.episodes(limit=100)
        self.assertEqual(len(eps), 5)
        self.assertEqual(eps[-1]["id"], "g9")  # last 5 kept

    def test_consolidate_records_fix_after_failure(self) -> None:
        self.store.record({"id": "g1", "origin": "path-policy", "title": "Read", "status": "failed", "error": "files.read:deny:Path is outside allowed roots"})
        self.store.record({"id": "g2", "origin": "path-policy", "title": "Read again", "status": "done", "summary": "Explain the limit instead of calling files.read outside roots."})
        lessons = self.store.consolidate()
        self.assertIn("Explain the limit", lessons["path-policy"]["fix"])
        addition = self.store.system_prompt_addition()
        self.assertIn("DO NOT repeat this call", addition)
        self.assertIn("fix: Explain the limit", addition)

    def test_consolidate_without_followup_success_has_no_fix(self) -> None:
        self.store.record({"id": "g1", "origin": "x", "title": "T", "status": "failed", "error": "denied"})
        lessons = self.store.consolidate()
        self.assertEqual(lessons["x"]["fix"], "")

    def test_stats_returns_consolidated(self) -> None:
        self.store.record({"id": "g1", "origin": "a", "title": "T", "status": "done"})
        self.store.record({"id": "g2", "origin": "a", "title": "T", "status": "failed", "error": "e"})
        self.store.consolidate()
        stats = self.store.stats()
        self.assertEqual(stats["a"]["total"], 2)
        self.assertEqual(stats["a"]["done"], 1)
        self.assertEqual(stats["a"]["success_rate"], 0.5)


if __name__ == "__main__":
    unittest.main()
