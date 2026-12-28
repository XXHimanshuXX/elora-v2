import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from elora.config import Policy, ServerLimits
from elora.policy import (
    GateDecision,
    authorize_capability,
    minimal_child_env,
    validate_path,
)


def _make_policy(
    allowed_roots: list[Path],
    writable_roots: list[Path],
    archive_root: Path,
    secret_roots: list[Path],
    blocked_secret_globs: list[str] | None = None,
    temp_dir: Path | None = None,
) -> Policy:
    return Policy(
        allowed_roots=allowed_roots,
        writable_roots=writable_roots,
        archive_root=archive_root,
        secret_roots=secret_roots,
        blocked_secret_globs=blocked_secret_globs
        if blocked_secret_globs is not None
        else ["*.env", "*.key", "*.pem", "Api.txt", "credentials*"],
        cooldown_s=120,
        max_cooldown_s=3600,
        request_deadline_s=30.0,
        max_loop_steps=6,
        max_tool_output_chars=4000,
        lane_max_tokens={"fast": 1024, "coding": 2048, "reasoning": 3072, "vision": 1024},
        ledger_max_bytes=1048576,
        ledger_max_backups=3,
        server_limits=ServerLimits(
            max_body_bytes=65536,
            max_threads=8,
            max_sessions=20,
            session_idle_ttl_s=1800,
            max_history_turns=10,
            max_history_bytes=32768,
            read_timeout_s=10,
        ),
        temp_dir=temp_dir or Path(r"D:\Developer\Caches\temp"),
    )


