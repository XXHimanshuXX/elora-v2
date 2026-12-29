"""Security and bounds tests for ELORA hardened loopback web chat server."""

from __future__ import annotations

import http.client
import io
import json
import re
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from elora import voice as voice_mod

from elora.config import LaneTarget, Policy, ServerLimits
from elora.router import RequestPolicy, Router

EXPECTED_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self' blob:; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
UI_DIR = Path(__file__).resolve().parent.parent / "ui"


def _make_policy(
    td: Path,
    *,
    max_body_bytes: int = 4096,
    max_threads: int = 4,
    max_sessions: int = 3,
    session_idle_ttl_s: int = 60,
    max_history_turns: int = 2,
    max_history_bytes: int = 256,
    read_timeout_s: int = 5,
) -> Policy:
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
        lane_max_tokens={"fast": 512, "coding": 1024, "reasoning": 1024, "vision": 512},
        ledger_max_bytes=4096,
        ledger_max_backups=1,
        server_limits=ServerLimits(
            max_body_bytes=max_body_bytes,
            max_threads=max_threads,
            max_sessions=max_sessions,
            session_idle_ttl_s=session_idle_ttl_s,
            max_history_turns=max_history_turns,
            max_history_bytes=max_history_bytes,
            read_timeout_s=read_timeout_s,
        ),
        temp_dir=td,
    )


def _target(provider: str = "demo", model: str = "demo-model", *, allowed_cats=("chat", "memory")) -> LaneTarget:
    return LaneTarget(
        provider=provider,
        base_url=f"https://{provider}.example.com/v1",
        key_env=f"{provider.upper()}_API_KEY",
        model=model,
        timeout_s=5.0,
        enabled=True,
        billing_verified_at="2026-12-28",
        data_policy_reviewed=True,
        allowed_data_categories=allowed_cats,
        supports_tools=False,
        capabilities=("chat",),
    )


class _FakeResp:
    def __init__(self, payload: bytes, status: int = 200, content_type: str = "application/json"):
        self._buf = io.BytesIO(payload)
        self.status = status
        self.headers = {"Content-Type": content_type}

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _chat_bytes(content: str, model: str = "demo-model") -> bytes:
    return json.dumps(
        {"model": model, "choices": [{"message": {"role": "assistant", "content": content}}]}
    ).encode("utf-8")


def _raw_request(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = 5.0,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for k, v in (headers or {}).items():
            conn.putheader(k, v)
        if body is not None and not any(k.lower() == "content-length" for k in (headers or {})):
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        resp = conn.getresponse()
        resp_body = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, resp_body
    finally:
        conn.close()


class _ServerFixture:
    def __init__(self, *, http_fn=None, clock=None, **policy_kwargs):
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)
        self.persona = self.td / "persona.md"
        self.persona.write_text("You are ELORA.", encoding="utf-8")
        self.profile = self.td / "profile.md"
        self.profile.write_text("User prefers concise answers.", encoding="utf-8")
        self.policy = _make_policy(self.td, **policy_kwargs)
        self.seen_messages: list[list[dict]] = []

        def default_http(req, timeout_s, target):
            payload = json.loads(req.data.decode("utf-8"))
            self.seen_messages.append(payload["messages"])
            last = payload["messages"][-1]["content"]
            return _FakeResp(_chat_bytes(f"echo:{last}", model=target.model))

        lanes = {
            "fast": [_target("demo", "demo-model")],
            "coding": [_target("demo", "demo-code")],
        }
        self.router = Router(
            lanes,
            self.policy,
            key_fn=lambda k: "sk-test-secret-value-99999",
            http_fn=http_fn or default_http,
        )
        self.request_policy = RequestPolicy(
            approved_providers=frozenset({"demo"}),
            allowed_data_categories=frozenset({"chat", "memory"}),
        )
        from elora.server import create_server

        kwargs = {}
        if clock is not None:
            kwargs["clock"] = clock
        self.server, self.token = create_server(
            self.router,
            self.policy,
            self.request_policy,
            persona_path=self.persona,
            profile_path=self.profile,
            ui_dir=UI_DIR,
            host="127.0.0.1",
            port=0,
            **kwargs,
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def host(self) -> str:
        return f"127.0.0.1:{self.port}"

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def api_headers(self, *, include_origin: bool = True, extra: dict[str, str] | None = None) -> dict[str, str]:
        h = {
            "Host": self.host,
            "X-Elora-Client": "ui",
            "X-Elora-Token": self.token,
        }
        if include_origin:
            h["Origin"] = self.origin
        if extra:
            h.update(extra)
        return h

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3.0)
        self._td.cleanup()

    def __enter__(self) -> _ServerFixture:
        return self

    def __exit__(self, *args) -> None:
        self.close()


