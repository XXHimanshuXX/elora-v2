"""Always-on service: start ELORA at logon (supervisor + daemon + wake-word voice).

Default install writes a hidden launcher (``elora-daemon.vbs``) into the user's
Startup folder, so Windows starts the supervisor at logon for this user with no
administrator rights and no console window. The supervisor starts the daemon
with perception and wake-word listening enabled.

An optional Task Scheduler mode (``scheduler=True``) registers an ONLOGON task
named ``ELORA-Daemon``; Windows requires administrator rights for that, so it
falls back to the Startup launcher when the task cannot be created.

Stdlib only. No network.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

TASK_NAME = "ELORA-Daemon"
LAUNCHER_NAME = "elora-daemon.vbs"
LEGACY_LAUNCHER_NAME = "elora-daemon.cmd"


def default_startup_dir() -> Path:
    return (
        Path(os.environ.get("APPDATA", str(Path.home())))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
    )


def supervisor_args(*, wake: bool = True, interval: float = 15.0) -> list[str]:
    """Arguments passed to ``elora.py`` for the always-on supervisor."""
    args = ["supervisor", "run", "--interval", str(int(interval) if float(interval).is_integer() else interval)]
    if wake:
        args.append("--wake")
    return args


def supervisor_command_line(root: Path, *, wake: bool = True, interval: float = 15.0, python: str | None = None) -> str:
    """Full command line (for the VBS launcher) that starts the supervisor."""
    root = Path(root)
    py = python or sys.executable
    return f'"{py}" -B "{root / "elora.py"}" ' + " ".join(supervisor_args(wake=wake, interval=interval))


def launcher_script(root: Path, state_dir: Path, *, wake: bool = True, interval: float = 15.0, python: str | None = None) -> str:
    """VBS launcher text: sets the working folder and runs the supervisor hidden."""
    cmd = supervisor_command_line(root, wake=wake, interval=interval, python=python).replace('"', '""')
    return "\r\n".join(
        [
            "' ELORA logon launcher (written by elora.py service install).",
            'Set sh = CreateObject("WScript.Shell")',
            f'sh.CurrentDirectory = "{Path(root)}"',
            f'sh.Environment("PROCESS")("ELORA_STATE") = "{Path(state_dir)}"',
            f'sh.Run "{cmd}", 0, False',
            "",
        ]
    )


def write_launcher(
    root: Path,
    state_dir: Path | None = None,
    *,
    startup_dir: Path | None = None,
    wake: bool = True,
    interval: float = 15.0,
    python: str | None = None,
) -> Path:
    """Write the hidden Startup-folder launcher. Returns its path."""
    root = Path(root)
    state_dir = Path(state_dir) if state_dir else root / "state"
    target_dir = Path(startup_dir) if startup_dir else default_startup_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / LAUNCHER_NAME
    path.write_text(launcher_script(root, state_dir, wake=wake, interval=interval, python=python), encoding="utf-8")
    return path


def remove_legacy_launcher(startup_dir: Path | None = None) -> bool:
    """Remove the older visible console launcher (``elora-daemon.cmd``) if present."""
    target_dir = Path(startup_dir) if startup_dir else default_startup_dir()
    legacy = target_dir / LEGACY_LAUNCHER_NAME
    try:
        legacy.unlink()
        return True
    except OSError:
        return False


def scheduler_command(root: Path, state_dir: Path | None = None, *, wake: bool = True, interval: float = 15.0, python: str | None = None) -> list[str]:
    """``schtasks`` arguments that register an ONLOGON task running the hidden launcher."""
    root = Path(root)
    state_dir = Path(state_dir) if state_dir else root / "state"
    wscript = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "wscript.exe")
    launch = f'"{wscript}" //B //Nologo "{Path(state_dir) / LAUNCHER_NAME}"'
    # The Startup copy is the same hidden launcher; keep a copy in state so the task always finds it.
    return [
        "schtasks",
        "/create",
        "/tn",
        TASK_NAME,
        "/tr",
        launch,
        "/sc",
        "onlogon",
        "/rl",
        "limited",
        "/f",
    ]


def _run(runner: Callable[..., Any], argv: list[str], timeout: float = 20.0) -> dict[str, Any]:
    try:
        proc = runner(argv, capture_output=True, text=True, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "returncode": -1, "output": f"{type(exc).__name__}: {exc}"}
    out = ((proc.stdout or "") + (proc.stderr or "")).strip()
    return {"ok": proc.returncode == 0, "returncode": proc.returncode, "output": out[:500]}


def install(
    root: Path,
    state_dir: Path | None = None,
    *,
    startup_dir: Path | None = None,
    wake: bool = True,
    interval: float = 15.0,
    scheduler: bool = False,
    python: str | None = None,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Install the logon service: hidden Startup launcher, optional scheduled task.

    The launcher is always the fallback; when ``scheduler=True`` an ONLOGON task is
    tried too. If Task Scheduler refuses (no admin rights), ``mode`` stays ``startup``
    and ``scheduler_error`` explains why.
    """
    root = Path(root)
    state_dir = Path(state_dir) if state_dir else root / "state"
    launcher = write_launcher(root, state_dir, startup_dir=startup_dir, wake=wake, interval=interval, python=python)
    removed_legacy = remove_legacy_launcher(startup_dir)
    result: dict[str, Any] = {
        "mode": "startup",
        "launcher": str(launcher),
        "removed_legacy_cmd": removed_legacy,
        "wake": bool(wake),
        "scheduler": None,
    }
    if scheduler:
        # The task runs a copy of the launcher from the state folder (stable path).
        state_dir.mkdir(parents=True, exist_ok=True)
        task_launcher = state_dir / LAUNCHER_NAME
        task_launcher.write_text(launcher.read_text(encoding="utf-8"), encoding="utf-8")
        res = _run(runner, scheduler_command(root, state_dir))
        result["scheduler"] = res
        if res["ok"]:
            result["mode"] = "scheduler"
            result["removed_legacy_cmd"] = remove_legacy_launcher(startup_dir) or removed_legacy
        else:
            result["scheduler_error"] = res.get("output", "")
    return result


