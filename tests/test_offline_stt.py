"""Unit tests for ELORA 100% offline Vosk STT wrapper."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from elora import offline_stt


class OfflineSttTests(unittest.TestCase):
    def test_missing_file_returns_structured_error(self) -> None:
        res = offline_stt.transcribe_wav(Path("D:/does/not/exist/missing.wav"))
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "audio_not_found")

    def test_unavailable_when_model_missing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "a.wav"
            wav.write_bytes(b"RIFF" + b"\x00" * 100)
            with mock.patch.dict("os.environ", {"ELORA_VOSK_MODEL": str(Path(td) / "no-model")}):
                self.assertFalse(offline_stt.is_available())
                res = offline_stt.transcribe_wav(wav)
            self.assertFalse(res["ok"])
            self.assertEqual(res["error_code"], "vosk_unavailable")

    def test_transcribe_wav_mocked_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            model_dir = root / "vosk-model"
            (model_dir / "conf").mkdir(parents=True)
            src = root / "src.wav"
            src.write_bytes(b"RIFF" + b"\x00" * 100)

            def fake_run(cmd, **kwargs):
                if "ffmpeg" in str(cmd[0]).lower():
                    Path(cmd[-1]).write_bytes(b"RIFF" + b"\x00" * 200)
                    return subprocess.CompletedProcess(cmd, 0, "", "")
                return subprocess.CompletedProcess(cmd, 0, json.dumps({"text": "elora online"}), "")

            with mock.patch.dict("os.environ", {"ELORA_VOSK_MODEL": str(model_dir)}), \
                 mock.patch.object(offline_stt.importlib.util, "find_spec", return_value=object()), \
                 mock.patch.object(offline_stt.shutil, "which", return_value="ffmpeg"), \
                 mock.patch.object(offline_stt.subprocess, "run", side_effect=fake_run):
                self.assertTrue(offline_stt.is_available())
                res = offline_stt.transcribe_wav(src)
            self.assertTrue(res["ok"])
            self.assertEqual(res["engine"], "vosk")
            self.assertEqual(res["text"], "elora online")


if __name__ == "__main__":
    unittest.main()
