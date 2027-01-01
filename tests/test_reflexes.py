"""Slice A tests: hysteresis-safe daemon reflexes, presets, watchdog, fault isolation, and /api/v2/reflexes."""

from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from elora import authority as auth_mod
from elora.config import Policy, ServerLimits
from elora.reflexes import ReflexEngine, in_quiet_hours
from elora.router import RequestPolicy, Router
from elora.server import create_server

EXPECTED_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self' blob:; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
UI_DIR = Path(__file__).resolve().parent.parent / "ui"


def _make_engine(
    td: Path,
    *,
    now: list[float] | None = None,
    ram: list[float] | None = None,
    procs: list[list[dict]] | None = None,
    events: list[dict] | None = None,
    windows: list[dict] | None = None,
    snap_calls: list[tuple] | None = None,
) -> ReflexEngine:
    clock_box = now if now is not None else [1_700_000_000.0]
    ram_box = ram if ram is not None else [700.0]
    procs_box = procs if procs is not None else [[]]
    ev_out = events if events is not None else []
    snaps = snap_calls if snap_calls is not None else []

    def _emit(organ, etype, severity="info", payload=None, ttl_s=60):
        ev_out.append({"organ": organ, "type": etype, "severity": severity, "payload": payload or {}, "ttl_s": ttl_s})

    return ReflexEngine(
        td,
        state_dir=td / "state",
        config_path=td / "config" / "reflexes.json",
        clock=lambda: clock_box[0],
        event_emit=_emit,
        ram_reader=lambda: (ram_box[0], 8064.0),
        top_procs_reader=lambda n: [{"pid": 10, "name": "brave.exe", "ws_mb": 420.0}][:n],
        procs_reader=lambda: procs_box[0],
        window_lister=lambda: windows if windows is not None else [],
        window_snapper=lambda slot, hwnd=None: (snaps.append((slot, hwnd)), {"ok": True, "slot": slot, "hwnd": hwnd})[1],
    )


