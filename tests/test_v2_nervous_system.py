"""Slice 1 unit & HTTP contract tests for ELORA Nervous System (presence, loop hooks, /api/v2/*)."""

from __future__ import annotations

import http.client
import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from elora import authority as auth_mod
from elora import voice_studio
from elora.config import LaneTarget, Policy, ServerLimits
from elora.events import is_daemon_paused
from elora.hands.registry import HandRegistry
from elora.loop import run_goal
from elora.presence import (
    PRESENCE_PRIORITY,
    DesktopGate,
    EventBus,
    PresenceMachine,
    build_authority_snapshot,
    reduce_presence,
    telemetry_interval_s,
)
from elora.router import RequestPolicy, Router
from elora.server import CSP_HEADER, create_server

EXPECTED_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self' blob:; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
UI_DIR = Path(__file__).resolve().parent.parent / "ui"


class _FakeResp:
    def __init__(self, payload: bytes, status: int = 200):
        self._buf = io.BytesIO(payload)
        self.status = status
        self.headers = {"Content-Type": "application/json"}

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _make_policy(td: Path) -> Policy:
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
        lane_max_tokens={"fast": 512, "coding": 512, "reasoning": 512, "vision": 512},
        ledger_max_bytes=4096,
        ledger_max_backups=1,
        server_limits=ServerLimits(
            max_body_bytes=4096,
            max_threads=8,
            max_sessions=4,
            session_idle_ttl_s=60,
            max_history_turns=2,
            max_history_bytes=256,
            read_timeout_s=5,
        ),
        temp_dir=td,
    )


def _target() -> LaneTarget:
    return LaneTarget(
        provider="demo",
        base_url="https://demo.example.com/v1",
        key_env="DEMO_API_KEY",
        model="demo-model",
        timeout_s=5.0,
        enabled=True,
        billing_verified_at="2026-12-28",
        data_policy_reviewed=True,
        allowed_data_categories=("chat", "memory"),
        supports_tools=True,
        capabilities=("chat", "tools"),
    )


class PresenceUnitTests(unittest.TestCase):
    def test_nine_states_priority_and_no_offline_backend_state(self) -> None:
        self.assertEqual(len(PRESENCE_PRIORITY), 9)
        self.assertNotIn("offline", PRESENCE_PRIORITY)

        # Every higher-priority flag wins over all lower flags.
        cases = [
            ({"halted": True, "findings": [{"key": "low-ram"}], "speaking": True}, "halted"),
            ({"findings": [{"key": "low-ram"}], "healing": True, "listening": True}, "alert"),
            ({"heal_healthy": False, "listening": True}, "alert"),
            ({"healing": True, "listening": True}, "healing"),
            ({"listening": True, "speaking": True}, "listening"),
            ({"speaking": True, "acting_count": 1}, "speaking"),
            ({"acting_count": 1, "thinking_count": 1}, "acting"),
            ({"thinking_count": 1, "training": True}, "thinking"),
            ({"training": True}, "training"),
            ({}, "standby"),
        ]
        for sigs, expect in cases:
            st, _reason, _prio = reduce_presence(sigs)
            self.assertEqual(st, expect, f"signals={sigs}")

    def test_since_ts_stable_until_state_changes(self) -> None:
        now = [1000.0]
        pm = PresenceMachine(clock=lambda: now[0])
        s1, tr1 = pm.update({}, now_ts=1000.0)
        self.assertIsNone(tr1)
        self.assertEqual(s1["since_ts"], 1000.0)

        now[0] = 1015.0
        s2, tr2 = pm.update({}, now_ts=1015.0)
        self.assertIsNone(tr2)
        self.assertEqual(s2["since_ts"], 1000.0)
        self.assertEqual(s2["transitions"], 0)

        s3, tr3 = pm.update({"thinking_count": 1, "thinking_stage": "plan"}, now_ts=1020.0)
        self.assertIsNotNone(tr3)
        self.assertEqual(tr3["from"], "standby")
        self.assertEqual(tr3["to"], "thinking")
        self.assertEqual(s3["since_ts"], 1020.0)
        self.assertEqual(s3["transitions"], 1)

    def test_authority_and_desktop_gate_stay_separate(self) -> None:
        gate = DesktopGate(clock=lambda: 50.0)
        gate.arm(by="owner")
        snap = build_authority_snapshot({"granted": False, "unrestricted": True}, gate)
        self.assertFalse(snap["owner_granted"])
        self.assertFalse(snap["unrestricted"])
        self.assertTrue(snap["desktop_armed"])

        snap2 = build_authority_snapshot({"granted": True, "unrestricted": True, "scopes": ["desktop"]}, gate)
        self.assertTrue(snap2["owner_granted"])
        self.assertTrue(snap2["unrestricted"])
        self.assertTrue(snap2["desktop_armed"])

    def test_adaptive_telemetry_intervals(self) -> None:
        self.assertEqual(telemetry_interval_s("standby", desktop_armed=False), 5.0)
        self.assertEqual(telemetry_interval_s("thinking", desktop_armed=False), 1.5)
        self.assertEqual(telemetry_interval_s("standby", desktop_armed=True), 0.5)
        self.assertLess(telemetry_interval_s("standby", desktop_armed=True), telemetry_interval_s("thinking"))
        self.assertLess(telemetry_interval_s("thinking"), telemetry_interval_s("standby"))

    def test_event_bus_redacts_resumes_and_reports_gaps(self) -> None:
        bus = EventBus(max_events=20, boot_id="bootA", clock=lambda: 100.0)
        ev1 = bus.publish("loop", "stage.intent", payload={"note": "key=" + "sk-" + "1234567890abcdefghij"})
        ev2 = bus.publish("desktop", "stage.execute", payload={"tool": "files.read", "ok": True})
        self.assertNotIn("sk-123456", json.dumps(ev1))
        self.assertEqual(set(ev1.keys()), {"id", "ts", "organ", "type", "severity", "correlation_id", "payload", "ttl_s"})

        resumed, gap = bus.read_since(ev1["id"])
        self.assertIsNone(gap)
        self.assertEqual([e["id"] for e in resumed], [ev2["id"]])

        _, boot_gap = bus.read_since("otherBoot:1")
        self.assertIsNotNone(boot_gap)
        self.assertEqual(boot_gap["type"], "gap")

        # Overflow bounded ring buffer.
        for i in range(40):
            bus.publish("system", "tick", payload={"i": i})
        self.assertEqual(bus.ring_len, 20)
        _, ev_gap = bus.read_since(ev1["id"])
        self.assertIsNotNone(ev_gap)
        self.assertEqual(ev_gap["payload"]["reason"], "evicted")


