"""Shell hand: bounded command execution for the owner (full authority only).

The policy gate refuses ``shell.run`` unless full authority is granted. Each
run is appended to ``state/actions.jsonl`` (override with ``ELORA_ACTION_LOG``)
so every command ELORA runs is auditable.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from elora.config import Policy

MAX_OUTPUT_CHARS = 12000
DEFAULT_TIMEOUT_S = 60.0
MAX_TIMEOUT_S = 300.0
_CREATE_NO_WINDOW = 0x08000000


def _audit_path() -> Path:
    override = os.environ.get("ELORA_ACTION_LOG", "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "state" / "actions.jsonl"


def _audit(record: dict[str, Any]) -> None:
    try:
        path = _audit_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=True) + "\n")
    except OSError:
        pass


def run_shell(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    """Run one shell command through the platform shell and return bounded output."""
    command = args.get("command")
    if not isinstance(command, str) or not command.strip():
        return {"ok": False, "error": "missing_command"}
    cwd_raw = args.get("cwd")
    if isinstance(cwd_raw, str) and cwd_raw.strip():
        cwd = Path(cwd_raw).resolve()
    else:
        cwd = Path(__file__).resolve().parents[2]
    if not cwd.is_dir():
        return {"ok": False, "error": "cwd_not_directory"}
    timeout_raw = args.get("timeout_s", DEFAULT_TIMEOUT_S)
    if isinstance(timeout_raw, bool) or not isinstance(timeout_raw, (int, float)):
        return {"ok": False, "error": "invalid_timeout"}
    timeout_s = max(1.0, min(MAX_TIMEOUT_S, float(timeout_raw)))

    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    flags = _CREATE_NO_WINDOW if sys.platform == "win32" else 0
    started = time.monotonic()
    timed_out = False
    try:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout_s,
            creationflags=flags,
        )
        returncode = proc.returncode
        output = (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        returncode = 124
        raw_out = exc.stdout if isinstance(exc.stdout, str) else ""
        raw_err = exc.stderr if isinstance(exc.stderr, str) else ""
        output = raw_out + raw_err
    except OSError as exc:
        return {"ok": False, "error": type(exc).__name__}
    elapsed_ms = int((time.monotonic() - started) * 1000)
    truncated = len(output) > MAX_OUTPUT_CHARS
    text = output[:MAX_OUTPUT_CHARS]
    _audit(
        {
            "ts": int(time.time()),
            "capability": "shell.run",
            "command": command[:500],
            "cwd": str(cwd),
            "returncode": returncode,
            "timed_out": timed_out,
            "elapsed_ms": elapsed_ms,
        }
    )
    result: dict[str, Any] = {
        "ok": returncode == 0 and not timed_out,
        "returncode": returncode,
        "timed_out": timed_out,
        "elapsed_ms": elapsed_ms,
        "truncated": truncated,
        "output": text,
    }
    if timed_out:
        result["error"] = "timeout"
    return result
