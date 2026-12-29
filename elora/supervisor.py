"""Supervisor watchdog: notice a dead/stalled daemon and relaunch it (GOD Goal slice 8b).

The daemon can't heal itself when it is dead, so a small supervisor process runs
next to it, watches the heartbeat age, and relaunches ``elora.py daemon run``
when the daemon is gone or stale. It is bounded: at most one relaunch per
cooldown, and it never kills anything.

Also generates a startup script so the supervisor (and thus the daemon) comes
back after a reboot on this user's account — written, never auto-registered
into Windows Task Scheduler without the owner's say-so.

Stdlib only. No network.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

from elora.healer import Healer


class Supervisor:
    """Watches the daemon heartbeat and relaunches the daemon when it disappears."""

    def __init__(
        self,
        state_dir: Path,
        *,
        root: Path | None = None,
        stale_heartbeat_s: int = 120,
        check_interval_s: float = 10.0,
        relaunch_cooldown_s: float = 60.0,
        launcher: Callable[[], Any] | None = None,
    ):
        self.state_dir = Path(state_dir)
        self.root = Path(root) if root else self.state_dir.parent
        self.healer = Healer(self.state_dir, stale_heartbeat_s=stale_heartbeat_s)
        self.check_interval_s = check_interval_s
        self.relaunch_cooldown_s = relaunch_cooldown_s
        self.launcher = launcher or self._default_launch
        self._last_relaunch = 0.0

    def _daemon_command(self) -> list[str]:
        """Command that relaunches the daemon with continuous perception enabled."""
        return [sys.executable, "-B", str(self.root / "elora.py"), "daemon", "run", "--perceive"]

    def _default_launch(self) -> None:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(
            self._daemon_command(),
            cwd=str(self.root),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            close_fds=True,
        )

    def _audit(self, action: str, detail: str = "") -> None:
        import json

        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            with (self.state_dir / "supervisor.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": int(time.time()), "action": action, "detail": detail[:300]}) + "\n")
        except OSError:
            pass

    def needs_restart(self) -> tuple[bool, str]:
        """True when the daemon looks dead/stalled and should be relaunched."""
        for p in self.healer.diagnose():
            if p["key"] in ("stale_heartbeat", "no_heartbeat", "corrupt_status"):
                return True, p["key"]
        return False, ""

    def check_once(self) -> dict[str, Any]:
        """One watchdog tick: relaunch the daemon if needed (rate-limited)."""
        needed, reason = self.needs_restart()
        if not needed:
            return {"action": "ok", "relaunched": False}
        now = time.time()
        if now - self._last_relaunch < self.relaunch_cooldown_s:
            return {"action": "cooldown", "relaunched": False, "reason": reason}
        try:
            self.launcher()
            self._last_relaunch = now
            self._audit("relaunch", reason)
            return {"action": "relaunched", "relaunched": True, "reason": reason}
        except Exception as exc:  # noqa: BLE001
            self._audit("relaunch_failed", f"{type(exc).__name__}: {exc}")
            return {"action": "failed", "relaunched": False, "reason": reason, "error": f"{type(exc).__name__}: {exc}"}

    def run_forever(self, *, stop_event: Any = None, max_ticks: int | None = None) -> None:
        """Watch until stopped; sleeps only between ticks."""
        ticks = 0
        while stop_event is None or not stop_event.is_set():
            self.check_once()
            ticks += 1
            if max_ticks is not None and ticks >= max_ticks:
                break
            if stop_event is not None and hasattr(stop_event, "wait"):
                stop_event.wait(self.check_interval_s)
            else:
                time.sleep(self.check_interval_s)


def write_startup_script(root: Path, *, state_dir: Path | None = None, startup_dir: Path | None = None) -> Path:
    """Write a Windows .cmd that starts the supervisor (and thus the daemon).

    Written to the user's Startup folder by default so it runs at logon without
    needing administrator rights. It is NOT registered anywhere automatically.
    """
    root = Path(root)
    state_dir = Path(state_dir) if state_dir else root / "state"
    if startup_dir is None:
        startup_dir = Path(os.environ.get("APPDATA", str(root))) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    startup_dir.mkdir(parents=True, exist_ok=True)
    script = startup_dir / "elora-daemon.cmd"
    lines = [
        "@echo off",
        f'cd /d "{root}"',
        f'set ELORA_STATE="{state_dir}"',
        f'"{sys.executable}" -B "{root / "elora.py"}" supervisor --interval 15',
        "",
    ]
    script.write_text("\r\n".join(lines), encoding="utf-8")
    return script