class TestHardenedServer(unittest.TestCase):
    def _assert_security_headers(self, headers: dict[str, str]) -> None:
        self.assertEqual(headers.get("content-security-policy"), EXPECTED_CSP)
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(headers.get("cache-control"), "no-store")
        for key in headers:
            self.assertFalse(key.startswith("access-control-"), f"Unexpected CORS header: {key}")

    def test_refuses_non_loopback_bind(self):
        from elora.server import create_server

        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            persona = tdp / "persona.md"
            persona.write_text("hi", encoding="utf-8")
            pol = _make_policy(tdp)
            router = Router({"fast": [_target()]}, pol, key_fn=lambda k: "k", http_fn=lambda r, t, g: _FakeResp(_chat_bytes("ok")))
            rp = RequestPolicy(frozenset({"demo"}), frozenset({"chat"}))
            for bad_host in ("0.0.0.0", "192.168.1.5", "localhost", "::1", "127.0.0.2", ""):
                with self.assertRaises(ValueError, msg=f"Should reject host={bad_host!r}"):
                    create_server(router, pol, rp, persona_path=persona, ui_dir=UI_DIR, host=bad_host, port=0)

    def test_host_validation_blocks_dns_rebinding_on_every_route(self):
        with _ServerFixture() as fx:
            bad_hosts = ("evil.com", f"evil.com:{fx.port}", f"localhost:{fx.port}", "127.0.0.1:9999", "127.0.0.1")
            for bad_host in bad_hosts:
                for method, path, body in (
                    ("GET", "/", None),
                    ("GET", "/style.css", None),
                    ("GET", "/app.js", None),
                    ("GET", "/api/status", None),
                    ("POST", "/api/chat", b'{"message":"hi"}'),
                    ("POST", "/api/shutdown", b"{}"),
                ):
                    headers = {
                        "Host": bad_host,
                        "Origin": fx.origin,
                        "X-Elora-Client": "ui",
                        "X-Elora-Token": fx.token,
                    }
                    if body is not None:
                        headers["Content-Type"] = "application/json"
                    status, resp_headers, resp_body = _raw_request(fx.port, method, path, headers=headers, body=body)
                    self.assertEqual(status, 403, f"{method} {path} with Host={bad_host!r} got {status}")
                    self._assert_security_headers(resp_headers)
                    self.assertNotIn(fx.token.encode("utf-8"), resp_body)

    def test_api_auth_origin_client_token_required(self):
        with _ServerFixture() as fx:
            routes = [
                ("GET", "/api/status", None),
                ("POST", "/api/chat", b'{"message":"hi"}'),
                ("POST", "/api/shutdown", b"{}"),
            ]
            for method, path, body in routes:
                base = fx.api_headers(include_origin=(method == "POST"))
                if body is not None:
                    base["Content-Type"] = "application/json"

                # Missing or wrong Origin
                h_bad_origin = dict(base)
                h_bad_origin["Origin"] = "http://evil.example.com"
                s, rh, _ = _raw_request(fx.port, method, path, headers=h_bad_origin, body=body)
                self.assertEqual(s, 403, f"{method} {path} wrong Origin")
                self._assert_security_headers(rh)

                if method == "POST":
                    h_no_origin = {k: v for k, v in base.items() if k != "Origin"}
                    s, rh, _ = _raw_request(fx.port, method, path, headers=h_no_origin, body=body)
                    self.assertEqual(s, 403, f"{method} {path} missing Origin")
                    self._assert_security_headers(rh)

                # Missing or wrong X-Elora-Client
                h_no_client = {k: v for k, v in base.items() if k != "X-Elora-Client"}
                s, rh, _ = _raw_request(fx.port, method, path, headers=h_no_client, body=body)
                self.assertEqual(s, 403, f"{method} {path} missing X-Elora-Client")
                self._assert_security_headers(rh)

                h_bad_client = dict(base)
                h_bad_client["X-Elora-Client"] = "cli"
                s, rh, _ = _raw_request(fx.port, method, path, headers=h_bad_client, body=body)
                self.assertEqual(s, 403, f"{method} {path} wrong X-Elora-Client")
                self._assert_security_headers(rh)

                # Missing or wrong X-Elora-Token
                h_no_tok = {k: v for k, v in base.items() if k != "X-Elora-Token"}
                s, rh, _ = _raw_request(fx.port, method, path, headers=h_no_tok, body=body)
                self.assertEqual(s, 403, f"{method} {path} missing X-Elora-Token")
                self._assert_security_headers(rh)

                h_bad_tok = dict(base)
                h_bad_tok["X-Elora-Token"] = "wrong-token"
                s, rh, _ = _raw_request(fx.port, method, path, headers=h_bad_tok, body=body)
                self.assertEqual(s, 403, f"{method} {path} wrong X-Elora-Token")
                self._assert_security_headers(rh)

    def test_unexpected_methods_return_405_and_no_cors(self):
        with _ServerFixture() as fx:
            for method, path in (
                ("PUT", "/api/chat"),
                ("DELETE", "/api/chat"),
                ("PATCH", "/api/status"),
                ("OPTIONS", "/api/chat"),
                ("POST", "/"),
                ("GET", "/api/chat"),
                ("POST", "/api/status"),
            ):
                s, rh, _ = _raw_request(fx.port, method, path, headers=fx.api_headers())
                self.assertEqual(s, 405, f"{method} {path} expected 405 got {s}")
                self._assert_security_headers(rh)

    def test_static_allowlist_and_path_traversal_blocked(self):
        with _ServerFixture() as fx:
            for bad_path in (
                "/../elora.py",
                "/../elora/server.py",
                "/%2e%2e/elora/config.py",
                "/index.html",
                "/favicon.ico",
                "/config/policy.json",
                "/api/unknown",
            ):
                s, rh, _ = _raw_request(fx.port, "GET", bad_path, headers={"Host": fx.host})
                self.assertEqual(s, 404, f"GET {bad_path} expected 404 got {s}")
                self._assert_security_headers(rh)

    def test_csp_zero_inline_script_or_style_and_token_injected(self):
        with _ServerFixture() as fx:
            s, rh, body = _raw_request(fx.port, "GET", "/", headers={"Host": fx.host})
            self.assertEqual(s, 200)
            self._assert_security_headers(rh)
            html = body.decode("utf-8")

            # Meta token injected cleanly
            m = re.search(r'<meta\s+name="elora-token"\s+content="([^"]+)"\s*/?>', html)
            self.assertIsNotNone(m, "Missing elora-token meta tag")
            self.assertEqual(m.group(1), fx.token)

            # Zero inline <script> bodies
            for sm in re.finditer(r"<script\b([^>]*)>(.*?)</script>", html, re.IGNORECASE | re.DOTALL):
                attrs, inner = sm.group(1), sm.group(2)
                self.assertIn("src=", attrs.lower(), "Found inline <script> without src")
                self.assertEqual(inner.strip(), "", "Found inline script content")

            # Zero <style> tags or inline style attributes or inline event handlers
            self.assertIsNone(re.search(r"<style\b", html, re.IGNORECASE))
            self.assertIsNone(re.search(r'\sstyle\s*=', html, re.IGNORECASE))
            self.assertIsNone(re.search(r'\son[a-z]+\s*=', html, re.IGNORECASE))

            # Static assets served with strict security headers
            for path, expected_ctype in (("/style.css", "text/css"), ("/app.js", "application/javascript")):
                s2, rh2, _ = _raw_request(fx.port, "GET", path, headers={"Host": fx.host})
                self.assertEqual(s2, 200)
                self._assert_security_headers(rh2)
                self.assertIn(expected_ctype, rh2.get("content-type", ""))
            for font_path in ("/fonts/manrope.woff2", "/fonts/unbounded.woff2", "/fonts/geist-mono.woff2"):
                s3, rh3, _ = _raw_request(fx.port, "GET", font_path, headers={"Host": fx.host})
                self.assertEqual(s3, 200)
                self._assert_security_headers(rh3)
                self.assertIn("font/woff2", rh3.get("content-type", ""))
            s4, rh4, _ = _raw_request(fx.port, "GET", "/favicon.svg", headers={"Host": fx.host})
            self.assertEqual(s4, 200)
            self._assert_security_headers(rh4)
            self.assertIn("image/svg+xml", rh4.get("content-type", ""))

    def test_oversized_body_413_and_malformed_json_400(self):
        with _ServerFixture(max_body_bytes=128) as fx:
            headers = fx.api_headers(extra={"Content-Type": "application/json"})

            # Oversized body -> 413
            big = json.dumps({"message": "a" * 300}).encode("utf-8")
            s, rh, _ = _raw_request(fx.port, "POST", "/api/chat", headers=headers, body=big)
            self.assertEqual(s, 413)
            self._assert_security_headers(rh)

            # Malformed JSON -> 400
            for bad_body in (b"{not json", b"[]", b'{"message": ""}', b'{"message": 123}', b"{}"):
                s, rh, _ = _raw_request(fx.port, "POST", "/api/chat", headers=headers, body=bad_body)
                self.assertEqual(s, 400, f"Expected 400 for body={bad_body!r}")
                self._assert_security_headers(rh)

    def test_xss_payload_echoed_as_json_and_app_js_never_uses_innerhtml(self):
        with _ServerFixture() as fx:
            xss = "<script>alert(1)</script>"
            headers = fx.api_headers(extra={"Content-Type": "application/json"})
            payload = json.dumps({"message": xss, "lane": "fast"}).encode("utf-8")
            s, rh, body = _raw_request(fx.port, "POST", "/api/chat", headers=headers, body=payload)
            self.assertEqual(s, 200)
            self._assert_security_headers(rh)
            self.assertIn("application/json", rh.get("content-type", ""))
            data = json.loads(body.decode("utf-8"))
            self.assertTrue(data["ok"])
            self.assertEqual(data["text"], f"echo:{xss}")
            self.assertEqual(data["provider"], "demo")
            self.assertEqual(data["model"], "demo-model")
            self.assertEqual(data["outcome"], "ok")
            self.assertIsInstance(data["latency_ms"], int)
            self.assertEqual(data["fallback_from"], [])
            self.assertEqual(data["error_code"], "")
            self.assertTrue(data["session_id"])

            s_js, _, js_bytes = _raw_request(fx.port, "GET", "/app.js", headers={"Host": fx.host})
            self.assertEqual(s_js, 200)
            js_text = js_bytes.decode("utf-8")
            self.assertNotIn("innerHTML", js_text)
            self.assertNotIn("outerHTML", js_text)
            self.assertNotIn("insertAdjacentHTML", js_text)
            self.assertNotIn("document.write", js_text)
            self.assertIn("textContent", js_text)

    def test_status_returns_safe_metadata_only(self):
        with _ServerFixture() as fx:
            s, rh, body = _raw_request(fx.port, "GET", "/api/status", headers=fx.api_headers(include_origin=False))
            self.assertEqual(s, 200)
            self._assert_security_headers(rh)
            raw = body.decode("utf-8")
            self.assertNotIn("sk-test-secret-value-99999", raw)
            self.assertNotIn("DEMO_API_KEY", raw)
            self.assertNotIn(fx.token, raw)
            data = json.loads(raw)
            self.assertTrue(data["ok"])
            self.assertIn("fast", data["lanes"])
            self.assertIn("coding", data["lanes"])
            self.assertEqual(data["cooldowns"], 0)
            self.assertEqual(data["active_sessions"], 0)

    def test_bounded_sessions_history_bytes_and_idle_ttl(self):
        now = [100.0]
        with _ServerFixture(
            max_sessions=2,
            session_idle_ttl_s=30,
            max_history_turns=2,
            max_history_bytes=120,
            clock=lambda: now[0],
        ) as fx:
            headers = fx.api_headers(extra={"Content-Type": "application/json"})

            def chat(msg: str, sid: str, no_memory: bool = False) -> dict:
                p = json.dumps({"message": msg, "lane": "fast", "session_id": sid, "no_memory": no_memory}).encode("utf-8")
                s, _, b = _raw_request(fx.port, "POST", "/api/chat", headers=headers, body=p)
                self.assertEqual(s, 200)
                return json.loads(b.decode("utf-8"))

            def active() -> int:
                _, _, b = _raw_request(fx.port, "GET", "/api/status", headers=fx.api_headers(include_origin=False))
                return json.loads(b.decode("utf-8"))["active_sessions"]

            # LRU cap at max_sessions=2
            chat("one", "s1")
            chat("two", "s2")
            self.assertEqual(active(), 2)
            chat("three", "s3")
            self.assertEqual(active(), 2)

            # History bounded by turns & bytes
            chat("turn-1-" + "x" * 20, "s3")
            chat("turn-2-" + "y" * 20, "s3")
            chat("turn-3-check", "s3")
            sent = fx.seen_messages[-1]
            # First message is system prompt; remaining are history + current user
            non_system = [m for m in sent if m["role"] != "system"]
            self.assertLessEqual(len(non_system) - 1, 4)  # <= max_history_turns * 2
            hist_bytes = sum(len(m["content"].encode("utf-8")) for m in non_system[:-1])
            self.assertLessEqual(hist_bytes, 120)

            # no_memory omits profile from system prompt and does not store history
            before = active()
            chat("private-note", "s_priv", no_memory=True)
            sys_msg = fx.seen_messages[-1][0]["content"]
            self.assertIn("ELORA", sys_msg)
            self.assertNotIn("concise answers", sys_msg)
            self.assertEqual(active(), before)

            # Idle TTL expires sessions
            now[0] += 31.0
            self.assertEqual(active(), 0)

    def test_max_threads_rejects_excess_with_503(self):
        entered = threading.Event()
        release = threading.Event()

        def slow_http(req, timeout_s, target):
            entered.set()
            release.wait(timeout=5.0)
            return _FakeResp(_chat_bytes("done", model=target.model))

        with _ServerFixture(max_threads=1, http_fn=slow_http) as fx:
            headers = fx.api_headers(extra={"Content-Type": "application/json"})
            payload = json.dumps({"message": "hold", "lane": "fast"}).encode("utf-8")
            holder: dict[str, int] = {}

            def worker():
                s, _, _ = _raw_request(fx.port, "POST", "/api/chat", headers=headers, body=payload)
                holder["status"] = s

            t = threading.Thread(target=worker, daemon=True)
            t.start()
            self.assertTrue(entered.wait(timeout=3.0))

            s2, rh2, _ = _raw_request(fx.port, "GET", "/api/status", headers=fx.api_headers(include_origin=False))
            self.assertEqual(s2, 503)
            self._assert_security_headers(rh2)

            release.set()
            t.join(timeout=3.0)
            self.assertEqual(holder.get("status"), 200)

    def test_clean_shutdown_endpoint(self):
        fx = _ServerFixture()
        try:
            s, rh, body = _raw_request(fx.port, "POST", "/api/shutdown", headers=fx.api_headers(), body=b"{}")
            self.assertEqual(s, 200)
            self._assert_security_headers(rh)
            self.assertTrue(json.loads(body.decode("utf-8"))["ok"])
            fx.thread.join(timeout=3.0)
            self.assertFalse(fx.thread.is_alive())
            fx.server.server_close()
            with self.assertRaises(OSError):
                with socket.create_connection(("127.0.0.1", fx.port), timeout=0.5):
                    pass
        finally:
            fx.server.server_close()
            fx._td.cleanup()

    def test_router_secret_redacted_and_exceptions_sanitized(self):
        def leaky_http(req, timeout_s, target):
            return _FakeResp(_chat_bytes("oops Bearer abcdef123456789012 sk-1234567890abcdef", model=target.model))

        with _ServerFixture(http_fn=leaky_http) as fx:
            headers = fx.api_headers(extra={"Content-Type": "application/json"})
            payload = json.dumps({"message": "hi", "lane": "fast"}).encode("utf-8")
            s, _, body = _raw_request(fx.port, "POST", "/api/chat", headers=headers, body=payload)
            self.assertEqual(s, 200)
            data = json.loads(body.decode("utf-8"))
            self.assertNotIn("abcdef123456789012", data["text"])
            self.assertNotIn("sk-1234567890abcdef", data["text"])

        def crashing_ask(*args, **kwargs):
            raise RuntimeError("secret-db-password-XYZ traceback detail")

        with _ServerFixture() as fx:
            fx.router.ask = crashing_ask  # type: ignore[method-assign]
            headers = fx.api_headers(extra={"Content-Type": "application/json"})
            payload = json.dumps({"message": "hi", "lane": "fast"}).encode("utf-8")
            s, rh, body = _raw_request(fx.port, "POST", "/api/chat", headers=headers, body=payload)
            self.assertEqual(s, 500)
            self._assert_security_headers(rh)
            raw = body.decode("utf-8")
            self.assertNotIn("secret-db-password-XYZ", raw)
            self.assertNotIn("Traceback", raw)
            self.assertEqual(json.loads(raw), {"ok": False, "error_code": "internal_error"})

    def test_action_requires_armed_and_new_routes_require_auth(self):
        with _ServerFixture() as fx:
            for route in ("/api/observatory", "/api/windows", "/api/screen/latest"):
                s, _, _ = _raw_request(fx.port, "GET", route, headers={"Host": fx.host})
                self.assertEqual(s, 403, f"{route} must require token auth")
            for route in ("/api/screen", "/api/action"):
                s, _, _ = _raw_request(fx.port, "POST", route, headers={"Host": fx.host}, body=b"{}")
                self.assertEqual(s, 403, f"{route} must require Origin+token auth")
            headers = fx.api_headers(extra={"Content-Type": "application/json"})
            payload = json.dumps({"armed": False, "kind": "apps.open", "args": {"target": "notepad"}}).encode("utf-8")
            s, rh, body = _raw_request(fx.port, "POST", "/api/action", headers=headers, body=payload)
            self.assertEqual(s, 403)
            self._assert_security_headers(rh)
            self.assertEqual(json.loads(body.decode("utf-8"))["error_code"], "hands_disarmed")

    def test_persistent_chat_history_list_load_and_archive(self):
        with _ServerFixture() as fx:
            headers = fx.api_headers(extra={"Content-Type": "application/json"})
            payload = json.dumps({"message": "remember this chat", "lane": "fast", "session_id": "hist_1"}).encode("utf-8")
            s, rh, body = _raw_request(fx.port, "POST", "/api/chat", headers=headers, body=payload)
            self.assertEqual(s, 200)
            self._assert_security_headers(rh)

            s2, _, b2 = _raw_request(fx.port, "GET", "/api/sessions", headers=fx.api_headers())
            self.assertEqual(s2, 200)
            sessions = json.loads(b2.decode("utf-8"))["sessions"]
            self.assertEqual(len(sessions), 1)
            self.assertEqual(sessions[0]["id"], "hist_1")
            self.assertEqual(sessions[0]["turns"], 1)

            s3, _, b3 = _raw_request(fx.port, "GET", "/api/sessions/hist_1", headers=fx.api_headers())
            self.assertEqual(s3, 200)
            self.assertEqual(len(json.loads(b3.decode("utf-8"))["session"]["messages"]), 2)

            s4, _, _ = _raw_request(
                fx.port,
                "POST",
                "/api/sessions/archive",
                headers=headers,
                body=json.dumps({"session_id": "hist_1"}).encode("utf-8"),
            )
            self.assertEqual(s4, 200)
            s5, _, b5 = _raw_request(fx.port, "GET", "/api/sessions", headers=fx.api_headers())
            self.assertEqual(s5, 200)
            self.assertEqual(json.loads(b5.decode("utf-8"))["sessions"], [])
            archived_files = list((fx.policy.archive_root / "chats").glob("hist_1-*.json"))
            self.assertEqual(len(archived_files), 1)


