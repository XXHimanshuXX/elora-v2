import io
import json
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path

from elora.config import LaneTarget, Policy, ServerLimits
from elora.router import (
    CircuitBreaker,
    MetadataLedger,
    RequestPolicy,
    Router,
    _NoRedirectHandler,
    build_opener,
    redact_secrets,
    strip_thinking,
)


def _make_policy(td: Path, cooldown_s: int = 120, deadline_s: float = 10.0) -> Policy:
    return Policy(
        allowed_roots=[td],
        writable_roots=[td],
        archive_root=td / "archive",
        secret_roots=[td / "secrets"],
        blocked_secret_globs=["*.env", "*.key"],
        cooldown_s=cooldown_s,
        max_cooldown_s=600,
        request_deadline_s=deadline_s,
        max_loop_steps=5,
        max_tool_output_chars=4000,
        lane_max_tokens={"fast": 1024, "coding": 2048, "reasoning": 3072, "vision": 1024},
        ledger_max_bytes=512,
        ledger_max_backups=2,
        server_limits=ServerLimits(65536, 4, 10, 600, 10, 16384, 5),
        temp_dir=td,
    )


def _target(
    provider: str,
    model: str,
    *,
    enabled: bool = True,
    billing_verified_at: str | None = "2026-12-28",
    data_policy_reviewed: bool = True,
    allowed_data_categories: tuple[str, ...] = ("chat",),
    supports_tools: bool = False,
    max_response_bytes: int = 1024 * 1024,
    allow_env_proxy: bool = False,
    extra_headers: dict[str, str] | None = None,
) -> LaneTarget:
    return LaneTarget(
        provider=provider,
        base_url=f"https://{provider}.example.com/v1",
        key_env=f"{provider.upper()}_API_KEY",
        model=model,
        timeout_s=5.0,
        enabled=enabled,
        billing_verified_at=billing_verified_at,
        data_policy_reviewed=data_policy_reviewed,
        allowed_data_categories=allowed_data_categories,
        supports_tools=supports_tools,
        capabilities=("chat", "tools") if supports_tools else ("chat",),
        max_response_bytes=max_response_bytes,
        allow_env_proxy=allow_env_proxy,
        extra_headers=dict(extra_headers or {}),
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


def _chat_bytes(content, model: str = "m", tool_calls=None, finish_reason: str = "stop") -> bytes:
    msg = {"role": "assistant", "content": content}
    if tool_calls is not None:
        msg["tool_calls"] = tool_calls
    return json.dumps(
        {"model": model, "choices": [{"message": msg, "finish_reason": finish_reason}]}
    ).encode("utf-8")


class TestRouter(unittest.TestCase):
    def test_no_redirect_handler_blocks_302_and_credentials_not_followed(self):
        handler = _NoRedirectHandler()
        import urllib.request

        req = urllib.request.Request(
            "https://p1.example.com/v1/chat/completions",
            headers={"Authorization": "Bearer secret-tok"},
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example.net/steal")
        self.assertEqual(ctx.exception.code, 302)

    def test_build_opener_disables_env_proxy_by_default(self):
        import os
        import urllib.request
        from unittest import mock

        with mock.patch.dict(os.environ, {"HTTPS_PROXY": "http://evil-proxy.invalid:8080"}, clear=False):
            opener = build_opener(allow_env_proxy=False)
            # urllib omits ProxyHandler entirely (or keeps proxies empty) when ProxyHandler({}) is passed
            for h in opener.handlers:
                if isinstance(h, urllib.request.ProxyHandler):
                    self.assertEqual(h.proxies, {})
            # Verify no https_open override routes to evil-proxy
            self.assertFalse(any(getattr(h, "proxies", {}) for h in opener.handlers))

    def test_unapproved_or_unverified_targets_skipped(self):
        with tempfile.TemporaryDirectory() as td:
            pol = _make_policy(Path(td))
            lanes = {
                "fast": [
                    _target("off", "m0", enabled=False),
                    _target("unbilled", "m1", billing_verified_at=None),
                    _target("unrev", "m2", data_policy_reviewed=False),
                    _target("chatonly", "m3", allowed_data_categories=("chat",)),
                    _target("okp", "m4", allowed_data_categories=("chat", "memory")),
                ]
            }
            calls = []

            def http_fn(req, timeout_s, target):
                calls.append(target.provider)
                return _FakeResp(_chat_bytes("ready", model=target.model))

            r = Router(lanes, pol, key_fn=lambda k: "k", http_fn=http_fn)
            rp = RequestPolicy(
                approved_providers=frozenset({"off", "unbilled", "unrev", "chatonly", "okp"}),
                allowed_data_categories=frozenset({"chat", "memory"}),
            )
            res = r.ask([{"role": "user", "content": "hi"}], "fast", rp)
            self.assertTrue(res.ok)
            self.assertEqual(calls, ["okp"])

    def test_failover_on_429_timeout_404_5xx_and_distinct_categories(self):
        with tempfile.TemporaryDirectory() as td:
            pol = _make_policy(Path(td))
            lanes = {
                "fast": [
                    _target("p1", "m1"),
                    _target("p2", "m2"),
                    _target("p3", "m3"),
                    _target("p4", "m4"),
                    _target("p5", "m5"),
                ]
            }
            outcomes = {
                "p1": urllib.error.HTTPError("u", 429, "Too Many", {}, io.BytesIO(b"rate")),
                "p2": TimeoutError("timed out"),
                "p3": urllib.error.HTTPError("u", 404, "Not Found", {}, io.BytesIO(b"nope")),
                "p4": urllib.error.HTTPError("u", 503, "Unavailable", {}, io.BytesIO(b"down")),
                "p5": _FakeResp(_chat_bytes("OK final", model="m5")),
            }
            calls = []

            def http_fn(req, timeout_s, target):
                calls.append(target.provider)
                val = outcomes[target.provider]
                if isinstance(val, Exception):
                    raise val
                return val

            ledger_path = Path(td) / "ledger.jsonl"
            ledger = MetadataLedger(ledger_path, max_bytes=4096, max_backups=2)
            r = Router(lanes, pol, key_fn=lambda k: "secret_value_12345678", http_fn=http_fn, ledger=ledger)
            rp = RequestPolicy(frozenset({"p1", "p2", "p3", "p4", "p5"}), frozenset({"chat"}))
            res = r.ask([{"role": "user", "content": "secret prompt"}], "fast", rp)
            self.assertTrue(res.ok)
            self.assertEqual(res.provider, "p5")
            self.assertEqual(calls, ["p1", "p2", "p3", "p4", "p5"])
            self.assertEqual(len(res.fallback_from), 4)
            rows = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines()]
            cats = {row["provider"]: row["outcome"] for row in rows}
            self.assertEqual(cats["p1"], "rate_limit")
            self.assertEqual(cats["p2"], "timeout")
            self.assertEqual(cats["p3"], "not_found")
            self.assertEqual(cats["p4"], "server_error")
            self.assertEqual(cats["p5"], "ok")

    def test_auth_401_trips_longer_cooldown(self):
        with tempfile.TemporaryDirectory() as td:
            now = [1000.0]
            state = Path(td) / ".cooldowns.json"
            cb = CircuitBreaker(cooldown_s=60, max_cooldown_s=600, state_path=state, clock=lambda: now[0])
            cb.trip("p1:m1", "auth")
            self.assertTrue(cb.is_open("p1:m1"))
            now[0] += 120.0
            # Longer cooldown for auth (e.g. max_cooldown_s) keeps it open past normal 60s
            self.assertTrue(cb.is_open("p1:m1"))

    def test_model_slug_verbatim_and_headers_applied(self):
        with tempfile.TemporaryDirectory() as td:
            pol = _make_policy(Path(td))
            t = _target("openrouter", "openrouter/free", extra_headers={"X-Title": "ELORA-v2"})
            captured = {}

            def http_fn(req, timeout_s, target):
                captured["body"] = json.loads(req.data.decode("utf-8"))
                captured["headers"] = {k.lower(): v for k, v in req.header_items()}
                return _FakeResp(_chat_bytes("hi", model="openrouter/free"))

            r = Router({"fast": [t]}, pol, key_fn=lambda k: "sk-dummy", http_fn=http_fn)
            rp = RequestPolicy(frozenset({"openrouter"}), frozenset({"chat"}))
            res = r.ask([{"role": "user", "content": "hi"}], "fast", rp)
            self.assertTrue(res.ok)
            self.assertEqual(captured["body"]["model"], "openrouter/free")
            self.assertIn("user-agent", captured["headers"])
            self.assertEqual(captured["headers"]["x-title"], "ELORA-v2")

    def test_empty_content_without_tool_calls_fails_over(self):
        with tempfile.TemporaryDirectory() as td:
            pol = _make_policy(Path(td))
            lanes = {"fast": [_target("p1", "m1"), _target("p2", "m2")]}

            def http_fn(req, timeout_s, target):
                if target.provider == "p1":
                    return _FakeResp(
                        json.dumps(
                            {"choices": [{"message": {"role": "assistant", "content": None, "reasoning": "hmm"}}]}
                        ).encode("utf-8")
                    )
                return _FakeResp(_chat_bytes("answered", model="m2"))

            r = Router(lanes, pol, key_fn=lambda k: "k", http_fn=http_fn)
            rp = RequestPolicy(frozenset({"p1", "p2"}), frozenset({"chat"}))
            res = r.ask([{"role": "user", "content": "hi"}], "fast", rp)
            self.assertTrue(res.ok)
            self.assertEqual(res.provider, "p2")
            self.assertEqual(res.text, "answered")

    def test_valid_tool_calls_accepted_with_empty_content(self):
        with tempfile.TemporaryDirectory() as td:
            pol = _make_policy(Path(td))
            lanes = {
                "fast": [
                    _target("notools", "m1", supports_tools=False),
                    _target("withtools", "m2", supports_tools=True),
                ]
            }
            calls = []

            def http_fn(req, timeout_s, target):
                calls.append(target.provider)
                return _FakeResp(
                    _chat_bytes(
                        "",
                        model="m2",
                        tool_calls=[
                            {"id": "c1", "type": "function", "function": {"name": "files.read", "arguments": "{}"}}
                        ],
                    )
                )

            r = Router(lanes, pol, key_fn=lambda k: "k", http_fn=http_fn)
            rp = RequestPolicy(frozenset({"notools", "withtools"}), frozenset({"chat"}))
            res = r.ask(
                [{"role": "user", "content": "read"}],
                "fast",
                rp,
                tools=[{"type": "function", "function": {"name": "files.read"}}],
            )
            self.assertTrue(res.ok)
            self.assertEqual(calls, ["withtools"])
            self.assertEqual(len(res.tool_calls), 1)

            # Valid tool call must have dict function and str name; malformed shapes fail over
            lanes_bad = {"fast": [_target("bad1", "m1"), _target("bad2", "m2"), _target("good", "m3")]}

            def bad_shape_http(req, timeout_s, target):
                if target.provider == "bad1":
                    return _FakeResp(json.dumps({"choices": ["not-a-dict"]}).encode("utf-8"))
                if target.provider == "bad2":
                    return _FakeResp(
                        json.dumps({"choices": [{"message": {"role": "assistant", "tool_calls": ["oops"]}}]}).encode("utf-8")
                    )
                return _FakeResp(_chat_bytes("recovered"))

            r2 = Router(lanes_bad, pol, key_fn=lambda k: "k", http_fn=bad_shape_http)
            res2 = r2.ask([{"role": "user", "content": "hi"}], "fast", RequestPolicy(frozenset({"bad1", "bad2", "good"}), frozenset({"chat"})))
            self.assertTrue(res2.ok)
            self.assertEqual(res2.provider, "good")

    def test_oversized_and_bad_content_type_and_malformed_json_fail_over(self):
        with tempfile.TemporaryDirectory() as td:
            pol = _make_policy(Path(td))
            lanes = {
                "fast": [
                    _target("big", "m1", max_response_bytes=32),
                    _target("html", "m2"),
                    _target("badjson", "m3"),
                    _target("good", "m4"),
                ]
            }

            def http_fn(req, timeout_s, target):
                if target.provider == "big":
                    return _FakeResp(b"x" * 200)
                if target.provider == "html":
                    return _FakeResp(b"<html>cf</html>", content_type="text/html")
                if target.provider == "badjson":
                    return _FakeResp(b"{not-json")
                return _FakeResp(_chat_bytes("ok"))

            r = Router(lanes, pol, key_fn=lambda k: "k", http_fn=http_fn)
            rp = RequestPolicy(frozenset({"big", "html", "badjson", "good"}), frozenset({"chat"}))
            res = r.ask([{"role": "user", "content": "hi"}], "fast", rp)
            self.assertTrue(res.ok)
            self.assertEqual(res.provider, "good")

    def test_deadline_stops_failover(self):
        with tempfile.TemporaryDirectory() as td:
            pol = _make_policy(Path(td), deadline_s=0.05)
            lanes = {"fast": [_target("p1", "m1"), _target("p2", "m2")]}
            mono = [0.0]

            def http_fn(req, timeout_s, target):
                mono[0] += 1.0
                raise TimeoutError("slow")

            r = Router(lanes, pol, key_fn=lambda k: "k", http_fn=http_fn, mono_clock=lambda: mono[0])
            rp = RequestPolicy(frozenset({"p1", "p2"}), frozenset({"chat"}))
            res = r.ask([{"role": "user", "content": "hi"}], "fast", rp)
            self.assertFalse(res.ok)
            self.assertEqual(res.attempts, 1)
            self.assertEqual(res.outcome, "deadline_exceeded")

    def test_circuit_breaker_persists_clamps_and_recovers_corrupt(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / ".cooldowns.json"
            now = [1000.0]
            cb1 = CircuitBreaker(cooldown_s=60, max_cooldown_s=300, state_path=state, max_entries=2, clock=lambda: now[0])
            cb1.trip("a:1", "rate_limit")
            cb1.trip("b:1", "transient")
            cb1.trip("c:1", "transient")

            cb2 = CircuitBreaker(cooldown_s=60, max_cooldown_s=300, state_path=state, max_entries=2, clock=lambda: now[0])
            self.assertLessEqual(len(cb2._entries), 2)
            self.assertTrue(cb2.is_open("c:1"))

            # Absurd future expiry gets clamped to now + max_cooldown_s
            state.write_text(json.dumps({"z:1": now[0] + 9999999}), encoding="utf-8")
            cb3 = CircuitBreaker(cooldown_s=60, max_cooldown_s=300, state_path=state, clock=lambda: now[0])
            now[0] += 301.0
            self.assertFalse(cb3.is_open("z:1"))

            # Corrupt file recovers cleanly
            state.write_text("{corrupt", encoding="utf-8")
            cb4 = CircuitBreaker(cooldown_s=60, max_cooldown_s=300, state_path=state, clock=lambda: now[0])
            self.assertFalse(cb4.is_open("z:1"))

    def test_metadata_ledger_allowlist_rotation_and_threads(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "ledger.jsonl"
            ledger = MetadataLedger(path, max_bytes=350, max_backups=2)

            def worker(i: int):
                ledger.record(
                    request_id=f"r{i}",
                    lane="fast",
                    provider="coarena",
                    model="m",
                    outcome="ok",
                    latency_ms=10,
                    attempts=1,
                )

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
            for th in threads:
                th.start()
            for th in threads:
                th.join()

            all_files = sorted(Path(td).glob("ledger.jsonl*"))
            self.assertLessEqual(len(all_files), 3)  # active + 2 backups
            expected_keys = {"ts", "request_id", "lane", "provider", "model", "outcome", "latency_ms", "attempts"}
            for f in all_files:
                for line in f.read_text(encoding="utf-8").splitlines():
                    row = json.loads(line)
                    self.assertEqual(set(row.keys()), expected_keys)

            # Unwritable path does not crash
            bad_ledger = MetadataLedger(Path(td), max_bytes=100, max_backups=1)
            bad_ledger.record(
                request_id="x", lane="fast", provider="p", model="m", outcome="ok", latency_ms=1, attempts=1
            )

    def test_strip_thinking_edge_cases(self):
        self.assertEqual(strip_thinking("<think>draft</think>Final answer"), "Final answer")
        self.assertEqual(strip_thinking("<think>unclosed draft"), "<think>unclosed draft")
        self.assertEqual(strip_thinking("<think>a <think>b</think> c</think>Done"), "Done")
        self.assertEqual(strip_thinking("Use <think> literal tag"), "Use <think> literal tag")
        self.assertEqual(strip_thinking("<think>x</think>   "), "<think>x</think>")

    def test_redact_secrets_defense_in_depth(self):
        raw = "Bearer abcdef123456789012345 sk-1234567890abcdef nvapi-9876543210abcdef customVAL123456"
        red = redact_secrets(raw, extra_secrets=("customVAL123456",))
        for leak in ("abcdef123456789012345", "sk-1234567890abcdef", "nvapi-9876543210abcdef", "customVAL123456"):
            self.assertNotIn(leak, red)


if __name__ == "__main__":
    unittest.main()