def uninstall(
    root: Path,
    state_dir: Path | None = None,
    *,
    startup_dir: Path | None = None,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Remove the Startup launcher and the scheduled task (when present)."""
    state_dir = Path(state_dir) if state_dir else Path(root) / "state"
    target_dir = Path(startup_dir) if startup_dir else default_startup_dir()
    removed: list[str] = []
    for path in (target_dir / LAUNCHER_NAME, target_dir / LEGACY_LAUNCHER_NAME, state_dir / LAUNCHER_NAME):
        try:
            path.unlink()
            removed.append(str(path))
        except OSError:
            pass
    res = _run(runner, ["schtasks", "/delete", "/tn", TASK_NAME, "/f"])
    return {"removed": removed, "scheduler": res}


def status(
    root: Path,
    state_dir: Path | None = None,
    *,
    startup_dir: Path | None = None,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Report whether the logon service is installed and what kind it is."""
    state_dir = Path(state_dir) if state_dir else Path(root) / "state"
    target_dir = Path(startup_dir) if startup_dir else default_startup_dir()
    launcher = target_dir / LAUNCHER_NAME
    legacy = target_dir / LEGACY_LAUNCHER_NAME
    task = _run(runner, ["schtasks", "/query", "/tn", TASK_NAME, "/fo", "LIST"])
    out = {
        "launcher": str(launcher),
        "launcher_present": launcher.is_file(),
        "legacy_launcher_present": legacy.is_file(),
        "task_present": bool(task["ok"]),
        "task_output": task.get("output", "")[:300],
    }
    out["installed"] = bool(out["launcher_present"] or out["task_present"] or out["legacy_launcher_present"])
    out["mode"] = "scheduler+startup" if (out["task_present"] and out["launcher_present"]) else ("scheduler" if out["task_present"] else ("startup" if (out["launcher_present"] or out["legacy_launcher_present"]) else "none"))
    return out
