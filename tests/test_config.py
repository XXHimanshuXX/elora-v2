import json
import tempfile
import unittest
from pathlib import Path

from elora.config import (
    load_lanes,
    load_policy,
    resolve_key,
    validate_extra_headers,
    validate_provider_url,
)
from elora.persona import build_system_prompt


class TestConfigAndValidation(unittest.TestCase):
    def test_validate_provider_url_accepts_clean_https(self):
        self.assertEqual(
            validate_provider_url("https://api.example.com/v1"),
            "https://api.example.com/v1",
        )
        self.assertEqual(
            validate_provider_url("https://api.example.com/v1/"),
            "https://api.example.com/v1",
        )

    def test_validate_provider_url_rejects_http_creds_query_fragment(self):
        bad_urls = [
            "http://api.example.com/v1",
            "https://user:pass@api.example.com/v1",
            "https://api.example.com/v1?key=abc",
            "https://api.example.com/v1#frag",
            "https://",
            "ftp://api.example.com/v1",
            "",
        ]
        for url in bad_urls:
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    validate_provider_url(url)

    def test_validate_extra_headers_allowlist_blocks_sensitive_headers(self):
        ok = validate_extra_headers({"HTTP-Referer": "https://local.test", "X-Title": "ELORA"})
        self.assertEqual(ok["HTTP-Referer"], "https://local.test")
        for header in (
            "Authorization",
            "authorization",
            "Host",
            "Cookie",
            "Proxy-Authorization",
            "Content-Length",
            "Transfer-Encoding",
            "X-Evil-Header",
        ):
            with self.subTest(header=header):
                with self.assertRaises(ValueError):
                    validate_extra_headers({header: "bad"})

    def test_validate_extra_headers_rejects_crlf_injection(self):
        with self.assertRaises(ValueError):
            validate_extra_headers({"X-Title": "ELORA\r\nAuthorization: Bearer evil"})

    def test_load_lanes_accepts_valid_and_rejects_bad_targets(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "lanes.json"
            p.write_text(
                json.dumps(
                    {
                        "fast": [
                            {
                                "provider": "coarena",
                                "base_url": "https://coarena.ai/api/v1",
                                "key_env": "ELORA_COARENA_API_KEY",
                                "model": "deepseek-v4-1-flash-1017",
                                "timeout_s": 10,
                                "enabled": False,
                                "billing_verified_at": None,
                                "data_policy_reviewed": False,
                                "allowed_data_categories": ["chat"],
                                "supports_tools": False,
                                "capabilities": ["chat"],
                                "max_response_bytes": 1048576,
                                "allow_env_proxy": False,
                                "extra_headers": {},
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            lanes = load_lanes(p)
            self.assertEqual(len(lanes["fast"]), 1)
            t = lanes["fast"][0]
            self.assertEqual(t.model, "deepseek-v4-1-flash-1017")
            self.assertFalse(t.enabled)
            self.assertFalse(t.allow_env_proxy)

            # Reject negative timeout
            bad = json.loads(p.read_text(encoding="utf-8"))
            bad["fast"][0]["timeout_s"] = -1
            p.write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_lanes(p)

            # Reject duplicate targets in same lane
            dup = json.loads(p.read_text(encoding="utf-8"))
            dup["fast"][0]["timeout_s"] = 10
            dup["fast"].append(dict(dup["fast"][0]))
            p.write_text(json.dumps(dup), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_lanes(p)

            # Reject secret-like values in key_env
            sec = json.loads(p.read_text(encoding="utf-8"))
            sec["fast"][0]["key_env"] = "sk-1234567890abcdefghij"
            p.write_text(json.dumps(sec), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_lanes(p)

    def test_load_policy_allows_containment_and_blocks_c_writable(self):
        base_tmp = Path(r"D:\Developer\Caches\temp") if Path(r"D:\Developer\Caches\temp").exists() else None
        with tempfile.TemporaryDirectory(dir=base_tmp) as td:
            root = Path(td)
            allowed = root / "workspace"
            writable = allowed / "notes"
            archive = root / "archive"
            secrets = root / "secrets"
            for d in (allowed, writable, archive, secrets):
                d.mkdir(parents=True, exist_ok=True)
            p = root / "policy.json"
            data = {
                "allowed_roots": [str(allowed)],
                "writable_roots": [str(writable)],
                "archive_root": str(archive),
                "secret_roots": [str(secrets)],
                "blocked_secret_globs": ["*.env", "*.key", "Api.txt"],
                "cooldown_s": 120,
                "max_cooldown_s": 3600,
                "request_deadline_s": 25,
                "max_loop_steps": 6,
                "max_tool_output_chars": 4000,
                "lane_max_tokens": {"fast": 1024, "coding": 2048, "reasoning": 3072, "vision": 1024},
                "ledger_max_bytes": 1048576,
                "ledger_max_backups": 3,
                "server_limits": {
                    "max_body_bytes": 65536,
                    "max_threads": 8,
                    "max_sessions": 20,
                    "session_idle_ttl_s": 1800,
                    "max_history_turns": 10,
                    "max_history_bytes": 32768,
                    "read_timeout_s": 10,
                },
            }
            p.write_text(json.dumps(data), encoding="utf-8")
            pol = load_policy(p)
            self.assertEqual(pol.writable_roots, [writable.resolve()])

            # Reject writable root outside allowed_roots
            bad = dict(data, writable_roots=[str(root / "outside")])
            (root / "outside").mkdir(exist_ok=True)
            p.write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_policy(p)

            # Reject C:\ writable root
            bad_c = dict(data, writable_roots=[r"C:\Temp"])
            p.write_text(json.dumps(bad_c), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_policy(p)

    def test_build_system_prompt_ordering_and_no_memory(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            persona = root / "persona.md"
            profile = root / "profile.md"
            persona.write_text("You are ELORA.", encoding="utf-8")
            profile.write_text("User studies GATE 2028.", encoding="utf-8")

            with_mem = build_system_prompt(persona, profile, skill_text="Use TDD.", include_memory=True)
            self.assertLess(with_mem.index("You are ELORA."), with_mem.index("GATE 2028"))
            self.assertLess(with_mem.index("GATE 2028"), with_mem.index("Use TDD."))

            no_mem = build_system_prompt(persona, profile, skill_text="Use TDD.", include_memory=False)
            self.assertIn("You are ELORA.", no_mem)
            self.assertNotIn("GATE 2028", no_mem)
            self.assertIn("Use TDD.", no_mem)

    def test_resolve_key_checks_env_then_secrets_dir(self):
        with tempfile.TemporaryDirectory() as td:
            sec = Path(td)
            (sec / "test_key_file").write_text("dummy_val\n", encoding="utf-8")
            self.assertEqual(
                resolve_key("TEST_KEY_FILE", env={}, secrets_dir=sec),
                "dummy_val",
            )
            self.assertEqual(
                resolve_key("TEST_KEY_FILE", env={"TEST_KEY_FILE": "from_env"}, secrets_dir=sec),
                "from_env",
            )
            self.assertIsNone(resolve_key("NONEXISTENT_KEY_XYZ", env={}, secrets_dir=sec))


if __name__ == "__main__":
    unittest.main()
