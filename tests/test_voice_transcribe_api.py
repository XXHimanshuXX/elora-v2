"""Tests for POST /api/voice/transcribe (offline Vosk STT endpoint)."""

from __future__ import annotations

import base64
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from elora import offline_stt
from elora.config import Policy, ServerLimits
from elora.router import RequestPolicy, Router
from elora.server import create_server


class VoiceTranscribeApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        ui_dir = Path(__file__).resolve().parent.parent / "ui"
        persona = root / "memory" / "persona.md"
        persona.parent.mkdir(parents=True)
        persona.write_text("ELORA", encoding="utf-8")
        policy = Policy(
            allowed_roots=[root],
            writable_roots=[root],
            archive_root=root / "archive",
            secret_roots=[root / "secrets"],
            blocked_secret_globs=["*.env"],
            cooldown_s=60,
            max_cooldown_s=600,
            request_deadline_s=5.0,
            max_loop_steps=4,
            max_tool_output_chars=2000,
            lane_max_tokens={"fast": 512, "coding": 512, "reasoning": 512, "vision": 512},
            ledger_max_bytes=4096,
            ledger_max_backups=1,
            server_limits=ServerLimits(
                max_body_bytes=4096,
                max_threads=4,
                max_sessions=2,
                session_idle_ttl_s=60,
                max_history_turns=2,
                max_history_bytes=256,
                read_timeout_s=5,
            ),
            temp_dir=root,
        )
        req_policy = RequestPolicy(
            approved_providers=frozenset({"demo"}),
            allowed_data_categories=frozenset({"chat", "memory"}),
        )
        router = Router({}, policy)
        self.httpd, self.token = create_server(
            router, policy, req_policy, persona, ui_dir=ui_dir, host="127.0.0.1", port=0
        )
        self.port = self.httpd.server_address[1]
        self.t = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.t.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self._tmp.cleanup()

    def _post(self, body: dict, *, with_auth: bool = True):
        headers = {"Content-Type": "application/json"}
        if with_auth:
            headers.update(
                {
                    "X-Elora-Client": "ui",
                    "X-Elora-Token": self.token,
                    "Origin": f"http://127.0.0.1:{self.port}",
                }
            )
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/voice/transcribe",
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def test_requires_auth_and_validates_payload(self) -> None:
        code, _ = self._post({"audio_b64": "AAAA"}, with_auth=False)
        self.assertEqual(code, 403)

        code, body = self._post({"audio_b64": "!!!not-base64!!!"})
        self.assertEqual(code, 400)
        self.assertEqual(body["error_code"], "invalid_base64")

        code, body = self._post({"audio_b64": base64.b64encode(b"tiny").decode("ascii")})
        self.assertEqual(code, 400)
        self.assertEqual(body["error_code"], "audio_too_short")

    def test_transcribe_happy_path_mocked(self) -> None:
        wav_b64 = base64.b64encode(b"RIFF" + b"\x00" * 120).decode("ascii")
        with mock.patch.object(
            offline_stt, "transcribe_wav", return_value={"ok": True, "engine": "vosk", "text": "hello elora"}
        ):
            code, body = self._post({"audio_b64": wav_b64, "ext": "wav"})
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["text"], "hello elora")


if __name__ == "__main__":
    unittest.main()
