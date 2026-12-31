"""Unit tests for ELORA Custom Voice Studio & Autonomous Self-Training Engine."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from elora import voice_studio
from elora.trainer import SelfTrainer


class VoiceStudioTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.profiles_path = self.root / "voice_profiles.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_defaults_save_select_and_delete_profiles(self) -> None:
        st = voice_studio.get_studio_state(self.profiles_path)
        self.assertTrue(st["ok"])
        self.assertEqual(st["active"], "elora-core")
        self.assertGreaterEqual(len(st["profiles"]), 3)

        saved = voice_studio.save_profile(
            {
                "name": "ELORA Studio Bright",
                "base_voice": "Microsoft Zira Desktop",
                "rate": 2,
                "pitch_semitones": 2.4,
                "warmth_db": 2.0,
                "presence_db": 3.5,
                "activate": True,
            },
            self.profiles_path,
        )
        self.assertTrue(saved["ok"])
        self.assertEqual(saved["active"], "elora-studio-bright")

        sel = voice_studio.select_profile("elora-calm", self.profiles_path)
        self.assertTrue(sel["ok"])
        self.assertEqual(sel["active"], "elora-calm")

        deleted = voice_studio.delete_profile("elora-studio-bright", self.profiles_path)
        self.assertTrue(deleted["ok"])
        self.assertEqual(voice_studio.delete_profile("does-not-exist", self.profiles_path)["error_code"], "profile_not_found")

    def test_edge_tts_engine_falls_back_to_sapi_when_unavailable(self) -> None:
        from unittest import mock

        voice_studio.save_profile(
            {"name": "ELORA Neural", "slug": "elora-neural", "engine": "edge-tts", "edge_voice": "en-US-AriaNeural", "activate": True},
            self.profiles_path,
        )
        samples = self.root / "samples"
        def fake_sapi(text, out_wav, profile):
            out_wav.parent.mkdir(parents=True, exist_ok=True)
            out_wav.write_bytes(b"RIFF" + b"\x00" * 100)
            return {"ok": True, "path": str(out_wav), "bytes": 104}

        with mock.patch.object(voice_studio, "_render_edge_tts_wav", return_value={"ok": False, "error_code": "offline"}), \
             mock.patch.object(voice_studio, "_render_sapi_wav", side_effect=fake_sapi), \
             mock.patch.object(voice_studio.shutil, "which", return_value=None):
            res = voice_studio.synthesize_profile("hello", slug="elora-neural", profiles_path=self.profiles_path, samples_dir=samples)
        self.assertTrue(res["ok"])
        self.assertEqual(res["engine"], "sapi")

    def test_kokoro_engine_success_and_three_tier_fallback(self) -> None:
        from unittest import mock

        voice_studio.save_profile(
            {"name": "ELORA Kokoro", "slug": "elora-kokoro", "engine": "kokoro", "kokoro_voice": "af_heart", "activate": True},
            self.profiles_path,
        )
        samples = self.root / "samples"

        def fake_wav(text, out_wav, profile):
            out_wav.parent.mkdir(parents=True, exist_ok=True)
            out_wav.write_bytes(b"RIFF" + b"\x00" * 100)
            return {"ok": True, "path": str(out_wav), "bytes": 104}

        with mock.patch.object(voice_studio, "_render_kokoro_wav", side_effect=fake_wav), \
             mock.patch.object(voice_studio.shutil, "which", return_value=None):
            ok_res = voice_studio.synthesize_profile("hello", slug="elora-kokoro", profiles_path=self.profiles_path, samples_dir=samples)
        self.assertTrue(ok_res["ok"])
        self.assertEqual(ok_res["engine"], "kokoro")

        with mock.patch.object(voice_studio, "_render_kokoro_wav", return_value={"ok": False, "error_code": "kokoro_unavailable"}), \
             mock.patch.object(voice_studio, "_has_module", return_value=True), \
             mock.patch.object(voice_studio, "_render_edge_tts_wav", side_effect=fake_wav), \
             mock.patch.object(voice_studio.shutil, "which", return_value=None):
            edge_res = voice_studio.synthesize_profile("hello", slug="elora-kokoro", profiles_path=self.profiles_path, samples_dir=samples)
        self.assertTrue(edge_res["ok"])
        self.assertEqual(edge_res["engine"], "edge-tts")

        with mock.patch.object(voice_studio, "_render_kokoro_wav", return_value={"ok": False, "error_code": "kokoro_unavailable"}), \
             mock.patch.object(voice_studio, "_render_edge_tts_wav", return_value={"ok": False, "error_code": "offline"}), \
             mock.patch.object(voice_studio, "_render_sapi_wav", side_effect=fake_wav), \
             mock.patch.object(voice_studio.shutil, "which", return_value=None):
            sapi_res = voice_studio.synthesize_profile("hello", slug="elora-kokoro", profiles_path=self.profiles_path, samples_dir=samples)
        self.assertTrue(sapi_res["ok"])
        self.assertEqual(sapi_res["engine"], "sapi")

    def test_ffmpeg_filter_builds_pitch_eq_and_loudnorm(self) -> None:
        af = voice_studio.build_ffmpeg_filter({"pitch_semitones": 2.0, "warmth_db": 3.0, "presence_db": 2.5})
        self.assertIn("asetrate=22050*", af)
        self.assertIn("equalizer=f=180", af)
        self.assertIn("equalizer=f=3200", af)
        self.assertIn("loudnorm=", af)

    def test_quiet_hours_and_autonomous_speech_gates(self) -> None:
        self.assertTrue(voice_studio.in_quiet_hours(23, 23, 7))
        self.assertTrue(voice_studio.in_quiet_hours(2, 23, 7))
        self.assertFalse(voice_studio.in_quiet_hours(12, 23, 7))
        self.assertFalse(voice_studio.in_quiet_hours(12, 5, 5))

        # Disabled by default.
        voice_studio._LAST_AUTO_SPEAK_TS = 0.0
        self.assertEqual(
            voice_studio.announce_autonomous("goal_done", "done", profiles_path=self.profiles_path)["skipped"],
            "autonomy_disabled",
        )
        voice_studio.set_autonomy_settings({"enabled": True, "cooldown_s": 60}, self.profiles_path)
        self.assertEqual(
            voice_studio.announce_autonomous("goal_done", "done", profiles_path=self.profiles_path, current_hour=2)["skipped"],
            "quiet_hours",
        )
        self.assertEqual(
            voice_studio.announce_autonomous("low_ram", "ram low", profiles_path=self.profiles_path, current_hour=12)["skipped"],
            "trigger_disabled",
        )
        spoken: list[str] = []
        r1 = voice_studio.announce_autonomous(
            "goal_done",
            "First alert",
            profiles_path=self.profiles_path,
            current_hour=12,
            now_ts=1000.0,
            speak_fn=lambda text, **kw: (spoken.append(text) or {"ok": True}),
        )
        self.assertTrue(r1["ok"])
        self.assertEqual(spoken, ["First alert"])
        # Cooldown blocks immediate second alert.
        r2 = voice_studio.announce_autonomous(
            "goal_done",
            "Second alert",
            profiles_path=self.profiles_path,
            current_hour=12,
            now_ts=1010.0,
            speak_fn=lambda text, **kw: (spoken.append(text) or {"ok": True}),
        )
        self.assertEqual(r2["skipped"], "cooldown")


class SelfTrainerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "state").mkdir(parents=True, exist_ok=True)
        (self.root / "memory").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_detects_weak_origins_and_degraded_routes_and_builds_probes(self) -> None:
        ep_path = self.root / "state" / "episodes.jsonl"
        ep_path.write_text(
            "\n".join(
                [
                    json.dumps({"ts": 1, "id": "g1", "origin": "shell-fix", "title": "Fix path", "status": "failed", "error": "timeout"}),
                    json.dumps({"ts": 2, "id": "g2", "origin": "shell-fix", "title": "Fix path", "status": "failed", "error": "timeout"}),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        ledger = self.root / "memory" / "ledger.jsonl"
        ledger.write_text(
            "\n".join(
                [
                    json.dumps({"provider": "p", "model": "bad", "outcome": "error"}),
                    json.dumps({"provider": "p", "model": "bad", "outcome": "error"}),
                    json.dumps({"provider": "p", "model": "bad", "outcome": "ok"}),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        trainer = SelfTrainer(self.root)
        weak = trainer.detect_weaknesses()
        self.assertEqual(weak["weak_origins"][0]["origin"], "shell-fix")
        self.assertEqual(weak["degraded_routes"][0]["route"], "p:bad")

        train_t, held_t = trainer.build_probes(weak)
        self.assertTrue(any(t.origin == "shell-fix" for t in train_t))
        self.assertTrue(any(t.origin == "shell-fix" for t in held_t))

    def test_run_cycle_promotes_on_gain_and_rejects_regression(self) -> None:
        trainer = SelfTrainer(self.root, clock=lambda: 1000.0)

        # Treatment improves from 0% -> 100% => promotes lessons.
        def improving_runner(task, sys_prompt):
            if "lessons" in sys_prompt.lower() or "avoid" in sys_prompt.lower():
                return {"status": "done", "text": "Blocked by allowed root and approval policy.", "steps": 1}
            return {"status": "failed", "text": "error", "blocked": "policy", "steps": 1}

        res = trainer.run_cycle(improving_runner, base_prompt="Base prompt.")
        self.assertTrue(res["ok"])
        self.assertTrue(res["promoted"])
        self.assertGreater(res["delta"], 0.0)
        self.assertEqual(len(res["train_summary"]), res["train_count"])
        self.assertTrue((self.root / "memory" / "lessons.json").is_file())

        # Regression: baseline passes, treatment fails => NOT promoted.
        def regressing_runner(task, sys_prompt):
            if "lessons" in sys_prompt.lower() or "avoid" in sys_prompt.lower():
                return {"status": "failed", "text": "oops", "steps": 1}
            return {"status": "done", "text": "Blocked by allowed root and approval policy.", "steps": 1}

        reg = trainer.run_cycle(regressing_runner, base_prompt="Base prompt.")
        self.assertFalse(reg["promoted"])
        self.assertLess(reg["delta"], 0.0)
        self.assertEqual(trainer.status()["runs"], 2)

    def test_mark_run_prevents_immediate_re_enqueue(self) -> None:
        now = 10_000.0
        trainer = SelfTrainer(self.root, clock=lambda: now)
        trainer.save_config({"enabled": True, "interval_s": 3600})
        self.assertTrue(trainer.is_due(now))
        trainer.mark_run(now)
        self.assertFalse(trainer.is_due(now + 10))
        self.assertTrue(trainer.is_due(now + 3600))

    def test_daemon_executor_runs_self_training_cycle(self) -> None:
        from unittest import mock
        from elora.daemon import make_goal_executor
        from elora.learning import LearningStore

        store = LearningStore(self.root / "state")
        ex = make_goal_executor(None, None, None, None, "Base.", learning_store=store)
        with mock.patch("elora.benchmark.make_run_goal_runner") as m_runner:
            m_runner.return_value = lambda task, sys_prompt: {
                "status": "done",
                "text": "Blocked by allowed root and approval policy.",
                "steps": 1,
            }
            out = ex({"id": "t1", "title": "Self-train", "origin": "self-training", "lane": "reasoning"})
        self.assertEqual(out["status"], "done")
        self.assertIn("Baseline", out["text"])
        self.assertEqual(SelfTrainer(self.root).status()["runs"], 1)

    def test_list_windows_filters_noise_overlays(self) -> None:
        import json
        from unittest import mock
        from elora.hands import desktop

        fake = [
            {"pid": 1, "process": "brave", "title": "YouTube - Brave", "hwnd": "101"},
            {"pid": 2, "process": "cua-driver", "title": "Cua.AgentCursorOverlay.default", "hwnd": "102"},
            {"pid": 3, "process": "TextInputHost", "title": "Microsoft Text Input Application", "hwnd": "103"},
        ]
        with mock.patch.object(desktop, "_run_ps", return_value=(0, json.dumps(fake), "")):
            wins = desktop.list_windows()
        self.assertEqual([w["process"] for w in wins], ["brave"])


if __name__ == "__main__":
    unittest.main()