class LoopStageHookTests(unittest.TestCase):
    def test_emits_intent_plan_validate_execute_verify_judge_in_order(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            policy = _make_policy(Path(td))
            calls = [0]
            from elora.hands.registry import build_default_registry

            reg = build_default_registry()
            calls[0] = 0

            def fake_http(req, timeout_s, target):
                calls[0] += 1
                if calls[0] == 1:
                    msg = {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {"id": "tc1", "type": "function", "function": {"name": "system.observe", "arguments": '{"name":"ram"}'}}
                        ],
                    }
                else:
                    msg = {"role": "assistant", "content": "ram ok"}
                return _FakeResp(json.dumps({"model": "demo-model", "choices": [{"message": msg}]}).encode("utf-8"))

            router = Router({"coding": [_target()]}, policy, key_fn=lambda _: "demo", http_fn=fake_http)
            rp = RequestPolicy(frozenset({"demo"}), frozenset({"chat", "memory"}))
            seen: list[dict] = []
            with mock.patch.object(reg, "execute", return_value={"ok": True, "status": "ok", "action_id": "a1", "data": {"free_mb": 512}}):
                out = run_goal(
                    "check ram once",
                    router,
                    reg,
                    policy,
                    rp,
                    ["system"],
                    "sys",
                    lane="coding",
                    event_hook=seen.append,
                )
            self.assertEqual(out["status"], "done")
            stages = [e["stage"] for e in seen]
            self.assertEqual(stages, ["intent", "plan", "validate", "execute", "verify", "plan", "judge"])
            exec_ev = next(e for e in seen if e["stage"] == "execute")
            self.assertEqual(exec_ev["tool"], "system.observe")
            self.assertTrue(exec_ev["ok"])
            self.assertIsInstance(exec_ev["duration_ms"], int)

    def test_halt_check_aborts_loop_immediately(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            policy = _make_policy(Path(td))
            router = Router({"coding": [_target()]}, policy, key_fn=lambda _: "demo", http_fn=lambda *a: None)
            rp = RequestPolicy(frozenset({"demo"}), frozenset({"chat", "memory"}))
            reg = HandRegistry()
            seen: list[dict] = []
            out = run_goal("never run", router, reg, policy, rp, [], "sys", event_hook=seen.append, halt_check=lambda: True)
            self.assertEqual(out["status"], "halted")
            self.assertEqual(out["blocked"], "halted_by_owner")
            self.assertEqual([e["stage"] for e in seen], ["intent", "judge"])


class V2ServerContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "state").mkdir(parents=True, exist_ok=True)
        (self.root / "memory").mkdir(parents=True, exist_ok=True)
        self.persona = self.root / "memory" / "persona.md"
        self.persona.write_text("ELORA", encoding="utf-8")
        self.policy = _make_policy(self.root)
        self.router = Router({"fast": [_target()]}, self.policy, key_fn=lambda _: "demo", http_fn=lambda *a: None)
        self.rp = RequestPolicy(frozenset({"demo"}), frozenset({"chat", "memory"}))
        self.server, self.token = create_server(
            self.router, self.policy, self.rp, self.persona, ui_dir=UI_DIR, host="127.0.0.1", port=0
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._tmp.cleanup()

    def _req(self, method: str, path: str, *, headers: dict[str, str] | None = None, body: bytes | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, dict(resp.getheaders()), data
        finally:
            conn.close()

    def _auth_headers(self, *, origin: bool = False) -> dict[str, str]:
        h = {"X-Elora-Client": "ui", "X-Elora-Token": self.token}
        if origin:
            h["Origin"] = f"http://127.0.0.1:{self.port}"
            h["Content-Type"] = "application/json"
        return h

    def test_csp_unchanged_and_auth_enforced_on_all_v2_routes(self) -> None:
        self.assertEqual(CSP_HEADER, EXPECTED_CSP)

        # Missing auth -> 403 on all v2 routes
        for method, path, body in (
            ("GET", "/api/v2/snapshot", None),
            ("GET", "/api/v2/stream?max_events=1", None),
            ("POST", "/api/v2/halt", b"{}"),
        ):
            code, hdrs, _ = self._req(method, path, body=body)
            self.assertEqual(code, 403, f"{method} {path}")
            self.assertEqual(hdrs.get("Content-Security-Policy"), EXPECTED_CSP)

        # Bad Host -> 403
        bad_host = self._auth_headers(origin=False)
        bad_host["Host"] = "evil.example.com"
        self.assertEqual(self._req("GET", "/api/v2/snapshot", headers=bad_host)[0], 403)

        # Bad Origin on POST /api/v2/halt -> 403
        bad_origin = self._auth_headers(origin=True)
        bad_origin["Origin"] = "http://evil.example.com"
        self.assertEqual(self._req("POST", "/api/v2/halt", headers=bad_origin, body=b"{}")[0], 403)

        # Token in query string explicitly forbidden on stream
        code, _, raw = self._req("GET", f"/api/v2/stream?token={self.token}", headers=self._auth_headers())
        self.assertEqual(code, 403)
        self.assertEqual(json.loads(raw)["error_code"], "token_in_url_forbidden")

        # Wrong HTTP verbs -> 405
        self.assertEqual(self._req("POST", "/api/v2/snapshot", headers=self._auth_headers(origin=True), body=b"{}")[0], 405)
        self.assertEqual(self._req("POST", "/api/v2/stream", headers=self._auth_headers(origin=True), body=b"{}")[0], 405)
        self.assertEqual(self._req("GET", "/api/v2/halt", headers=self._auth_headers())[0], 405)

    def test_snapshot_stale_flags_no_heavy_probes_and_fast(self) -> None:
        with mock.patch("elora.server.collect_observatory", side_effect=AssertionError("must not call observatory")), \
             mock.patch("elora.server.DefenseAudit", side_effect=AssertionError("must not call defense")), \
             mock.patch.dict("os.environ", {"ELORA_STATE_DIR": str(self.root / "state"), "ELORA_AUTHORITY_PATH": str(self.root / "state" / "authority.json")}):
            t0 = time.monotonic()
            code, hdrs, raw = self._req("GET", "/api/v2/snapshot", headers=self._auth_headers())
            elapsed_ms = (time.monotonic() - t0) * 1000.0
        self.assertEqual(code, 200)
        self.assertLess(elapsed_ms, 300.0)
        self.assertEqual(hdrs.get("Content-Security-Policy"), EXPECTED_CSP)
        d = json.loads(raw)
        self.assertEqual(d["schema_version"], "elora.v2.snapshot")
        self.assertIn(d["presence"]["state"], PRESENCE_PRIORITY)
        self.assertTrue(d["host"]["stale"])
        self.assertIsNone(d["host"]["ram_free_mb"])
        self.assertTrue(d["daemon"]["stale"])
        self.assertFalse(d["authority"]["owner_granted"])
        self.assertFalse(d["authority"]["desktop_armed"])

    def test_stream_emits_valid_event_and_resumes_cursor(self) -> None:
        code, _, raw = self._req("GET", "/api/v2/stream?max_events=1&max_seconds=2", headers=self._auth_headers())
        self.assertEqual(code, 200)
        lines = [json.loads(ln) for ln in raw.decode("utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1)
        first = lines[0]
        self.assertEqual(first["type"], "heartbeat")
        self.assertEqual(set(first.keys()), {"id", "ts", "organ", "type", "severity", "correlation_id", "payload", "ttl_s"})

        # Publish a new event and resume from first["id"]
        ev = self.server.event_bus.publish("loop", "stage.intent", payload={"lane": "fast"})
        hdrs = self._auth_headers()
        hdrs["Last-Event-ID"] = first["id"]
        code2, _, raw2 = self._req("GET", "/api/v2/stream?max_events=1&max_seconds=2", headers=hdrs)
        self.assertEqual(code2, 200)
        resumed = [json.loads(ln) for ln in raw2.decode("utf-8").splitlines() if ln.strip()]
        self.assertEqual(resumed[0]["id"], ev["id"])

        # Unknown boot cursor -> explicit gap event
        hdrs_gap = self._auth_headers()
        hdrs_gap["Last-Event-ID"] = "oldboot:9"
        code3, _, raw3 = self._req("GET", "/api/v2/stream?max_events=1&max_seconds=2", headers=hdrs_gap)
        self.assertEqual(code3, 200)
        gap_ev = json.loads(raw3.decode("utf-8").splitlines()[0])
        self.assertEqual(gap_ev["type"], "gap")

    def test_stream_flushes_immediate_heartbeat_even_at_head_cursor(self) -> None:
        head_cursor = self.server.event_bus.cursor()
        hdrs = self._auth_headers()
        hdrs["Last-Event-ID"] = head_cursor
        t0 = time.monotonic()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=6)
        try:
            conn.request("GET", "/api/v2/stream?max_events=2&max_seconds=4.5", headers=hdrs)
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.getheader("X-Accel-Buffering"), "no")
            first_line = resp.fp.readline().decode("utf-8").strip()
            first_ms = (time.monotonic() - t0) * 1000.0
            self.assertLess(first_ms, 500.0)
            first_ev = json.loads(first_line)
            self.assertEqual(first_ev["type"], "heartbeat")
            second_line = resp.fp.readline().decode("utf-8").strip()
            second_ev = json.loads(second_line)
            self.assertEqual(second_ev["type"], "heartbeat")
        finally:
            conn.close()

    def test_halt_is_fast_idempotent_stops_voice_disarms_and_keeps_server_alive(self) -> None:
        state_dir = self.root / "state"
        self.server.desktop_gate.arm(by="owner")
        with mock.patch.dict("os.environ", {"ELORA_STATE_DIR": str(state_dir), "ELORA_AUTHORITY_PATH": str(state_dir / "authority.json")}), \
             mock.patch.object(voice_studio, "get_speak_state", return_value={"speaking": True, "slug": "elora-core", "started_at": 1.0}), \
             mock.patch.object(voice_studio, "stop_speaking", return_value={"ok": True}) as m_stop:
            t0 = time.monotonic()
            c1, _, r1 = self._req("POST", "/api/v2/halt", headers=self._auth_headers(origin=True), body=json.dumps({"reason": "test stop"}).encode("utf-8"))
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            c2, _, r2 = self._req("POST", "/api/v2/halt", headers=self._auth_headers(origin=True), body=b"{}")

        self.assertEqual(c1, 200)
        self.assertEqual(c2, 200)
        self.assertLess(elapsed_ms, 500.0)
        d1, d2 = json.loads(r1), json.loads(r2)
        self.assertTrue(d1["halted"])
        self.assertFalse(d1["already_halted"])
        self.assertTrue(d1["voice_stopped"])
        self.assertTrue(d1["daemon_paused"])
        self.assertFalse(d1["desktop_armed"])
        self.assertTrue(d2["already_halted"])
        m_stop.assert_called()
        self.assertTrue(is_daemon_paused(state_dir))

        # Exactly one line logged to actions.jsonl (idempotent).
        actions_lines = (state_dir / "actions.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(actions_lines), 1)
        self.assertEqual(json.loads(actions_lines[0])["capability"], "system.halt")

        # Server still alive, /api/action blocked with 403 halted, snapshot shows halted.
        self.assertEqual(
            self._req("POST", "/api/action", headers=self._auth_headers(origin=True), body=json.dumps({"kind": "desktop.click", "armed": True}).encode("utf-8"))[0],
            403,
        )
        c_snap, _, r_snap = self._req("GET", "/api/v2/snapshot", headers=self._auth_headers())
        self.assertEqual(c_snap, 200)
        self.assertEqual(json.loads(r_snap)["presence"]["state"], "halted")


if __name__ == "__main__":
    unittest.main()
