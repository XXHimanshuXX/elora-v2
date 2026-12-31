"""Unit tests for Wave 1 backend: /api/pulse, /api/evolution, /api/voice/studio/stop, and _SPEAK_STATE."""

from __future__ import annotations

import http.client
import json
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from elora import server as server_mod
from elora import voice_studio
from elora.config import LaneTarget, Policy, ServerLimits
from elora.router import RequestPolicy, Router

UI_DIR = Path(__file__).resolve().parent.parent / "ui"


def _make_fixture():
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    mem_dir = root / "memory"
    state_dir = root / "state"
    mem_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    persona = mem_dir / "persona.md"
    persona.write_text("You are ELORA.", encoding="utf-8")
    profile = mem_dir / "profile.md"
    profile.write_text("Concise.", encoding="utf-8")

    pol = Policy(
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
        lane_max_tokens={"fast": 512},
        ledger_max_bytes=4096,
        ledger_max_backups=1,
        server_limits=ServerLimits(
            max_body_bytes=4096,
            max_threads=8,
            max_sessions=3,
            session_idle_ttl_s=60,
            max_history_turns=2,
            max_history_bytes=256,
            read_timeout_s=5,
        ),
        temp_dir=root,
    )
    target = LaneTarget(
        provider="demo",
        base_url="https://demo.example.com/v1",
        key_env="DEMO_API_KEY",
        model="demo-model",
        timeout_s=5.0,
        enabled=True,
        billing_verified_at="2026-12-28",
        data_policy_reviewed=True,
        allowed_data_categories=("chat", "memory"),
        supports_tools=False,
        capabilities=("chat",),
    )
    router = Router({"fast": [target]}, pol, key_fn=lambda k: "sk-secret", http_fn=lambda r, t, g: None)
    rp = RequestPolicy(approved_providers=frozenset({"demo"}), allowed_data_categories=frozenset({"chat", "memory"}))
    srv, token = server_mod.create_server(
        router, pol, rp, persona_path=persona, profile_path=profile, ui_dir=UI_DIR, host="127.0.0.1", port=0
    )
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return td, root, mem_dir, state_dir, srv, token, port, thread