class ReflexEngineUnitTests(unittest.TestCase):
    def test_auto_creates_default_config(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            eng = _make_engine(Path(td))
            self.assertTrue((Path(td) / "config" / "reflexes.json").is_file())
            ids = [r["id"] for r in eng.status()["rules"]]
            self.assertEqual(ids, ["low_ram_guard", "workspace_preset", "process_watchdog"])

    def test_hysteresis_and_cooldown_prevent_alert_storms(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            now = [1_700_000_000.0]
            ram = [480.0]
            events: list[dict] = []
            eng = _make_engine(Path(td), now=now, ram=ram, events=events)

            # Fires when RAM < 512 MB
            r1 = {x["id"]: x for x in eng.evaluate_all()}
            self.assertTrue(r1["low_ram_guard"]["fired"])
            self.assertEqual(events[0]["payload"]["top_processes"][0]["name"], "brave.exe")

            # Inside cooldown (60s < 300s) -> suppressed: cooldown
            now[0] += 60.0
            r2 = {x["id"]: x for x in eng.evaluate_all()}
            self.assertFalse(r2["low_ram_guard"]["fired"])
            self.assertEqual(r2["low_ram_guard"]["suppressed_reason"], "cooldown")

            # Past cooldown, RAM 590 MB (between 512 trigger and 640 re-arm) -> suppressed: hysteresis
            now[0] += 300.0
            ram[0] = 590.0
            r3 = {x["id"]: x for x in eng.evaluate_all()}
            self.assertFalse(r3["low_ram_guard"]["fired"])
            self.assertEqual(r3["low_ram_guard"]["suppressed_reason"], "hysteresis")

            # Crosses re-arm threshold (650 >= 640) -> latch clears, no fire
            ram[0] = 650.0
            r4 = {x["id"]: x for x in eng.evaluate_all()}
            self.assertFalse(r4["low_ram_guard"]["fired"])

            # Drops below 512 again -> fires a second time
            ram[0] = 450.0
            r5 = {x["id"]: x for x in eng.evaluate_all()}
            self.assertTrue(r5["low_ram_guard"]["fired"])
            self.assertEqual(len(events), 2)

    def test_quiet_hours_same_day_and_overnight(self) -> None:
        dt_02 = datetime(2027, 1, 1, 2, 30).timestamp()
        dt_14 = datetime(2027, 1, 1, 14, 0).timestamp()
        self.assertTrue(in_quiet_hours("23:00-07:00", dt_02))
        self.assertFalse(in_quiet_hours("23:00-07:00", dt_14))
        self.assertTrue(in_quiet_hours("13:00-15:00", dt_14))
        self.assertFalse(in_quiet_hours("13:00-15:00", dt_02))

        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "config" / "reflexes.json"
            cfg.parent.mkdir(parents=True, exist_ok=True)
            cfg.write_text(json.dumps({
                "version": 1,
                "rules": [{
                    "id": "low_ram_guard", "type": "low_ram_guard", "enabled": True,
                    "dry_run": False, "cooldown_s": 0, "requires_armed": False,
                    "quiet_hours": "23:00-07:00", "hysteresis": {"trigger": 512, "rearm": 640},
                }],
            }), encoding="utf-8")
            eng = _make_engine(Path(td), now=[dt_02], ram=[300.0])
            res = eng.evaluate_all()
            self.assertFalse(res[0]["fired"])
            self.assertEqual(res[0]["suppressed_reason"], "quiet_hours")

    def test_fault_isolation_marks_rule_degraded_without_crashing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            events: list[dict] = []
            eng = _make_engine(Path(td), ram=[400.0], events=events)
            eng.toggle("process_watchdog", enabled=True)

            def _boom(rule, st):
                raise RuntimeError("sensor exploded")

            eng.register_handler("process_watchdog", _boom)
            res = {r["id"]: r for r in eng.evaluate_all()}
            self.assertTrue(res["process_watchdog"]["degraded"])
            self.assertTrue(res["low_ram_guard"]["fired"])
            self.assertEqual(eng.status()["degraded_count"], 1)
            self.assertTrue(any(e["type"] == "reflex.degraded" for e in events))

    def test_halted_disarmed_dry_run_and_presets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wins = [
                {"hwnd": "11", "process": "notepad", "title": "notes.txt - Notepad"},
                {"hwnd": "22", "process": "brave", "title": "Docs - Brave"},
            ]
            snaps: list[tuple] = []
            eng = _make_engine(Path(td), ram=[400.0], windows=wins, snap_calls=snaps)

            # Halted blocks everything
            r_halt = {r["id"]: r for r in eng.evaluate_all(halted=True)}
            self.assertEqual(r_halt["low_ram_guard"]["suppressed_reason"], "halted")

            # Live preset rejected when disarmed
            bad = eng.toggle("workspace_preset", trigger_preset="study", dry_run=False, owner_granted=True, desktop_armed=False)
            self.assertFalse(bad["ok"])
            self.assertEqual(bad["error_code"], "hands_disarmed")

            # Dry-run succeeds with zero real snaps
            dr = eng.toggle("workspace_preset", trigger_preset="study", dry_run=True)
            self.assertTrue(dr["ok"])
            self.assertEqual(snaps, [])

            # Armed + owner_granted executes real snaps and audits
            ok = eng.toggle("workspace_preset", trigger_preset="study", dry_run=False, owner_granted=True, desktop_armed=True)
            self.assertTrue(ok["ok"])
            self.assertEqual(snaps, [("right", "11"), ("left", "22")])
            audit_lines = (Path(td) / "state" / "actions.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertGreaterEqual(len(audit_lines), 2)

    def test_process_watchdog_fires_on_exit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "config" / "reflexes.json"
            cfg.parent.mkdir(parents=True, exist_ok=True)
            cfg.write_text(json.dumps({
                "version": 1,
                "rules": [{
                    "id": "process_watchdog", "type": "process_watchdog", "enabled": True,
                    "dry_run": False, "cooldown_s": 0, "requires_armed": False,
                    "quiet_hours": None, "hysteresis": {}, "params": {"targets": ["worker.exe"]},
                }],
            }), encoding="utf-8")
            procs = [[{"pid": 99, "name": "worker.exe"}]]
            eng = _make_engine(Path(td), procs=procs)
            self.assertFalse(eng.evaluate_all()[0]["fired"])
            procs[0] = []
            out = eng.evaluate_all()[0]
            self.assertTrue(out["fired"])
            self.assertEqual(out["detail"]["exited"], ["worker.exe"])


class V2ReflexesHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "state").mkdir(parents=True, exist_ok=True)
        (self.root / "memory").mkdir(parents=True, exist_ok=True)
        persona = self.root / "memory" / "persona.md"
        persona.write_text("ELORA", encoding="utf-8")
        policy = Policy(
            allowed_roots=[self.root],
            writable_roots=[self.root],
            archive_root=self.root / "archive",
            secret_roots=[self.root / "secrets"],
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
                max_body_bytes=4096, max_threads=8, max_sessions=2,
                session_idle_ttl_s=60, max_history_turns=2, max_history_bytes=256, read_timeout_s=5,
            ),
            temp_dir=self.root,
        )
        router = Router({}, policy)
        rp = RequestPolicy(frozenset({"demo"}), frozenset({"chat", "memory"}))
        self.server, self.token = create_server(router, policy, rp, persona, ui_dir=UI_DIR, host="127.0.0.1", port=0)
        self.port = self.server.server_address[1]
        self.t = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.t.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None, headers: dict | None = None):
        hdrs = headers if headers is not None else {
            "X-Elora-Client": "ui",
            "X-Elora-Token": self.token,
            "Origin": f"http://127.0.0.1:{self.port}",
            "Content-Type": "application/json",
        }
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=json.dumps(body).encode("utf-8") if body is not None else None, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")
            return resp.status, dict(resp.getheaders()), json.loads(raw) if raw else {}
        finally:
            conn.close()

    def test_reflexes_auth_csp_and_toggle(self) -> None:
        sd = self.root / "state"
        with mock.patch.dict("os.environ", {"ELORA_STATE_DIR": str(sd), "ELORA_AUTHORITY_PATH": str(sd / "authority.json")}):
            # Missing auth -> 403
            self.assertEqual(self._req("GET", "/api/v2/reflexes", headers={})[0], 403)
            # Bad Origin on POST -> 403
            bad_origin = {"X-Elora-Client": "ui", "X-Elora-Token": self.token, "Origin": "https://evil.example"}
            self.assertEqual(self._req("POST", "/api/v2/reflexes/toggle", {"id": "low_ram_guard", "enabled": False}, headers=bad_origin)[0], 403)

            code, hdrs, data = self._req("GET", "/api/v2/reflexes")
            self.assertEqual(code, 200)
            self.assertEqual(hdrs.get("Content-Security-Policy"), EXPECTED_CSP)
            self.assertEqual(data["rule_count"], 3)

            # Toggle rule off
            c2, _, d2 = self._req("POST", "/api/v2/reflexes/toggle", {"id": "low_ram_guard", "enabled": False})
            self.assertEqual(c2, 200)
            self.assertFalse(d2["rule"]["enabled"])

            # Live preset rejected when authority revoked
            c3, _, d3 = self._req("POST", "/api/v2/reflexes/toggle", {"id": "workspace_preset", "trigger_preset": "coding", "dry_run": False})
            self.assertEqual(c3, 403)
            self.assertEqual(d3["error_code"], "authority_required")

            # Granted but disarmed -> 403 hands_disarmed
            auth_mod.grant(sd / "authority.json", unrestricted=False)
            c4, _, d4 = self._req("POST", "/api/v2/reflexes/toggle", {"id": "workspace_preset", "trigger_preset": "coding", "dry_run": False})
            self.assertEqual(c4, 403)
            self.assertEqual(d4["error_code"], "hands_disarmed")


if __name__ == "__main__":
    unittest.main()
