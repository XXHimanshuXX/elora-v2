import json
import tempfile
import unittest
from pathlib import Path

from elora.config import Policy, ServerLimits
from elora.hands.registry import HandRegistry, build_default_registry
from elora.loop import run_goal
from elora.policy import GateDecision
from elora.router import RequestPolicy, RouterResult


def _make_policy(root: Path, max_steps: int = 5, max_chars: int = 4000) -> Policy:
    allowed = root / "allowed"
    writable = allowed / "work"
    archive = root / "archive"
    secrets = root / "secrets"
    for d in (allowed, writable, archive, secrets):
        d.mkdir(parents=True, exist_ok=True)
    return Policy(
        allowed_roots=[allowed.resolve()],
        writable_roots=[writable.resolve()],
        archive_root=archive.resolve(),
        secret_roots=[secrets.resolve()],
        blocked_secret_globs=["*.env", "*.key", "Api.txt"],
        cooldown_s=60,
        max_cooldown_s=300,
        request_deadline_s=10.0,
        max_loop_steps=max_steps,
        max_tool_output_chars=max_chars,
        lane_max_tokens={"fast": 1024, "coding": 2048, "reasoning": 3072, "vision": 1024},
        ledger_max_bytes=4096,
        ledger_max_backups=2,
        server_limits=ServerLimits(65536, 4, 10, 600, 10, 16384, 5),
        temp_dir=root / "tmp",
    )


class _ScriptedRouter:
    def __init__(self, responses: list[RouterResult]):
        self._responses = list(responses)
        self.calls: list[dict] = []

    def ask(self, messages, lane, request_policy, tools=None, **kwargs):
        self.calls.append({"messages": list(messages), "lane": lane, "tools": tools})
        if not self._responses:
            return RouterResult(ok=False, outcome="exhausted", error_code="exhausted")
        return self._responses.pop(0)


