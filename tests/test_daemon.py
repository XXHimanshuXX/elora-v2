"""Tests for the persistent autonomous daemon's durable goal queue (GOD Goal slice 1)."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from elora.daemon import Daemon, GoalQueue


class GoalQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.path = self.dir / "goals.json"
        self.status_path = self.dir / "status.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_enqueue_persists_and_reloads(self) -> None:
        q = GoalQueue(self.path)
        g = q.enqueue("Write a hello world CLI", lane="coding", hands=["files"])
        self.assertTrue(g["id"].startswith("g-"))
        self.assertEqual(g["status"], "queued")
        self.assertEqual(g["hands"], ["files"])
        self.assertTrue(self.path.is_file())
        q2 = GoalQueue(self.path)
        listed = q2.list()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["title"], "Write a hello world CLI")
        self.assertEqual(listed[0]["id"], g["id"])

    def test_empty_title_rejected(self) -> None:
        q = GoalQueue(self.path)
        with self.assertRaises(ValueError):
            q.enqueue("   ")

    def test_claim_complete_lifecycle(self) -> None:
        q = GoalQueue(self.path)
        g = q.enqueue("do a thing")
        self.assertEqual(q.next_queued()["id"], g["id"])
        claimed = q.claim(g["id"])
        self.assertEqual(claimed["status"], "running")
        self.assertEqual(claimed["attempts"], 1)
        self.assertIsNone(q.next_queued())
        q.complete(g["id"], "all done")
        done = q.get(g["id"])
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["summary"], "all done")
        self.assertIsNotNone(done["finished_ts"])

    def test_failure_requeues_then_exhausts(self) -> None:
        q = GoalQueue(self.path)
        g = q.enqueue("flaky", max_attempts=2)
        q.claim(g["id"])
        q.fail(g["id"], "boom")
        self.assertEqual(q.get(g["id"])["status"], "queued")
        q.claim(g["id"])
        self.assertEqual(q.get(g["id"])["attempts"], 2)
        q.fail(g["id"], "boom again")
        self.assertEqual(q.get(g["id"])["status"], "failed")
        self.assertEqual(q.get(g["id"])["error"], "boom again")
        self.assertIsNone(q.next_queued())

    def test_retry_resets_failed_goal(self) -> None:
        q = GoalQueue(self.path)
        g = q.enqueue("retry me", max_attempts=1)
        q.claim(g["id"])
        q.fail(g["id"], "nope")
        self.assertEqual(q.get(g["id"])["status"], "failed")
        r = q.retry(g["id"])
        self.assertEqual(r["status"], "queued")
        self.assertEqual(r["attempts"], 0)
        self.assertEqual(r["error"], "")
        self.assertIsNone(q.retry("missing"))

    def test_crash_recovery_requeues_running_goals(self) -> None:
        q = GoalQueue(self.path)
        g = q.enqueue("interrupted work")
        q.claim(g["id"])
        self.assertEqual(q.get(g["id"])["status"], "running")
        # Simulate a process restart: a new queue reads the same file.
        q2 = GoalQueue(self.path)
        recovered = q2.get(g["id"])
        self.assertEqual(recovered["status"], "queued")
        self.assertEqual(recovered["attempts"], 1)  # attempt not lost
        self.assertEqual(q2.next_queued()["id"], g["id"])

    def test_corrupt_file_is_tolerated(self) -> None:
        self.path.write_text("{not json", encoding="utf-8")
        q = GoalQueue(self.path)
        self.assertEqual(q.list(), [])
        g = q.enqueue("after corruption")
        self.assertEqual(GoalQueue(self.path).get(g["id"])["title"], "after corruption")

    def test_stats_counts_states(self) -> None:
        q = GoalQueue(self.path)
        a = q.enqueue("a")
        q.enqueue("b")
        q.claim(a["id"])
        s = q.stats()
        self.assertEqual(s["running"], 1)
        self.assertEqual(s["queued"], 1)
        self.assertEqual(s["total"], 2)

    def test_atomic_write_leaves_no_temp_files(self) -> None:
        q = GoalQueue(self.path)
        for i in range(5):
            q.enqueue(f"goal {i}")
        leftovers = [p.name for p in self.dir.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_fifo_order(self) -> None:
        q = GoalQueue(self.path)
        ids = [q.enqueue(f"g{i}")["id"] for i in range(4)]
        claimed = []
        while q.next_queued():
            nxt = q.next_queued()
            q.claim(nxt["id"])
            claimed.append(nxt["id"])
        self.assertEqual(claimed, ids)


class DaemonTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.queue = GoalQueue(self.dir / "goals.json")
        self.daemon = Daemon(self.queue, self.dir / "status.json")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_run_once_idle_writes_heartbeat(self) -> None:
        out = self.daemon.run_once(lambda g: {"status": "done"})
        self.assertEqual(out["outcome"], "idle")
        st = self.daemon.read_status()
        self.assertEqual(st["last_outcome"], "idle")
        self.assertEqual(st["pid"], __import__("os").getpid())

    def test_successful_goal_completes_and_records_summary(self) -> None:
        g = self.queue.enqueue("say hi")
        seen = []

        def executor(goal):
            seen.append(goal["id"])
            return {"status": "done", "text": "hello from the daemon"}

        out = self.daemon.run_once(executor)
        self.assertEqual(out["outcome"], "done")
        self.assertEqual(seen, [g["id"]])
        done = self.queue.get(g["id"])
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["summary"], "hello from the daemon")
        st = self.daemon.read_status()
        self.assertEqual(st["last_outcome"], "done")
        self.assertEqual(st["last_goal"], g["id"])

    def test_executor_exception_is_contained_and_retried(self) -> None:
        g = self.queue.enqueue("explode", max_attempts=2)
        calls = {"n": 0}

        def executor(goal):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("kaboom")
            return {"status": "done", "text": "recovered"}

        first = self.daemon.run_once(executor)
        self.assertEqual(first["outcome"], "failed")
        self.assertEqual(self.queue.get(g["id"])["status"], "queued")
        self.assertIn("kaboom", self.queue.get(g["id"])["error"])
        second = self.daemon.run_once(executor)
        self.assertEqual(second["outcome"], "done")
        self.assertEqual(self.queue.get(g["id"])["status"], "done")

    def test_failed_status_from_executor_exhausts_attempts(self) -> None:
        g = self.queue.enqueue("always fails", max_attempts=1)
        out = self.daemon.run_once(lambda goal: {"status": "blocked", "blocked": "deadline_exceeded"})
        self.assertEqual(out["outcome"], "failed")
        final = self.queue.get(g["id"])
        self.assertEqual(final["status"], "failed")
        self.assertEqual(final["error"], "deadline_exceeded")

    def test_run_forever_drains_queue_then_stops(self) -> None:
        self.queue.enqueue("one")
        self.queue.enqueue("two")
        self.queue.enqueue("three")
        stop = threading.Event()
        executor = lambda goal: {"status": "done", "text": f"did {goal['title']}"}
        t = threading.Thread(
            target=self.daemon.run_forever,
            args=(executor,),
            kwargs={"poll_interval_s": 0.01, "stop_event": stop},
            daemon=True,
        )
        t.start()
        deadline = time.time() + 5
        while time.time() < deadline:
            if self.queue.stats()["done"] == 3:
                break
            time.sleep(0.01)
        stop.set()
        t.join(timeout=2)
        self.assertFalse(t.is_alive())
        self.assertEqual(self.queue.stats()["done"], 3)
        self.assertEqual(self.queue.stats()["queued"], 0)

    def test_restart_resumes_interrupted_goal(self) -> None:
        g = self.queue.enqueue("survive a restart", max_attempts=3)
        # First daemon claims the goal and dies mid-flight (simulated by claiming without completing).
        self.queue.claim(g["id"])
        # New process: fresh queue + daemon read from disk.
        queue2 = GoalQueue(self.dir / "goals.json")
        daemon2 = Daemon(queue2, self.dir / "status.json")
        ran = []
        out = daemon2.run_once(lambda goal: (ran.append(goal["id"]), {"status": "done", "text": "finished after restart"})[1])
        self.assertEqual(out["outcome"], "done")
        self.assertEqual(ran, [g["id"]])
        self.assertEqual(queue2.get(g["id"])["status"], "done")
        self.assertEqual(queue2.get(g["id"])["attempts"], 2)

    def test_status_file_is_valid_json(self) -> None:
        self.daemon.run_once(lambda goal: {"status": "done"})
        raw = (self.dir / "status.json").read_text(encoding="utf-8")
        data = json.loads(raw)
        self.assertIn("queue", data)
        self.assertIn("cycles", data)

    def test_goal_added_by_another_process_is_picked_up(self) -> None:
        # The running daemon holds its own in-memory queue; a separate CLI adds a goal on disk.
        other = GoalQueue(self.dir / "goals.json")
        added = other.enqueue("queued from another process")
        out = self.daemon.run_once(lambda goal: {"status": "done", "text": "picked up"})
        self.assertEqual(out["outcome"], "done")
        self.assertEqual(out["goal"]["id"], added["id"])
        self.assertEqual(self.queue.get(added["id"])["status"], "done")

    def test_refresh_does_not_overwrite_in_process_state(self) -> None:
        g = self.queue.enqueue("local goal")
        # An outside writer rewrites the file with stale content for the same goal id.
        stale = {"version": 1, "goals": [{**g, "status": "queued", "title": "tampered"}]}
        (self.dir / "goals.json").write_text(json.dumps(stale), encoding="utf-8")
        self.assertEqual(self.queue.refresh(), 0)
        self.assertEqual(self.queue.get(g["id"])["title"], "local goal")


if __name__ == "__main__":
    unittest.main()