class TestPolicy(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.allowed = self.root / "allowed"
        self.writable = self.allowed / "notes"
        self.readonly_dir = self.allowed / "readonly"
        self.outside = self.root / "outside"
        self.archive = self.root / "archive"
        self.secret_dir = self.allowed / "secrets"
        self.temp_dir = self.root / "temp"

        for d in (
            self.allowed,
            self.writable,
            self.readonly_dir,
            self.outside,
            self.archive,
            self.secret_dir,
            self.temp_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

        self.policy = _make_policy(
            allowed_roots=[self.allowed],
            writable_roots=[self.writable],
            archive_root=self.archive,
            secret_roots=[self.secret_dir],
            temp_dir=self.temp_dir,
        )

        self.readable_file = self.readonly_dir / "readme.txt"
        self.readable_file.write_text("hello", encoding="utf-8")

        self.writable_file = self.writable / "note.md"
        self.writable_file.write_text("note", encoding="utf-8")

        self.outside_file = self.outside / "leak.txt"
        self.outside_file.write_text("nope", encoding="utf-8")

        self.secret_root_file = self.secret_dir / "token.txt"
        self.secret_root_file.write_text("secret", encoding="utf-8")

        self.env_file = self.allowed / "cloud-keys.env"
        self.env_file.write_text("FOO=bar", encoding="utf-8")

        self.api_file = self.allowed / "api.txt"
        self.api_file.write_text("key", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_gate_decision_validates_status(self):
        d = GateDecision(status="allow", capability="files.read", reason="ok")
        self.assertIsNone(d.approval_id)
        with self.assertRaises(ValueError):
            GateDecision(status="maybe", capability="files.read", reason="bad")

    def test_unknown_and_forbidden_capabilities_denied(self):
        for cap in (
            "shell",
            "shell.run",
            "public_push",
            "git.push",
            "spending",
            "download",
            "exec",
            "unknown.cap",
            "",
        ):
            with self.subTest(capability=cap):
                dec = authorize_capability(cap, {}, self.policy)
                self.assertEqual(dec.status, "deny")
                self.assertEqual(dec.capability, cap)

    def test_approval_required_capabilities_never_allow(self):
        arch = authorize_capability("files.archive", {"path": str(self.readable_file)}, self.policy)
        self.assertEqual(arch.status, "approval_required")
        self.assertEqual(arch.capability, "files.archive")

        # Invalid path on files.archive must still deny rather than prompt for approval
        arch_bad = authorize_capability("files.archive", {"path": str(self.outside_file)}, self.policy)
        self.assertEqual(arch_bad.status, "deny")

        tests_dec = authorize_capability("tests.run", {}, self.policy)
        self.assertEqual(tests_dec.status, "approval_required")
        self.assertEqual(tests_dec.capability, "tests.run")

    def test_files_read_allows_inside_and_denies_outside_and_secrets(self):
        ok = authorize_capability("files.read", {"path": str(self.readable_file)}, self.policy)
        self.assertEqual(ok.status, "allow")

        # Case-insensitive path containment check on Windows
        if os.name == "nt":
            mixed_case = str(self.readable_file).swapcase()
            ok_case = authorize_capability("files.read", {"path": mixed_case}, self.policy)
            self.assertEqual(ok_case.status, "allow")

        # require_file rejects directories
        dir_ok = authorize_capability("files.read", {"path": str(self.readonly_dir)}, self.policy)
        self.assertEqual(dir_ok.status, "allow")
        dir_denied = authorize_capability(
            "files.read",
            {"path": str(self.readonly_dir), "require_file": True},
            self.policy,
        )
        self.assertEqual(dir_denied.status, "deny")

        # Outside root
        out_dec = authorize_capability("files.read", {"path": str(self.outside_file)}, self.policy)
        self.assertEqual(out_dec.status, "deny")

        # Sibling prefix confusion (allowed vs allowed_evil)
        sibling = self.root / "allowed_evil"
        sibling.mkdir(exist_ok=True)
        sib_file = sibling / "x.txt"
        sib_file.write_text("evil", encoding="utf-8")
        sib_dec = authorize_capability("files.read", {"path": str(sib_file)}, self.policy)
        self.assertEqual(sib_dec.status, "deny")

        # Explicit secret_roots containment
        sec_dec = authorize_capability("files.read", {"path": str(self.secret_root_file)}, self.policy)
        self.assertEqual(sec_dec.status, "deny")

        # Defense-in-depth blocked_secret_globs (case-insensitive)
        for bad_file in (self.env_file, self.api_file):
            with self.subTest(bad_file=bad_file.name):
                dec = authorize_capability("files.read", {"path": str(bad_file)}, self.policy)
                self.assertEqual(dec.status, "deny")

    def test_files_write_containment_and_readonly_sibling_denied(self):
        # writable_roots is contained inside allowed_roots
        ok_existing = authorize_capability("files.write", {"path": str(self.writable_file)}, self.policy)
        self.assertEqual(ok_existing.status, "allow")

        new_file = self.writable / "new_note.md"
        ok_new = authorize_capability("files.write", {"path": str(new_file)}, self.policy)
        self.assertEqual(ok_new.status, "allow")

        # Read-only sibling inside allowed_roots must be denied for write
        ro_dec = authorize_capability("files.write", {"path": str(self.readable_file)}, self.policy)
        self.assertEqual(ro_dec.status, "deny")

        # Existing directory denied for write
        dir_dec = authorize_capability("files.write", {"path": str(self.writable)}, self.policy)
        self.assertEqual(dir_dec.status, "deny")

        # Secret glob inside writable root still denied
        bad_env = self.writable / "secrets.ENV"
        env_dec = authorize_capability("files.write", {"path": str(bad_env)}, self.policy)
        self.assertEqual(env_dec.status, "deny")

    def test_windows_path_attacks_denied(self):
        attacks = [
            "",
            "   ",
            f"{self.writable}\\ok\x00.txt",
            "C:foo",
            "D:bar\\baz.txt",
            r"\\server\share\file.txt",
            r"//server/share/file.txt",
            r"\\?\C:\foo",
            r"\\.\pipe\elora",
            f"{self.readable_file}:ads",
            "note.txt:ads",
            f"{self.allowed}\\..\\outside\\leak.txt",
            f"{self.writable}\\..\\readonly\\readme.txt",
        ]
        for raw in attacks:
            with self.subTest(path=raw):
                dec = validate_path(raw, [self.allowed], self.policy)
                self.assertEqual(dec.status, "deny")

    def test_non_regular_file_denied(self):
        fake_stat = os.stat_result((0o020666, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        with patch("elora.policy.os.lstat", return_value=fake_stat):
            dec = validate_path(self.readable_file, [self.allowed], self.policy)
            self.assertEqual(dec.status, "deny")

    def test_reparse_point_junction_denied(self):
        fake_stat = os.stat_result((0o040777, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        # Simulate Windows st_reparse_tag != 0 (e.g., IO_REPARSE_TAG_MOUNT_POINT)
        class _FakeReparseStat:
            st_mode = fake_stat.st_mode
            st_reparse_tag = 0xA0000003

        with patch("elora.policy.os.lstat", return_value=_FakeReparseStat()):
            dec = validate_path(self.readable_file, [self.allowed], self.policy)
            self.assertEqual(dec.status, "deny")

    def test_symlink_escape_denied(self):
        link_path = self.allowed / "escape_link.txt"
        try:
            link_path.symlink_to(self.outside_file)
        except OSError as exc:
            self.skipTest(f"OS blocked symlink creation: {exc}")

        dec = validate_path(link_path, [self.allowed], self.policy)
        self.assertEqual(dec.status, "deny")

    def test_minimal_child_env_strict_allowlist(self):
        base = {
            "SystemRoot": r"C:\Windows",
            "WINDIR": r"C:\Windows",
            "PATH": r"C:\Windows\System32;D:\Tools",
            "USERPROFILE": r"C:\Users\HARSH",
            "APPDATA": r"C:\Users\HARSH\AppData\Roaming",
            "OPENROUTER_API_KEY": "sk-or-v1-secret",
            "CUSTOM_WEIRD_SECRET": "top-secret-value",
            "TEMP": r"C:\OldTemp",
            "TMP": r"C:\OldTemp",
        }
        child = minimal_child_env(self.policy, base_env=base)
        expected_keys = {
            "SYSTEMROOT",
            "WINDIR",
            "TEMP",
            "TMP",
            "PYTHONDONTWRITEBYTECODE",
            "PYTHONUTF8",
            "PYTHONNOUSERSITE",
        }
        self.assertEqual(set(child.keys()), expected_keys)
        self.assertEqual(child["SYSTEMROOT"], r"C:\Windows")
        self.assertEqual(child["WINDIR"], r"C:\Windows")
        self.assertEqual(child["TEMP"], str(self.temp_dir))
        self.assertEqual(child["TMP"], str(self.temp_dir))
        self.assertEqual(child["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertEqual(child["PYTHONUTF8"], "1")
        self.assertEqual(child["PYTHONNOUSERSITE"], "1")

        # Omits SYSTEMROOT/WINDIR if absent in base_env
        child_empty = minimal_child_env(self.policy, base_env={"OPENROUTER_API_KEY": "sk-nope"})
        self.assertEqual(
            set(child_empty.keys()),
            {"TEMP", "TMP", "PYTHONDONTWRITEBYTECODE", "PYTHONUTF8", "PYTHONNOUSERSITE"},
        )


if __name__ == "__main__":
    unittest.main()
