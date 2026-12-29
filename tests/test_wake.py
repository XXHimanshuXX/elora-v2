"""Tests for the always-on wake-word listener (GOD Goal THINK/LISTEN)."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from elora.daemon import Daemon, GoalQueue
from elora.wake import WakeListener, parse_wake_words, split_wake, wake_status


class SplitWakeTests(unittest.TestCase):
    def test_wake_word_with_command(self) -> None:
        detected, command = split_wake("Elora what is the disk usage")
        self.assertTrue(detected)
        self.assertEqual(command, "what is the disk usage")

    def test_wake_word_only(self) -> None:
        detected, command = split_wake("Hey Elora!")
        self.assertTrue(detected)
        self.assertEqual(command, "")

    def test_word_boundary_prevents_false_wake(self) -> None:
        for text in ("flora is a plant", "my explorers are here", "eloras"):
            detected, command = split_wake(text)
            self.assertFalse(detected, text)
            self.assertEqual(command, "")

    def test_punctuation_after_wake_word_is_stripped(self) -> None:
        detected, command = split_wake("Elora, open notepad.")
        self.assertTrue(detected)
        self.assertEqual(command, "open notepad")

    def test_longer_phrase_wins(self) -> None:
        detected, command = split_wake("ok elora list files", ["elora", "ok elora"])
        self.assertTrue(detected)
        self.assertEqual(command, "list files")

    def test_parse_wake_words_default_and_custom(self) -> None:
        self.assertEqual(parse_wake_words(""), ["elora"])
        self.assertEqual(parse_wake_words("hey elora, Elora"), ["hey elora", "elora"])
        self.assertEqual(parse_wake_words(["Jarvis"]), ["jarvis"])


class WakeListenerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.queue = GoalQueue(self.dir / "goals.json")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _listener(self, results, **kwargs):
        calls: list[float] = []

        def fake_listen(timeout_s=None, device=None, settings_path=None):
            calls.append(timeout_s)
            return results.pop(0) if results else {"ok": False, "heard": "", "error": "no speech recognized", "error_code": "no_speech"}

        kwargs.setdefault("poll_pause_s", 0.0)
        listener = WakeListener(
            self.queue,
            state_dir=self.dir,
            listen_fn=fake_listen,
            listen_timeout_s=0.1,
            followup_timeout_s=0.1,
            **kwargs,
        )
        return listener, calls

    def test_silent_window_is_not_an_error(self) -> None:
        listener, calls = self._listener([{"ok": False, "heard": "", "error": "no speech recognized", "error_code": "no_speech"}])
        out = listener.listen_once()
        self.assertEqual(out["outcome"], "silent")
        self.assertEqual(listener.last_error, "")
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.queue.list(), [])

    def test_wake_word_plus_command_queues_goal(self) -> None:
        listener, _ = self._listener([{"ok": True, "heard": "Elora list the files in this folder"}], lane="reasoning", hands=["files"])
        out = listener.listen_once()
        self.assertEqual(out["outcome"], "goal_queued")
        self.assertEqual(out["command"], "list the files in this folder")
        goals = self.queue.list()
        self.assertEqual(len(goals), 1)
        self.assertEqual(goals[0]["title"], "list the files in this folder")
        self.assertEqual(goals[0]["origin"], "voice")
        self.assertEqual(goals[0]["lane"], "reasoning")
        self.assertEqual(goals[0]["hands"], ["files"])
        self.assertIn("Elora", goals[0]["origin_message"])
        self.assertEqual(listener.detections, 1)
        log = (self.dir / "wake.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(log[-1])["event"], "wake")

    def test_speech_without_wake_word_queues_nothing(self) -> None:
        listener, _ = self._listener([{"ok": True, "heard": "the weather looks fine today"}])
        out = listener.listen_once()
        self.assertEqual(out["outcome"], "no_wake")
        self.assertEqual(self.queue.list(), [])

    def test_wake_word_only_then_followup_command(self) -> None:
        spoken: list[str] = []
        listener, calls = self._listener(
            [{"ok": True, "heard": "Elora"}, {"ok": True, "heard": "what time is it"}],
            speak_fn=lambda text: spoken.append(text),
            announce="Yes?",
        )
        out = listener.listen_once()
        self.assertEqual(out["outcome"], "goal_queued")
        self.assertEqual(out["command"], "what time is it")
        self.assertEqual(spoken, ["Yes?"])
        self.assertEqual(len(calls), 2)
        goals = self.queue.list()
        self.assertEqual(len(goals), 1)
        self.assertEqual(goals[0]["title"], "what time is it")
        self.assertEqual(goals[0]["origin"], "voice")

    def test_wake_word_only_then_silence_marks_wake_only(self) -> None:
        listener, _ = self._listener(
            [
                {"ok": True, "heard": "Elora"},
                {"ok": False, "heard": "", "error": "no speech recognized", "error_code": "no_speech"},
            ]
        )
        out = listener.listen_once()
        self.assertEqual(out["outcome"], "wake_only")
        self.assertEqual(self.queue.list(), [])
        log = (self.dir / "wake.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(log[-1])["event"], "wake")

    def test_followup_repeated_wake_word_is_dropped(self) -> None:
        listener, _ = self._listener([{"ok": True, "heard": "Elora"}, {"ok": True, "heard": "elora open notepad"}])
        out = listener.listen_once()
        self.assertEqual(out["command"], "open notepad")
        self.assertEqual(self.queue.list()[0]["title"], "open notepad")

    def test_run_loops_until_max_cycles_and_writes_state(self) -> None:
        listener, calls = self._listener(
            [
                {"ok": False, "heard": "", "error": "no speech recognized", "error_code": "no_speech"},
                {"ok": True, "heard": "Elora say hello"},
                {"ok": False, "heard": "", "error": "no speech recognized", "error_code": "no_speech"},
            ]
        )
        res = listener.run(max_cycles=3)
        self.assertEqual(res["cycles"], 3)
        self.assertEqual(res["detections"], 1)
        self.assertEqual(res["error"], "")
        self.assertEqual(len(calls), 3)
        state = json.loads((self.dir / "wake.json").read_text(encoding="utf-8"))
        self.assertEqual(state["cycles"], 3)
        self.assertEqual(state["detections"], 1)
        self.assertEqual(state["last_goal_id"], self.queue.list()[0]["id"])

    def test_missing_saved_mic_falls_back_to_default(self) -> None:
        calls: list[tuple] = []
        seq = [
            {"ok": False, "heard": "", "error": "input device not found: Headset", "error_code": "device_not_found"},
            {"ok": True, "heard": "Elora open notepad"},
        ]

        def fake(timeout_s=None, device=None, settings_path=None, use_saved=True):
            calls.append((device, use_saved))
            return seq.pop(0)

        listener = WakeListener(self.queue, state_dir=self.dir, listen_fn=fake, listen_timeout_s=0.1, poll_pause_s=0.0)
        out = listener.listen_once()
        self.assertEqual(out["outcome"], "goal_queued")
        self.assertEqual(calls, [(None, True), (None, False)])
        log = (self.dir / "wake.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(log[0])["event"], "device_fallback")
        self.assertEqual(json.loads(log[-1])["event"], "wake")

    def test_unavailable_stt_stops_the_loop(self) -> None:
        listener, calls = self._listener(
            [{"ok": False, "heard": "", "error": "STT unavailable on this platform", "error_code": "stt_unavailable"}]
        )
        res = listener.run(max_cycles=10)
        self.assertEqual(res["cycles"], 1)
        self.assertEqual(len(calls), 1)
        self.assertIn("unavailable", res["error"].lower())
        st = json.loads((self.dir / "wake.json").read_text(encoding="utf-8"))
        self.assertFalse(st["listening"])

    def test_queued_voice_goal_is_run_by_daemon(self) -> None:
        listener, _ = self._listener([{"ok": True, "heard": "Elora run the voice test"}])
        listener.listen_once()
        daemon = Daemon(self.queue, self.dir / "status.json")
        ran: list[str] = []
        out = daemon.run_once(lambda goal: (ran.append(goal["title"]), {"status": "done", "text": "ok"})[1])
        self.assertEqual(out["outcome"], "done")
        self.assertEqual(ran, ["run the voice test"])
        self.assertEqual(self.queue.list()[0]["status"], "done")

    def test_wake_state_records_resolved_device(self) -> None:
        listener, _ = self._listener([
            {"ok": False, "heard": "", "error": "no speech recognized", "error_code": "no_speech", "device": "Headset (Noise Buds X2 Hands-Free AG Audio)"}
        ])
        listener.listen_once()
        state = json.loads((self.dir / "wake.json").read_text(encoding="utf-8"))
        self.assertEqual(state["device"], "Headset (Noise Buds X2 Hands-Free AG Audio)")
        self.assertFalse(state["fallback_default"])

    def test_daemon_run_forever_starts_and_stops_wake_thread(self) -> None:
        results = [{"ok": False, "heard": "", "error": "no speech recognized", "error_code": "no_speech"}]
        listener, _ = self._listener(results, poll_pause_s=0.05)
        daemon = Daemon(self.queue, self.dir / "status.json")
        stop = threading.Event()
        t = threading.Thread(
            target=daemon.run_forever,
            kwargs={"executor": lambda goal: {"status": "done", "text": ""}, "poll_interval_s": 0.05, "max_cycles": 2, "stop_event": stop, "wake": listener},
            daemon=True,
        )
        t.start()
        t.join(timeout=10)
        self.assertFalse(t.is_alive())
        state = json.loads((self.dir / "wake.json").read_text(encoding="utf-8"))
        self.assertFalse(state["listening"])
        self.assertGreaterEqual(state["cycles"], 1)


class WakeStatusTests(unittest.TestCase):
    def test_missing_and_fresh_state(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            st = wake_status(d)
            self.assertFalse(st["present"])
            self.assertFalse(st["alive"])
            (d / "wake.json").write_text(json.dumps({"updated_ts": int(time.time()), "listening": True, "cycles": 4}), encoding="utf-8")
            st2 = wake_status(d)
            self.assertTrue(st2["present"])
            self.assertTrue(st2["alive"])
            (d / "wake.json").write_text(json.dumps({"updated_ts": int(time.time()) - 9999, "listening": True}), encoding="utf-8")
            self.assertFalse(wake_status(d)["alive"])


if __name__ == "__main__":
    unittest.main()
