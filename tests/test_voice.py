"""Tests for the voice module (GOD Goal slice 9 / LISTEN & TALK)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from elora import voice


class VoiceTests(unittest.TestCase):
    def test_empty_text_speak_is_rejected(self) -> None:
        res = voice.speak("   ")
        self.assertFalse(res["ok"])
        self.assertIn("empty", res["error"].lower())

    def test_speak_on_this_machine_succeeds(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows SAPI only")
        res = voice.speak("hello from elora test", wait=True)
        self.assertTrue(res["ok"], res.get("error"))
        self.assertEqual(res["spoken"], "hello from elora test")

    def test_list_voices_non_empty_on_windows(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows SAPI only")
        voices = voice.list_voices()
        self.assertGreater(len(voices), 0)
        self.assertTrue(any("David" in v or "Zira" in v or "Mark" in v for v in voices), voices)

    def test_status_reports_tts(self) -> None:
        st = voice.status()
        self.assertEqual(st["platform"], sys.platform)
        if sys.platform == "win32":
            self.assertTrue(st["tts"])
            self.assertGreater(len(st["voices"]), 0)

    def test_listen_returns_structure(self) -> None:
        # No mic speech expected in tests; must return a structured dict, not raise.
        res = voice.listen(timeout_s=0.6)
        self.assertIsInstance(res, dict)
        self.assertIn("heard", res)
        self.assertIn("ok", res)

    def test_speak_unknown_voice_falls_back_to_default(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows SAPI only")
        res = voice.speak("hello", voice_name="NoSuchVoiceXYZ", wait=True)
        self.assertTrue(res["ok"], res.get("error"))

    def test_list_input_devices_returns_list(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows SAPI only")
        devices = voice.list_input_devices()
        self.assertIsInstance(devices, list)
        # A machine with any audio input exposes at least one token.
        self.assertGreater(len(devices), 0, devices)

    def test_listen_accepts_device_substring(self) -> None:
        res = voice.listen(timeout_s=0.4, device="NoSuchDeviceXYZ")
        self.assertIsInstance(res, dict)
        self.assertIn("heard", res)


class VoiceDeviceSettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.settings = Path(self._td.name) / "state" / "voice.json"
        self.fake_devices = ["Microphone Array (Realtek(R) Audio)", "Headset (Noise Buds X2 Hands-Free AG Audio)"]

    def test_default_preference_is_empty(self) -> None:
        self.assertEqual(voice.get_preferred_input_device(self.settings), "")

    def test_match_device_exact_substring_index_and_miss(self) -> None:
        devices = self.fake_devices
        self.assertEqual(voice.match_input_device(devices[1], devices), devices[1])
        self.assertEqual(voice.match_input_device("noise buds", devices), devices[1])
        self.assertEqual(voice.match_input_device("1", devices), devices[0])
        self.assertEqual(voice.match_input_device("2", devices), devices[1])
        self.assertEqual(voice.match_input_device("9", devices), "")
        self.assertEqual(voice.match_input_device("", devices), "")
        self.assertEqual(voice.match_input_device("not-a-mic", devices), "")

    def test_set_preferred_device_persists_and_resets(self) -> None:
        with mock.patch("elora.voice.list_input_devices", return_value=self.fake_devices):
            res = voice.set_preferred_input_device("noise buds", settings_path=self.settings)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["input_device"], self.fake_devices[1])
        self.assertEqual(voice.get_preferred_input_device(self.settings), self.fake_devices[1])
        saved = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(saved["input_device"], self.fake_devices[1])

        with mock.patch("elora.voice.list_input_devices", return_value=self.fake_devices):
            res2 = voice.set_preferred_input_device("default", settings_path=self.settings)
        self.assertTrue(res2["ok"], res2)
        self.assertEqual(res2["input_device"], "")
        self.assertEqual(voice.get_preferred_input_device(self.settings), "")

    def test_set_preferred_device_rejects_unknown_name(self) -> None:
        with mock.patch("elora.voice.list_input_devices", return_value=self.fake_devices):
            res = voice.set_preferred_input_device("No Such Mic", settings_path=self.settings)
        self.assertFalse(res["ok"])
        self.assertIn("not found", res["error"])
        self.assertEqual(res["available"], self.fake_devices)
        self.assertFalse(self.settings.exists())

    @unittest.skipUnless(sys.platform == "win32", "Windows SAPI only")
    def test_listen_uses_saved_device(self) -> None:
        with mock.patch("elora.voice.list_input_devices", return_value=self.fake_devices):
            voice.set_preferred_input_device("Headset", settings_path=self.settings)
        seen = {}

        def fake_listen_once(timeout_s, device=None):
            seen["device"] = device
            return {"heard": "hello elora", "device": device or "", "error": "", "error_code": ""}

        with mock.patch("elora.voice._listen_once", side_effect=fake_listen_once):
            res = voice.listen(timeout_s=1.0, settings_path=self.settings)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["heard"], "hello elora")
        self.assertEqual(seen["device"], self.fake_devices[1])

    @unittest.skipUnless(sys.platform == "win32", "Windows SAPI only")
    def test_listen_use_saved_false_uses_system_default(self) -> None:
        with mock.patch("elora.voice.list_input_devices", return_value=self.fake_devices):
            voice.set_preferred_input_device("Headset", settings_path=self.settings)
        seen = {}

        def fake_listen_once(timeout_s, device=None):
            seen["device"] = device
            return {"heard": "", "device": device or "", "error": "", "error_code": ""}

        with mock.patch("elora.voice._listen_once", side_effect=fake_listen_once):
            voice.listen(timeout_s=0.5, settings_path=self.settings, use_saved=False)
        self.assertIsNone(seen["device"])

    @unittest.skipUnless(sys.platform == "win32", "Windows SAPI only")
    def test_listen_reports_unknown_explicit_device(self) -> None:
        res = voice.listen(timeout_s=0.5, device="No Such Mic")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "device_not_found")
        self.assertEqual(res["heard"], "")

    def test_status_includes_input_devices_and_preference(self) -> None:
        with (
            mock.patch("elora.voice.list_voices", return_value=["Zira"]),
            mock.patch("elora.voice.list_input_devices", return_value=self.fake_devices),
            mock.patch("elora.voice.get_preferred_input_device", return_value=self.fake_devices[1]),
        ):
            st = voice.status()
        self.assertTrue(st["tts"])
        self.assertTrue(st["stt"])
        self.assertEqual(st["input_devices"], self.fake_devices)
        self.assertEqual(st["preferred_input_device"], self.fake_devices[1])


if __name__ == "__main__":
    unittest.main()