def _req(port: int, method: str, path: str, headers: dict[str, str], body: bytes | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for k, v in headers.items():
            conn.putheader(k, v)
        if body is not None:
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        resp = conn.getresponse()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
    finally:
        conn.close()


class SpeakStateTests(unittest.TestCase):
    def setUp(self) -> None:
        with voice_studio._SPEAK_STATE_LOCK:
            voice_studio._SPEAK_STATE.update({"speaking": False, "slug": "", "started_at": 0.0})

    def test_speak_state_tracks_playback_and_stop_does_not_block(self) -> None:
        if sys.platform != "win32":
            self.assertEqual(voice_studio.stop_speaking()["error_code"], "windows_only")
            return

        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "elora-core.wav"
            wav.write_bytes(b"RIFF" + b"\x00" * 64)
            started = threading.Event()
            release = threading.Event()
            purge_calls: list[tuple] = []

            def fake_playsound(sound, flags):
                if sound is None:
                    purge_calls.append((sound, flags))
                    release.set()
                    return
                started.set()
                release.wait(timeout=3.0)

            fake_winsound = types.SimpleNamespace(
                PlaySound=fake_playsound,
                SND_FILENAME=1,
                SND_NODEFAULT=2,
                SND_PURGE=64,
            )
            with mock.patch.dict(sys.modules, {"winsound": fake_winsound}):
                t = threading.Thread(target=voice_studio.play_wav, args=(wav,), kwargs={"slug": "elora-core"}, daemon=True)
                t.start()
                self.assertTrue(started.wait(timeout=2.0))

                st = voice_studio.get_speak_state()
                self.assertTrue(st["speaking"])
                self.assertEqual(st["slug"], "elora-core")
                self.assertGreater(st["started_at"], 0.0)
                # Copy check: mutating returned dict does not mutate internal state
                st["speaking"] = False
                self.assertTrue(voice_studio.get_speak_state()["speaking"])

                # stop_speaking must NOT block on _SPEAK_LOCK while PlaySound is active
                t0 = time.monotonic()
                res = voice_studio.stop_speaking()
                self.assertLess(time.monotonic() - t0, 1.0)
                self.assertTrue(res["ok"])
                self.assertEqual(purge_calls, [(None, 64)])
                self.assertFalse(voice_studio.get_speak_state()["speaking"])

                t.join(timeout=2.0)
                self.assertFalse(t.is_alive())
                self.assertFalse(voice_studio.get_speak_state()["speaking"])


class PulseAndEvolutionEndpointTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td, self.root, self.mem_dir, self.state_dir, self.srv, self.token, self.port, self.thread = _make_fixture()
        self.host = f"127.0.0.1:{self.port}"
        self.origin = f"http://127.0.0.1:{self.port}"

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=3.0)
        self.td.cleanup()

    def _headers(self, *, origin: bool = False) -> dict[str, str]:
        h = {"Host": self.host, "X-Elora-Client": "ui", "X-Elora-Token": self.token}
        if origin:
            h["Origin"] = self.origin
        return h

    def test_auth_and_methods(self) -> None:
        for route in ("/api/pulse", "/api/evolution"):
            s, _, _ = _req(self.port, "GET", route, {"Host": self.host})
            self.assertEqual(s, 403, route)
            s2, rh2, _ = _req(self.port, "POST", route, self._headers(origin=True), b"{}")
            self.assertEqual(s2, 405, route)
            self.assertEqual(rh2.get("allow"), "GET")

        s3, _, _ = _req(self.port, "POST", "/api/voice/studio/stop", {"Host": self.host}, b"{}")
        self.assertEqual(s3, 403)
        s4, rh4, _ = _req(self.port, "GET", "/api/voice/studio/stop", self._headers())
        self.assertEqual(s4, 405)
        self.assertEqual(rh4.get("allow"), "POST")

    def test_pulse_missing_and_corrupt_files_never_raise_and_no_subprocess(self) -> None:
        # Write corrupt JSON to ensure graceful fallback
        (self.state_dir / "status.json").write_text("{corrupt", encoding="utf-8")
        (self.state_dir / "approvals.json").write_text("not-json", encoding="utf-8")
        (self.state_dir / "wake.json").write_text("[]", encoding="utf-8")
        (self.state_dir / "goals.json").write_text("{bad", encoding="utf-8")

        with mock.patch.object(subprocess, "run", side_effect=AssertionError("subprocess forbidden")), \
             mock.patch.object(subprocess, "Popen", side_effect=AssertionError("Popen forbidden")):
            s, rh, body = _req(self.port, "GET", "/api/pulse", self._headers())
        self.assertEqual(s, 200)
        self.assertEqual(rh.get("content-security-policy"), server_mod.CSP_HEADER)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertFalse(data["daemon"]["alive"])
        self.assertEqual(data["daemon"]["queue"], {"queued": 0, "running": 0, "done": 0, "failed": 0})
        self.assertEqual(data["daemon"]["env"], {"ram_free_mb": 0.0, "ram_total_mb": 0.0, "c_free_gb": 0.0})
        self.assertFalse(data["wake"]["alive"])
        self.assertEqual(data["approvals_pending"], 0)
        self.assertEqual(data["last_reflection"], "")
        self.assertIsNone(data["last_event"])

    def test_pulse_schema_redaction_and_cache(self) -> None:
        now = int(time.time())
        (self.state_dir / "status.json").write_text(
            json.dumps(
                {
                    "pid": 7036,
                    "updated_ts": now,
                    "cycles": 120,
                    "last_outcome": "idle",
                    "queue": {"queued": 1, "running": 2, "done": 3, "failed": 4},
                    "perception": {
                        "env": {"ram_free_mb": 231.9, "ram_total_mb": 8064.2, "c_free_gb": 35.5},
                        "findings": [{"key": "low-ram", "message": "Free RAM 232 MB"}],
                    },
                    "heal": {"healthy": True, "problems": []},
                }
            ),
            encoding="utf-8",
        )
        (self.state_dir / "wake.json").write_text(
            json.dumps({"updated_ts": now, "listening": True, "device": "Mic", "last_heard": "hey elora"}),
            encoding="utf-8",
        )
        (self.state_dir / "approvals.json").write_text(
            json.dumps({"version": 1, "items": [{"id": "a1", "status": "pending"}, {"id": "a2", "status": "approved"}]}),
            encoding="utf-8",
        )
        (self.state_dir / "training_runs.jsonl").write_text(
            json.dumps({"ts": now - 10, "baseline_rate": 0.333, "treatment_rate": 0.667, "delta": 0.334, "promoted": True}) + "\n",
            encoding="utf-8",
        )
        (self.mem_dir / "reflections.md").write_text(
            "# Notes\nFirst line\nLast reflection sk-1234567890abcdef1234\n\n",
            encoding="utf-8",
        )
        fake_studio = {
            "active": "elora-core",
            "profiles": [{"slug": "elora-core", "name": "ELORA Core", "engine": "edge-tts"}],
            "autonomy": {"enabled": True},
        }
        with mock.patch.object(voice_studio, "get_studio_state", return_value=fake_studio) as m_studio, \
             mock.patch.object(voice_studio, "get_speak_state", return_value={"speaking": True, "slug": "elora-core", "started_at": float(now)}), \
             mock.patch.object(subprocess, "run", side_effect=AssertionError("subprocess forbidden")):
            s1, _, b1 = _req(self.port, "GET", "/api/pulse", self._headers())
            s2, _, b2 = _req(self.port, "GET", "/api/pulse", self._headers())
        self.assertEqual(s1, 200)
        self.assertEqual(s2, 200)
        # 2s TTL/mtime cache means studio state was fetched only once across both back-to-back calls
        self.assertEqual(m_studio.call_count, 1)

        d = json.loads(b1.decode("utf-8"))
        self.assertTrue(d["daemon"]["alive"])
        self.assertEqual(d["daemon"]["pid"], 7036)
        self.assertEqual(d["daemon"]["cycles"], 120)
        self.assertEqual(d["daemon"]["queue"], {"queued": 1, "running": 2, "done": 3, "failed": 4})
        self.assertEqual(d["daemon"]["env"]["ram_free_mb"], 231.9)
        self.assertEqual(d["daemon"]["findings"][0]["key"], "low-ram")
        self.assertTrue(d["wake"]["alive"])
        self.assertTrue(d["wake"]["listening"])
        self.assertEqual(d["wake"]["last_heard"], "hey elora")
        self.assertEqual(d["training"]["runs"], 1)
        self.assertEqual(d["training"]["promoted_runs"], 1)
        self.assertEqual(d["training"]["latest"]["delta"], 0.334)
        self.assertEqual(d["voice"]["active_slug"], "elora-core")
        self.assertEqual(d["voice"]["active_name"], "ELORA Core")
        self.assertEqual(d["voice"]["engine"], "edge-tts")
        self.assertTrue(d["voice"]["auto_enabled"])
        self.assertTrue(d["voice"]["speaking"])
        self.assertEqual(d["voice"]["speaking_slug"], "elora-core")
        self.assertEqual(d["approvals_pending"], 1)
        self.assertNotIn("sk-1234567890abcdef1234", d["last_reflection"])
        self.assertIn("Last reflection", d["last_reflection"])
        self.assertEqual(json.loads(b2.decode("utf-8"))["daemon"]["pid"], 7036)

    def test_pulse_carries_forward_valid_env_on_transient_drop(self) -> None:
        now = int(time.time())
        status_path = self.state_dir / "status.json"
        # Prime cache with valid non-zero env
        status_path.write_text(
            json.dumps(
                {
                    "pid": 7036,
                    "updated_ts": now,
                    "cycles": 100,
                    "perception": {"env": {"ram_free_mb": 448.2, "ram_total_mb": 8064.2, "c_free_gb": 35.5}},
                }
            ),
            encoding="utf-8",
        )
        s1, _, b1 = _req(self.port, "GET", "/api/pulse", self._headers())
        self.assertEqual(s1, 200)
        self.assertEqual(json.loads(b1.decode("utf-8"))["daemon"]["env"]["ram_total_mb"], 8064.2)

        # Simulate mid-cycle status.json missing perception.env (change size/content so mtime/sig busts cache)
        status_path.write_text(
            json.dumps({"pid": 7036, "updated_ts": now + 1, "cycles": 101, "last_outcome": "idle"}),
            encoding="utf-8",
        )
        s2, _, b2 = _req(self.port, "GET", "/api/pulse", self._headers())
        self.assertEqual(s2, 200)
        env2 = json.loads(b2.decode("utf-8"))["daemon"]["env"]
        self.assertEqual(env2, {"ram_free_mb": 448.2, "ram_total_mb": 8064.2, "c_free_gb": 35.5})

        # Cold cache with status.json missing env falls back to perception.jsonl
        self.srv._pulse_cache = None
        (self.state_dir / "perception.jsonl").write_text(
            json.dumps({"ts": now, "env": {"ram_free_mb": 312.5, "ram_total_mb": 8064.2, "c_free_gb": 34.9}}) + "\n",
            encoding="utf-8",
        )
        s3, _, b3 = _req(self.port, "GET", "/api/pulse", self._headers())
        self.assertEqual(s3, 200)
        env3 = json.loads(b3.decode("utf-8"))["daemon"]["env"]
        self.assertEqual(env3, {"ram_free_mb": 312.5, "ram_total_mb": 8064.2, "c_free_gb": 34.9})

    def test_voice_studio_stop_endpoint(self) -> None:
        with mock.patch.object(voice_studio, "stop_speaking", return_value={"ok": True, "stopped": True}) as m_stop:
            s, _, body = _req(self.port, "POST", "/api/voice/studio/stop", self._headers(origin=True), b"{}")
        self.assertEqual(s, 200)
        self.assertEqual(json.loads(body.decode("utf-8")), {"ok": True, "stopped": True})
        m_stop.assert_called_once()

    def test_evolution_empty_and_honest_training_gate(self) -> None:
        # Empty state => zero fake points
        s, _, body = _req(self.port, "GET", "/api/evolution", self._headers())
        self.assertEqual(s, 200)
        d = json.loads(body.decode("utf-8"))
        self.assertTrue(d["ok"])
        self.assertEqual(d["episodes"]["totals"], {"total": 0, "done": 0, "failed": 0, "other": 0})
        self.assertEqual(d["episodes"]["buckets"], [])
        self.assertEqual(d["ledger"]["routes"], [])
        self.assertEqual(d["ledger"]["latency_points"], [])
        self.assertEqual(d["perception"]["ram_series"], [])
        self.assertEqual(d["training"]["runs"], 0)
        self.assertEqual(d["training"]["series"], [])

        # 1 training row => latest delta present, series MUST be empty
        (self.state_dir / "training_runs.jsonl").write_text(
            json.dumps({"ts": 100, "baseline_rate": 0.33, "treatment_rate": 0.67, "delta": 0.34, "promoted": True}) + "\n",
            encoding="utf-8",
        )
        s1, _, b1 = _req(self.port, "GET", "/api/evolution", self._headers())
        self.assertEqual(s1, 200)
        d1 = json.loads(b1.decode("utf-8"))
        self.assertEqual(d1["training"]["runs"], 1)
        self.assertEqual(d1["training"]["promoted_runs"], 1)
        self.assertEqual(d1["training"]["series"], [])
        self.assertEqual(d1["training"]["latest"]["delta"], 0.34)

    def test_evolution_bounded_tails_and_series_at_three_runs(self) -> None:
        now = 1_798_700_000
        # 250 episodes -> must bound to <= 200
        ep_lines = [
            json.dumps({"ts": now + i * 60, "origin": "low-ram" if i % 2 == 0 else "chat:coding", "status": "done" if i % 3 else "failed"})
            for i in range(250)
        ]
        (self.state_dir / "episodes.jsonl").write_text("\n".join(ep_lines) + "\n", encoding="utf-8")

        led_lines = [
            json.dumps({"ts": "2026-12-31T10:00:00+00:00", "provider": "amd", "model": "Qwen", "outcome": "ok" if i % 2 == 0 else "timeout", "latency_ms": 1000 + i})
            for i in range(240)
        ]
        (self.mem_dir / "ledger.jsonl").write_text("\n".join(led_lines) + "\n", encoding="utf-8")

        perc_lines = [
            json.dumps({"ts": now + i, "env": {"ram_free_mb": 200.0 + (i % 50), "ram_total_mb": 8064.2, "c_free_gb": 35.5}})
            for i in range(230)
        ]
        (self.state_dir / "perception.jsonl").write_text("\n".join(perc_lines) + "\n", encoding="utf-8")

        # 3 training runs -> unlocks series
        tr_lines = [
            json.dumps({"ts": now + i * 100, "baseline_rate": 0.3, "treatment_rate": 0.5 + i * 0.1, "delta": round(0.2 + i * 0.1, 2), "promoted": True})
            for i in range(3)
        ]
        (self.state_dir / "training_runs.jsonl").write_text("\n".join(tr_lines) + "\n", encoding="utf-8")

        s, _, body = _req(self.port, "GET", "/api/evolution?limit=999", self._headers())
        self.assertEqual(s, 200)
        d = json.loads(body.decode("utf-8"))
        self.assertEqual(d["limit"], 200)
        self.assertEqual(d["episodes"]["totals"]["total"], 200)
        self.assertGreaterEqual(len(d["episodes"]["buckets"]), 1)
        self.assertEqual(d["ledger"]["totals"]["total"], 200)
        self.assertEqual(d["ledger"]["routes"][0]["route"], "amd:Qwen")
        self.assertEqual(d["ledger"]["routes"][0]["ok_rate"], 0.5)
        self.assertLessEqual(len(d["ledger"]["latency_points"]), 60)
        self.assertEqual(d["perception"]["count"], 200)
        self.assertEqual(len(d["perception"]["ram_series"]), 200)
        self.assertEqual(d["training"]["runs"], 3)
        self.assertEqual(len(d["training"]["series"]), 3)


if __name__ == "__main__":
    unittest.main()