class VoiceEndpointTests(unittest.TestCase):
    def test_voice_routes_require_auth_and_correct_methods(self) -> None:
        with _ServerFixture() as fx:
            s, _, _ = _raw_request(fx.port, "GET", "/api/voice/status", headers={"Host": fx.host})
            self.assertEqual(s, 403)
            for route in ("/api/voice/speak", "/api/voice/listen", "/api/voice/device"):
                s, _, _ = _raw_request(fx.port, "POST", route, headers={"Host": fx.host}, body=b"{}")
                self.assertEqual(s, 403, route)
                s2, rh, _ = _raw_request(fx.port, "GET", route, headers=fx.api_headers(include_origin=False))
                self.assertEqual(s2, 405, route)
                self.assertEqual(rh.get("allow"), "POST")
            s3, rh3, _ = _raw_request(fx.port, "POST", "/api/voice/status", headers=fx.api_headers(), body=b"{}")
            self.assertEqual(s3, 405)
            self.assertEqual(rh3.get("allow"), "GET")

    def test_voice_status_lists_devices_and_preferred(self) -> None:
        with _ServerFixture() as fx:
            fake_status = {
                "platform": "win32",
                "tts": True,
                "voices": ["Zira"],
                "stt": True,
                "input_devices": ["Laptop Mic", "Headset Mic"],
                "preferred_input_device": "Headset Mic",
            }
            with mock.patch.object(voice_mod, "status", return_value=fake_status):
                s, _, body = _raw_request(fx.port, "GET", "/api/voice/status", headers=fx.api_headers(include_origin=False))
            self.assertEqual(s, 200)
            data = json.loads(body.decode("utf-8"))
            self.assertTrue(data["ok"])
            self.assertEqual(data["input_devices"], ["Laptop Mic", "Headset Mic"])
            self.assertEqual(data["preferred_input_device"], "Headset Mic")

    def test_voice_device_change_persists_and_rejects_unknown(self) -> None:
        with _ServerFixture() as fx:
            headers = fx.api_headers(extra={"Content-Type": "application/json"})
            calls: list[str] = []

            def fake_set(device):
                calls.append(device)
                if device == "Headset Mic":
                    return {"ok": True, "input_device": device, "available": ["Laptop Mic", "Headset Mic"]}
                return {"ok": False, "error": f"input device not found: {device}", "available": ["Laptop Mic", "Headset Mic"]}

            with mock.patch.object(voice_mod, "set_preferred_input_device", side_effect=fake_set):
                s, _, body = _raw_request(
                    fx.port,
                    "POST",
                    "/api/voice/device",
                    headers=headers,
                    body=json.dumps({"device": "Headset Mic"}).encode("utf-8"),
                )
                self.assertEqual(s, 200)
                data = json.loads(body.decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertEqual(data["preferred_input_device"], "Headset Mic")

                s2, _, body2 = _raw_request(
                    fx.port,
                    "POST",
                    "/api/voice/device",
                    headers=headers,
                    body=json.dumps({"device": "nope"}).encode("utf-8"),
                )
                self.assertEqual(s2, 400)
                d2 = json.loads(body2.decode("utf-8"))
                self.assertEqual(d2["error_code"], "invalid_device")
                self.assertIn("not found", d2["error"])

                s3, _, _ = _raw_request(
                    fx.port,
                    "POST",
                    "/api/voice/device",
                    headers=headers,
                    body=json.dumps({"device": 123}).encode("utf-8"),
                )
                self.assertEqual(s3, 400)
            self.assertEqual(calls, ["Headset Mic", "nope"])

    def test_voice_speak_validates_and_speaks(self) -> None:
        with _ServerFixture() as fx:
            headers = fx.api_headers(extra={"Content-Type": "application/json"})
            seen: dict = {}

            def fake_speak(text, *, voice_name=None, rate=0, wait=True):
                seen.update(text=text, voice_name=voice_name, rate=rate, wait=wait)
                return {"ok": True, "spoken": text, "voice": voice_name or "default"}

            with mock.patch.object(voice_mod, "speak", side_effect=fake_speak):
                s, _, body = _raw_request(
                    fx.port,
                    "POST",
                    "/api/voice/speak",
                    headers=headers,
                    body=json.dumps({"text": " hello ", "voice": "Zira", "rate": 42}).encode("utf-8"),
                )
                self.assertEqual(s, 200)
                data = json.loads(body.decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertEqual(data["spoken"], "hello")
                self.assertEqual(seen, {"text": "hello", "voice_name": "Zira", "rate": 10, "wait": True})

                s2, _, b2 = _raw_request(
                    fx.port,
                    "POST",
                    "/api/voice/speak",
                    headers=headers,
                    body=json.dumps({"text": "   "}).encode("utf-8"),
                )
                self.assertEqual(s2, 400)
                self.assertEqual(json.loads(b2.decode("utf-8"))["error_code"], "invalid_text")

                s3, _, _ = _raw_request(
                    fx.port,
                    "POST",
                    "/api/voice/speak",
                    headers=headers,
                    body=json.dumps({"text": "x" * 2001}).encode("utf-8"),
                )
                self.assertEqual(s3, 400)

    def test_voice_listen_clamps_timeout_and_returns_heard(self) -> None:
        with _ServerFixture() as fx:
            headers = fx.api_headers(extra={"Content-Type": "application/json"})
            seen: dict = {}

            def fake_listen(*, timeout_s=6.0, device=None):
                seen.update(timeout_s=timeout_s, device=device)
                return {"ok": True, "heard": "open notepad", "device": "Headset Mic"}

            with mock.patch.object(voice_mod, "listen", side_effect=fake_listen):
                s, _, body = _raw_request(
                    fx.port,
                    "POST",
                    "/api/voice/listen",
                    headers=headers,
                    body=json.dumps({"timeout": 99, "device": "Headset Mic"}).encode("utf-8"),
                )
                self.assertEqual(s, 200)
                data = json.loads(body.decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertEqual(data["heard"], "open notepad")
                self.assertEqual(data["device"], "Headset Mic")
                self.assertEqual(seen, {"timeout_s": voice_mod.MAX_LISTEN_TIMEOUT_S, "device": "Headset Mic"})

                s2, _, _ = _raw_request(fx.port, "POST", "/api/voice/listen", headers=headers, body=b"")
                self.assertEqual(s2, 200)
                self.assertIsNone(seen["device"])

                s3, _, b3 = _raw_request(
                    fx.port,
                    "POST",
                    "/api/voice/listen",
                    headers=headers,
                    body=json.dumps({"timeout": "long"}).encode("utf-8"),
                )
                self.assertEqual(s3, 400)
                self.assertEqual(json.loads(b3.decode("utf-8"))["error_code"], "invalid_timeout")


class DefenseEndpointTests(unittest.TestCase):
    def test_defense_requires_auth_and_get(self) -> None:
        with _ServerFixture() as fx:
            s, _, _ = _raw_request(fx.port, "GET", "/api/defense", headers={"Host": fx.host})
            self.assertEqual(s, 403)
            s2, rh, _ = _raw_request(fx.port, "POST", "/api/defense", headers=fx.api_headers(), body=b"{}")
            self.assertEqual(s2, 405)
            self.assertEqual(rh.get("allow"), "GET")

    def test_defense_endpoint_returns_report(self) -> None:
        from elora import server as server_mod

        fake_report = {
            "ts": 123,
            "healthy": False,
            "checks": ["policy_gates"],
            "findings": [{"key": "stale_heartbeat", "severity": "high", "message": "old"}],
            "notes": [],
        }

        class FakeAudit:
            def __init__(self, *a, **k):
                pass

            def audit(self, record=True):
                return fake_report

        with _ServerFixture() as fx:
            with mock.patch.object(server_mod, "DefenseAudit", FakeAudit):
                s, _, body = _raw_request(fx.port, "GET", "/api/defense", headers=fx.api_headers(include_origin=False))
        self.assertEqual(s, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertFalse(data["healthy"])
        self.assertEqual(data["findings"][0]["key"], "stale_heartbeat")


if __name__ == "__main__":
    unittest.main()