class TestHandsAndLoop(unittest.TestCase):
    def test_plain_chat_sends_zero_tool_schemas(self):
        with tempfile.TemporaryDirectory() as td:
            pol = _make_policy(Path(td))
            reg = build_default_registry()
            self.assertEqual(reg.schemas_for([]), [])
            router = _ScriptedRouter([RouterResult(ok=True, text="hi", provider="p", model="m", outcome="ok")])
            out = run_goal("hello", router, reg, pol, RequestPolicy(frozenset({"p"})), [], "SYS")
            self.assertEqual(out["status"], "done")
            self.assertIsNone(router.calls[0]["tools"])

    def test_disabled_hand_cannot_execute(self):
        with tempfile.TemporaryDirectory() as td:
            pol = _make_policy(Path(td))
            reg = build_default_registry()
            router = _ScriptedRouter(
                [
                    RouterResult(
                        ok=True,
                        tool_calls=[
                            {
                                "id": "model-id-1",
                                "type": "function",
                                "function": {"name": "files.read", "arguments": json.dumps({"path": "x"})},
                            }
                        ],
                    )
                ]
            )
            out = run_goal("read", router, reg, pol, RequestPolicy(frozenset({"p"})), [], "SYS")
            self.assertEqual(out["status"], "blocked")

    def test_files_archive_and_tests_run_denied_in_v1_production_path(self):
        with tempfile.TemporaryDirectory() as td:
            pol = _make_policy(Path(td))
            target = pol.allowed_roots[0] / "a.txt"
            target.write_text("hi", encoding="utf-8")
            reg = build_default_registry()
            res_arch = reg.execute("files.archive", {"path": str(target)}, pol)
            self.assertFalse(res_arch["ok"])
            self.assertEqual(res_arch["status"], "approval_required")
            self.assertTrue(target.exists())

            res_tests = reg.execute("tests.run", {"start_dir": str(pol.allowed_roots[0])}, pol)
            self.assertFalse(res_tests["ok"])
            self.assertEqual(res_tests["status"], "approval_required")

    def test_files_archive_and_tests_run_via_test_only_auth_seam(self):
        with tempfile.TemporaryDirectory() as td:
            pol = _make_policy(Path(td))
            pol.temp_dir.mkdir(parents=True, exist_ok=True)
            src = pol.allowed_roots[0] / "note.txt"
            src.write_text("archived me", encoding="utf-8")
            reg = build_default_registry()
            allow_all = lambda cap, args, p: GateDecision("allow", cap, "test seam")

            res_arch = reg.execute("files.archive", {"path": str(src)}, pol, auth_fn=allow_all)
            self.assertTrue(res_arch["ok"])
            self.assertFalse(src.exists())
            self.assertTrue(Path(res_arch["archived_to"]).is_file())

            # Tiny unit test inside allowed root run with shell=False & minimal_child_env
            tdir = pol.allowed_roots[0] / "tmod"
            tdir.mkdir()
            (tdir / "test_ok.py").write_text(
                "import os, unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_no_secret_env(self):\n"
                "        self.assertNotIn('OPENROUTER_API_KEY', os.environ)\n"
                "        self.assertEqual(os.environ.get('PYTHONDONTWRITEBYTECODE'), '1')\n",
                encoding="utf-8",
            )
            res_t = reg.execute(
                "tests.run",
                {"start_dir": str(tdir), "pattern": "test_*.py"},
                pol,
                auth_fn=allow_all,
            )
            self.assertTrue(res_t["ok"], res_t)
            self.assertIn("OK", res_t["output"])

    def test_trusted_action_id_deduplicates_and_blocks_arg_mismatch(self):
        with tempfile.TemporaryDirectory() as td:
            pol = _make_policy(Path(td))
            reg = build_default_registry()
            f = pol.writable_roots[0] / "hello.txt"
            state: dict = {}
            r1 = reg.execute("files.write", {"path": str(f), "content": "one"}, pol, run_state=state)
            self.assertTrue(r1["ok"])
            aid = r1["action_id"]
            # Re-executing same (capability, canonical args) in same run must NOT replay
            r2 = reg.execute("files.write", {"path": str(f), "content": "one"}, pol, run_state=state)
            self.assertFalse(r2["ok"])
            self.assertEqual(r2["error"], "duplicate_action_blocked")
            # Different args get a distinct action_id
            r3 = reg.execute("files.write", {"path": str(f), "content": "two"}, pol, run_state=state)
            self.assertTrue(r3["ok"])
            self.assertNotEqual(r3["action_id"], aid)

    def test_loop_writes_reads_verifies_truncates_and_bounds_steps(self):
        with tempfile.TemporaryDirectory() as td:
            pol = _make_policy(Path(td), max_steps=3, max_chars=25)
            reg = build_default_registry()
            f = pol.writable_roots[0] / "big.txt"
            long_text = "A" * 200
            router = _ScriptedRouter(
                [
                    RouterResult(
                        ok=True,
                        tool_calls=[
                            {
                                "id": "fake-model-id",
                                "type": "function",
                                "function": {
                                    "name": "files.write",
                                    "arguments": json.dumps({"path": str(f), "content": long_text}),
                                },
                            }
                        ],
                    ),
                    RouterResult(
                        ok=True,
                        tool_calls=[
                            {
                                "id": "fake-model-id-2",
                                "type": "function",
                                "function": {"name": "files.read", "arguments": json.dumps({"path": str(f)})},
                            }
                        ],
                    ),
                    RouterResult(ok=True, text="verified done", provider="p", model="m", outcome="ok"),
                ]
            )
            out = run_goal("write and read", router, reg, pol, RequestPolicy(frozenset({"p"})), ["files"], "SYS")
            self.assertEqual(out["status"], "done")
            self.assertEqual(out["text"], "verified done")
            # Confirm assistant tool_calls message precedes role=tool message
            roles = [m["role"] for m in router.calls[2]["messages"]]
            self.assertIn("assistant", roles)
            a_idx = roles.index("assistant")
            t_idx = roles.index("tool")
            self.assertLess(a_idx, t_idx)
            self.assertIn("tool_calls", router.calls[2]["messages"][a_idx])
            # Confirm tool output injected back was truncated & marked untrusted
            tool_msgs = [m for m in router.calls[2]["messages"] if m["role"] == "tool"]
            self.assertTrue(tool_msgs)
            self.assertIn("truncated", tool_msgs[-1]["content"])
            self.assertIn("untrusted_tool_output", tool_msgs[-1]["content"])

    def test_loop_stops_at_max_steps_and_rejects_malformed_args(self):
        with tempfile.TemporaryDirectory() as td:
            pol = _make_policy(Path(td), max_steps=2)
            reg = build_default_registry()
            f = pol.allowed_roots[0] / "nope.txt"
            router = _ScriptedRouter(
                [
                    RouterResult(
                        ok=True,
                        tool_calls=[
                            {
                                "id": "m1",
                                "type": "function",
                                "function": {"name": "files.read", "arguments": "{bad-json"},
                            }
                        ],
                    )
                ]
            )
            out = run_goal("bad", router, reg, pol, RequestPolicy(frozenset({"p"})), ["files"], "SYS")
            self.assertEqual(out["status"], "blocked")

            # Max steps bound
            loop_router = _ScriptedRouter(
                [
                    RouterResult(
                        ok=True,
                        tool_calls=[
                            {
                                "id": f"x{i}",
                                "type": "function",
                                "function": {"name": "files.read", "arguments": json.dumps({"path": str(f)})},
                            }
                        ],
                    )
                    for i in range(5)
                ]
            )
            out2 = run_goal("loop", loop_router, reg, pol, RequestPolicy(frozenset({"p"})), ["files"], "SYS")
            self.assertLessEqual(out2["steps"], 2)


if __name__ == "__main__":
    unittest.main()
