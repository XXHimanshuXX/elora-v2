"""Tests for the always-on logon service (GOD Goal THINK/LISTEN)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from elora import service


class _Proc:
    def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class StartupLauncherTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.startup = self.dir / "Startup"
        self.state = self.dir / "state"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_launcher_runs_supervisor_hidden_with_wake(self) -> None:
        script = service.write_launcher(self.dir, self.state, startup_dir=self.startup, python=r"C:\Python314\python.exe")
        self.assertEqual(script.name, "elora-daemon.vbs")
        self.assertTrue(script.is_file())
        text = script.read_text(encoding="utf-8")
        self.assertIn('CreateObject("WScript.Shell")', text)
        self.assertIn("supervisor run --interval 15 --wake", text)
        self.assertIn(str(self.dir / "elora.py"), text)
        self.assertIn(f'CurrentDirectory = "{self.dir}"', text)
        self.assertIn(f'("ELORA_STATE") = "{self.state}"', text)
        # Run(..., 0, False): hidden window, do not wait.
        self.assertIn(", 0, False", text)

    def test_launcher_can_disable_wake(self) -> None:
        script = service.write_launcher(self.dir, self.state, startup_dir=self.startup, wake=False)
        self.assertNotIn("--wake", script.read_text(encoding="utf-8"))

    def test_install_writes_launcher_and_removes_legacy_cmd(self) -> None:
        self.startup.mkdir(parents=True)
        legacy = self.startup / "elora-daemon.cmd"
        legacy.write_text("@echo off", encoding="utf-8")
        res = service.install(self.dir, self.state, startup_dir=self.startup, runner=lambda *a, **k: _Proc(1))
        self.assertEqual(res["mode"], "startup")
        self.assertTrue(res["removed_legacy_cmd"])
        self.assertFalse(legacy.exists())
        self.assertTrue((self.startup / "elora-daemon.vbs").is_file())

    def test_install_with_scheduler_success(self) -> None:
        seen: list[list[str]] = []

        def runner(argv, **kwargs):
            seen.append(list(argv))
            return _Proc(0, "SUCCESS: The scheduled task has been created.")

        res = service.install(self.dir, self.state, startup_dir=self.startup, scheduler=True, runner=runner)
        self.assertEqual(res["mode"], "scheduler")
        self.assertTrue(res["scheduler"]["ok"])
        self.assertEqual(seen[0][0], "schtasks")
        self.assertIn("/create", seen[0])
        self.assertIn("onlogon", seen[0])
        self.assertEqual(seen[0][seen[0].index("/tn") + 1], "ELORA-Daemon")
        task_launcher = self.state / "elora-daemon.vbs"
        self.assertTrue(task_launcher.is_file())
        tr = seen[0][seen[0].index("/tr") + 1]
        self.assertIn("wscript.exe", tr.lower())
        self.assertIn("elora-daemon.vbs", tr)

    def test_install_scheduler_denied_falls_back_to_startup(self) -> None:
        res = service.install(
            self.dir,
            self.state,
            startup_dir=self.startup,
            scheduler=True,
            runner=lambda *a, **k: _Proc(1, "", "ERROR: Access is denied."),
        )
        self.assertEqual(res["mode"], "startup")
        self.assertIn("Access is denied", res["scheduler_error"])
        self.assertTrue((self.startup / "elora-daemon.vbs").is_file())

    def test_status_reports_modes(self) -> None:
        no_task = lambda *a, **k: _Proc(1, "", "ERROR: The system cannot find the file specified.")
        self.assertEqual(service.status(self.dir, self.state, startup_dir=self.startup, runner=no_task)["mode"], "none")
        service.write_launcher(self.dir, self.state, startup_dir=self.startup)
        st = service.status(self.dir, self.state, startup_dir=self.startup, runner=no_task)
        self.assertTrue(st["installed"])
        self.assertEqual(st["mode"], "startup")
        st2 = service.status(self.dir, self.state, startup_dir=self.startup, runner=lambda *a, **k: _Proc(0, "ELORA-Daemon"))
        self.assertTrue(st2["task_present"])
        self.assertEqual(st2["mode"], "scheduler+startup")

    def test_uninstall_removes_launcher_and_task(self) -> None:
        service.write_launcher(self.dir, self.state, startup_dir=self.startup)
        (self.state).mkdir(parents=True, exist_ok=True)
        (self.state / "elora-daemon.vbs").write_text("x", encoding="utf-8")
        seen: list[list[str]] = []

        def runner(argv, **kwargs):
            seen.append(list(argv))
            return _Proc(0, "SUCCESS")

        res = service.uninstall(self.dir, self.state, startup_dir=self.startup, runner=runner)
        self.assertEqual(len(res["removed"]), 2)
        self.assertFalse((self.startup / "elora-daemon.vbs").exists())
        self.assertFalse((self.state / "elora-daemon.vbs").exists())
        self.assertIn("/delete", seen[0])
        self.assertTrue(res["scheduler"]["ok"])

    def test_supervisor_args(self) -> None:
        self.assertEqual(service.supervisor_args(), ["supervisor", "run", "--interval", "15", "--wake"])
        self.assertEqual(service.supervisor_args(wake=False, interval=5), ["supervisor", "run", "--interval", "5"])


if __name__ == "__main__":
    unittest.main()
