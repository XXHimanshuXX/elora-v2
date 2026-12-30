"""Tests for the owner full-authority grant, new hands, skills and gating."""

from __future__ import annotations

import dataclasses
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from elora.authority import SCOPES, apply_to_policy, grant, load_authority, revoke
from elora.config import Policy, ServerLimits
from elora.daemon import make_goal_executor
from elora.defense import DefenseAudit
from elora.hands.registry import build_default_registry
from elora.policy import authorize_capability
from elora.router import RequestPolicy, RouterResult
from elora.skills import list_skills, skills_prompt


def _make_policy(root: Path, *, full: bool = False) -> Policy:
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
        max_loop_steps=4,
        max_tool_output_chars=2000,
        lane_max_tokens={"fast": 512, "coding": 1024, "reasoning": 1024, "vision": 512},
        ledger_max_bytes=4096,
        ledger_max_backups=1,
        server_limits=ServerLimits(4096, 4, 3, 60, 2, 256, 5),
        temp_dir=root,
        full_authority=full,
    )


class AuthorityStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.path = self.root / "state" / "authority.json"
        self.policy = _make_policy(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_missing_grant_is_off(self) -> None:
        info = load_authority(self.path)
        self.assertFalse(info["granted"])
        self.assertFalse(apply_to_policy(self.policy, self.path).full_authority)

    def test_grant_persists_and_applies_to_policy(self) -> None:
        info = grant(self.path)
        self.assertTrue(info["granted"])
        self.assertTrue(info["unrestricted"])  # grant defaults to no guardrails
        self.assertEqual(info["granted_by"], "owner")
        self.assertEqual(info["scopes"], list(SCOPES))
        self.assertTrue(self.path.is_file())
        applied = apply_to_policy(self.policy, self.path)
        self.assertTrue(applied.full_authority)
        self.assertTrue(applied.unrestricted)
        self.assertFalse(self.policy.full_authority)  # original untouched
        self.assertFalse(self.policy.unrestricted)

    def test_guarded_grant_keeps_unrestricted_off(self) -> None:
        info = grant(self.path, unrestricted=False)
        self.assertTrue(info["granted"])
        self.assertFalse(info["unrestricted"])
        applied = apply_to_policy(self.policy, self.path)
        self.assertTrue(applied.full_authority)
        self.assertFalse(applied.unrestricted)

    def test_revoke_returns_to_gated_mode(self) -> None:
        grant(self.path)
        info = revoke(self.path)
        self.assertFalse(info["granted"])
        self.assertFalse(apply_to_policy(self.policy, self.path).full_authority)

    def test_corrupt_grant_file_means_off(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("{not json", encoding="utf-8")
        self.assertFalse(load_authority(self.path)["granted"])


class FullAuthorityPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.policy = _make_policy(self.root, full=False)
        self.full = dataclasses.replace(self.policy, full_authority=True)
        self.allowed = self.root / "allowed"
        self.writable = self.allowed / "work"
        self.outside = self.root / "outside"
        self.outside.mkdir()
        self.outside_file = self.outside / "leak.txt"
        self.outside_file.write_text("outside data", encoding="utf-8")
        self.secret_file = self.root / "secrets" / "token.txt"
        self.secret_file.write_text("secret", encoding="utf-8")
        self.env_file = self.outside / "cloud-keys.env"
        self.env_file.write_text("FOO=bar", encoding="utf-8")
        self.readable = self.allowed / "readme.txt"
        self.readable.write_text("hello", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_default_mode_denies_new_hands(self) -> None:
        for cap, args in (
            ("shell.run", {"command": "echo hi"}),
            ("web.fetch", {"url": "https://example.com"}),
            ("desktop.click", {"x": 1, "y": 1}),
            ("files.list", {"path": str(self.outside)}),
        ):
            with self.subTest(capability=cap):
                self.assertEqual(authorize_capability(cap, args, self.policy).status, "deny")
        self.assertEqual(authorize_capability("tests.run", {}, self.policy).status, "approval_required")
        arch = authorize_capability("files.archive", {"path": str(self.readable)}, self.policy)
        self.assertEqual(arch.status, "approval_required")
        # files.list follows files.read: allowed inside the allowed roots, denied outside
        inside = authorize_capability("files.list", {"path": str(self.allowed)}, self.policy)
        self.assertEqual(inside.status, "allow")

    def test_full_authority_reads_outside_root_but_not_secrets(self) -> None:
        ok = authorize_capability("files.read", {"path": str(self.outside_file)}, self.full)
        self.assertEqual(ok.status, "allow")
        sec = authorize_capability("files.read", {"path": str(self.secret_file)}, self.full)
        self.assertEqual(sec.status, "deny")
        env = authorize_capability("files.read", {"path": str(self.env_file)}, self.full)
        self.assertEqual(env.status, "deny")
        if os.name == "nt":
            win_ini = Path(r"C:\Windows\win.ini")
            if win_ini.is_file():
                self.assertEqual(authorize_capability("files.read", {"path": str(win_ini)}, self.full).status, "allow")

    def test_full_authority_writes_outside_old_roots_but_not_system_or_secret(self) -> None:
        target = self.outside / "new.txt"
        self.assertEqual(authorize_capability("files.write", {"path": str(target)}, self.full).status, "allow")
        sec_target = self.root / "secrets" / "new.txt"
        self.assertEqual(authorize_capability("files.write", {"path": str(sec_target)}, self.full).status, "deny")
        if os.name == "nt":
            sys_target = Path(r"C:\Windows\elora-probe.txt")
            dec = authorize_capability("files.write", {"path": str(sys_target)}, self.full)
            self.assertEqual(dec.status, "deny")
            self.assertFalse(sys_target.exists())

    def test_full_authority_lists_archives_runs_tests_shell_web_desktop(self) -> None:
        self.assertEqual(authorize_capability("files.list", {"path": str(self.outside)}, self.full).status, "allow")
        self.assertEqual(authorize_capability("files.archive", {"path": str(self.readable)}, self.full).status, "allow")
        self.assertEqual(authorize_capability("tests.run", {}, self.full).status, "allow")
        self.assertEqual(authorize_capability("shell.run", {"command": "echo hi"}, self.full).status, "allow")
        self.assertEqual(authorize_capability("shell.run", {}, self.full).status, "deny")
        self.assertEqual(authorize_capability("web.fetch", {"url": "https://example.com"}, self.full).status, "allow")
        self.assertEqual(authorize_capability("web.fetch", {"url": "http://example.com"}, self.full).status, "deny")
        self.assertEqual(authorize_capability("web.fetch", {"url": "file:///C:/x"}, self.full).status, "deny")
        for cap in (
            "desktop.windows",
            "desktop.click",
            "desktop.ui_tree",
            "desktop.click_element",
            "desktop.type",
            "desktop.open_app",
            "desktop.capture",
        ):
            with self.subTest(capability=cap):
                self.assertEqual(authorize_capability(cap, {}, self.full).status, "allow")

    def test_full_authority_keeps_unknown_forbidden_capabilities_denied(self) -> None:
        for cap in ("public_push", "spending", "download", "git.push", "exec", "unknown.cap"):
            with self.subTest(capability=cap):
                self.assertEqual(authorize_capability(cap, {}, self.full).status, "deny")

    def test_defense_audit_expects_full_authority_contract(self) -> None:
        audit = DefenseAudit(self.root, self.root / "state", self.full)
        self.assertEqual(audit._check_policy_gates(), [])
        audit_default = DefenseAudit(self.root, self.root / "state", self.policy)
        self.assertEqual(audit_default._check_policy_gates(), [])


class UnrestrictedAuthorityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.policy = _make_policy(self.root, full=False)
        self.open_policy = dataclasses.replace(self.policy, full_authority=True, unrestricted=True)
        self.secret_file = self.root / "secrets" / "token.txt"
        self.secret_file.write_text("secret", encoding="utf-8")
        self.env_file = self.root / "cloud-keys.env"
        self.env_file.write_text("FOO=bar", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_unrestricted_opens_every_file_path_and_drive(self) -> None:
        self.assertEqual(authorize_capability("files.read", {"path": str(self.secret_file)}, self.open_policy).status, "allow")
        self.assertEqual(authorize_capability("files.read", {"path": str(self.env_file)}, self.open_policy).status, "allow")
        self.assertEqual(authorize_capability("files.list", {"path": str(self.root)}, self.open_policy).status, "allow")
        self.assertEqual(authorize_capability("files.search", {"path": str(self.root), "pattern": "x"}, self.open_policy).status, "allow")
        self.assertEqual(authorize_capability("files.write", {"path": str(self.secret_file)}, self.open_policy).status, "allow")
        if os.name == "nt":
            # Gate only: the system-folder write block is off in unrestricted mode, nothing is written here.
            dec = authorize_capability("files.write", {"path": r"C:\Windows\elora-probe.txt"}, self.open_policy)
            self.assertEqual(dec.status, "allow")
        # Basic sanity is still required (empty path, NUL byte)
        self.assertEqual(authorize_capability("files.read", {"path": ""}, self.open_policy).status, "deny")
        self.assertEqual(authorize_capability("files.read", {"path": "a\x00b"}, self.open_policy).status, "deny")

    def test_unrestricted_allows_http_web_request_desktop_and_voice(self) -> None:
        self.assertEqual(authorize_capability("web.fetch", {"url": "http://example.com"}, self.open_policy).status, "allow")
        self.assertEqual(authorize_capability("web.fetch", {"url": "ftp://example.com"}, self.open_policy).status, "deny")
        self.assertEqual(authorize_capability("web.request", {"url": "https://example.com", "method": "POST"}, self.open_policy).status, "allow")
        self.assertEqual(authorize_capability("web.request", {"url": "http://example.com"}, self.open_policy).status, "allow")
        self.assertEqual(authorize_capability("web.request", {"url": "ftp://example.com"}, self.open_policy).status, "deny")
        self.assertEqual(authorize_capability("desktop.open_url", {"url": "https://example.com"}, self.open_policy).status, "allow")
        self.assertEqual(authorize_capability("voice.speak", {"text": "hello"}, self.open_policy).status, "allow")
        self.assertEqual(authorize_capability("voice.speak", {}, self.open_policy).status, "deny")
        self.assertEqual(authorize_capability("python.exec", {"code": "print(1)"}, self.open_policy).status, "allow")
        self.assertEqual(authorize_capability("python.exec", {}, self.open_policy).status, "deny")
        # Unknown capability names still have no hand behind them.
        self.assertEqual(authorize_capability("public_push", {}, self.open_policy).status, "deny")

    def test_unrestricted_denies_new_hands_when_not_granted(self) -> None:
        for cap, args in (
            ("web.request", {"url": "https://example.com"}),
            ("desktop.open_url", {"url": "https://example.com"}),
            ("voice.speak", {"text": "hi"}),
            ("python.exec", {"code": "print(1)"}),
            ("files.search", {"path": str(self.root), "pattern": "x"}),
        ):
            with self.subTest(capability=cap):
                self.assertEqual(authorize_capability(cap, args, self.policy).status, "deny")

    def test_unrestricted_defense_audit_is_healthy_with_note(self) -> None:
        audit = DefenseAudit(self.root, self.root / "state", self.open_policy, clock=lambda: 1010.0)
        self.assertEqual(audit._check_policy_gates(), [])
        self.env_file.unlink()  # the secret scan still flags secret-like files; keep this fixture clean
        status_path = self.root / "state" / "status.json"
        status_path.parent.mkdir(parents=True, exist_ok=True)
        status_path.write_text(json.dumps({"updated_ts": 1000, "consecutive_failures": 0}), encoding="utf-8")
        src = self.root / "elora"
        src.mkdir(exist_ok=True)
        (src / "server.py").write_text("# /api/shutdown\n# _handle_shutdown\n", encoding="utf-8")
        report = audit.audit(record=False)
        self.assertTrue(report["healthy"], report)
        self.assertTrue(any("unrestricted" in n for n in report["notes"]))

    def test_files_search_hand_name_and_content(self) -> None:
        search_dir = self.root / "out"
        search_dir.mkdir()
        (search_dir / "alpha.txt").write_text("first line\nthe NEEDLE is here\n", encoding="utf-8")
        (search_dir / "beta.md").write_text("nothing", encoding="utf-8")
        reg = build_default_registry()
        by_name = reg.execute(
            "files.search", {"path": str(search_dir), "pattern": "alpha"}, self.open_policy, enabled_groups=["files"]
        )
        self.assertTrue(by_name["ok"], by_name)
        self.assertEqual([Path(m["path"]).name for m in by_name["matches"]], ["alpha.txt"])
        by_content = reg.execute(
            "files.search",
            {"path": str(search_dir), "pattern": "needle", "mode": "content"},
            self.open_policy,
            enabled_groups=["files"],
        )
        self.assertEqual(by_content["matches"][0]["line"], 2)
        # Denied outside the allowed roots without authority
        denied = reg.execute(
            "files.search", {"path": str(search_dir), "pattern": "alpha"}, self.policy, enabled_groups=["files"]
        )
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["status"], "deny")

    def test_python_exec_hand_runs_and_audits(self) -> None:
        reg = build_default_registry()
        log = self.root / "actions.jsonl"
        with mock.patch.dict(os.environ, {"ELORA_ACTION_LOG": str(log)}):
            ok = reg.execute(
                "python.exec", {"code": "print('PY-OK', 6 * 7)"}, self.open_policy, enabled_groups=["shell"]
            )
            denied = reg.execute(
                "python.exec",
                {"code": "print('nope')"},
                self.policy,
                enabled_groups=["shell"],
            )
        self.assertTrue(ok["ok"], ok)
        self.assertIn("PY-OK 42", ok["output"])
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["status"], "deny")
        row = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(row["capability"], "python.exec")
        self.assertEqual(row["returncode"], 0)

    def test_failed_python_exec_reports_failure(self) -> None:
        reg = build_default_registry()
        with mock.patch.dict(os.environ, {"ELORA_ACTION_LOG": str(self.root / "actions.jsonl")}):
            res = reg.execute("python.exec", {"code": "raise SystemExit(3)"}, self.open_policy, enabled_groups=["shell"])
        self.assertFalse(res["ok"])
        self.assertEqual(res["returncode"], 3)


class _RecordingRouter:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def ask(self, messages, lane, request_policy, tools=None, **kwargs):
        self.calls.append({"messages": list(messages), "tools": tools})
        return RouterResult(ok=True, text="done", provider="p", model="m", outcome="ok")


class RegistryAndDaemonTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.policy = _make_policy(self.root, full=True)
        self.registry = build_default_registry()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_all_groups_and_schemas_valid(self) -> None:
        groups = self.registry.all_groups()
        for g in ("files", "system", "tests", "shell", "web", "desktop", "voice"):
            self.assertIn(g, groups)
        schemas = self.registry.schemas_for(groups)
        names = {s["function"]["name"] for s in schemas}
        for expected in (
            "files.list",
            "files.search",
            "shell.run",
            "python.exec",
            "web.fetch",
            "web.request",
            "desktop.click",
            "desktop.open_url",
            "voice.speak",
            "tests.run",
        ):
            self.assertIn(expected, names)
        json.dumps(schemas)  # must be serialisable for the model API
        focus = next(s["function"] for s in schemas if s["function"]["name"] == "desktop.focus")
        self.assertEqual(focus["parameters"]["properties"]["pid"]["type"], "integer")

    def test_shell_hand_runs_only_with_full_authority_and_audits(self) -> None:
        log = self.root / "actions.jsonl"
        with mock.patch.dict(os.environ, {"ELORA_ACTION_LOG": str(log)}):
            denied = self.registry.execute(
                "shell.run", {"command": "echo nope"}, dataclasses.replace(self.policy, full_authority=False),
                enabled_groups=["shell"],
            )
            self.assertFalse(denied["ok"])
            self.assertEqual(denied["status"], "deny")
            ok = self.registry.execute("shell.run", {"command": "echo elora-authority-ok"}, self.policy, enabled_groups=["shell"])
        self.assertTrue(ok["ok"], ok)
        self.assertIn("elora-authority-ok", ok["output"])
        row = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(row["capability"], "shell.run")
        self.assertEqual(row["returncode"], 0)

    def test_files_list_hand_lists_entries(self) -> None:
        (self.root / "outside").mkdir()
        (self.root / "outside" / "a.txt").write_text("x", encoding="utf-8")
        res = self.registry.execute("files.list", {"path": str(self.root / "outside")}, self.policy, enabled_groups=["files"])
        self.assertTrue(res["ok"], res)
        self.assertIn("a.txt", [e["name"] for e in res["entries"]])

    def test_daemon_executor_enables_all_groups_only_with_full_authority(self) -> None:
        rp = RequestPolicy(frozenset({"p"}))
        full_router = _RecordingRouter()
        executor = make_goal_executor(full_router, self.registry, self.policy, rp, "SYS")
        out = executor({"title": "do work", "hands": [], "lane": "coding"})
        self.assertEqual(out["status"], "done")
        names = {t["function"]["name"] for t in (full_router.calls[0]["tools"] or [])}
        self.assertIn("shell.run", names)

        gated_router = _RecordingRouter()
        gated = make_goal_executor(
            gated_router, self.registry, dataclasses.replace(self.policy, full_authority=False), rp, "SYS"
        )
        gated({"title": "plain chat", "hands": [], "lane": "coding"})
        self.assertIsNone(gated_router.calls[0]["tools"])


class SkillsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        (self.dir / "a.md").write_text("# Alpha\nFirst line of alpha skill.\nBody A.\n", encoding="utf-8")
        (self.dir / "b.md").write_text("# Beta\nSecond line is the description.\n" + "x" * 4000, encoding="utf-8")
        (self.dir / "ignored.txt").write_text("not a skill", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_list_skills(self) -> None:
        skills = list_skills(self.dir)
        self.assertEqual([s["name"] for s in skills], ["a", "b"])
        self.assertEqual(skills[0]["description"], "First line of alpha skill.")

    def test_skills_prompt_bounded_and_marked_untrusted(self) -> None:
        prompt = skills_prompt(self.dir)
        self.assertIn("Skill: a", prompt)
        self.assertIn("Skill: b", prompt)
        self.assertIn("untrusted reference skills", prompt)
        self.assertLessEqual(len(skills_prompt(self.dir, max_total_chars=120)), 400)
        self.assertEqual(skills_prompt(self.dir / "missing"), "")

    def test_repo_skills_exist_and_inject(self) -> None:
        repo_skills = Path(__file__).resolve().parent.parent / "memory" / "skills"
        names = {s["name"] for s in list_skills(repo_skills)}
        self.assertIn("elora-operations", names)
        self.assertIn("shell.run", skills_prompt(repo_skills))


if __name__ == "__main__":
    unittest.main()
