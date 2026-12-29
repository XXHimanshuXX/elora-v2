"""Python execution hand: run a code snippet in a child interpreter (owner authority).

Each run is appended to ``state/actions.jsonl`` (override with ``ELORA_ACTION_LOG``).
The child runs with the parent environment, ``-B`` (no bytecode), and a hard
timeout. Output is captured and bounded.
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


def _audit(record: dict[str, Any]) -> None:
    try:
        override = os.environ.get("ELORA_ACTION_LOG", "").strip()
        path = Path(override) if override else Path(__file__).resolve().parents[2] / "state" / "actions.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=True) + "\n")
    except OSError:
        pass


def run_python(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    """Run ``python -B -c <code>`` in a bounded subprocess and return its output."""
    code = args.get("code")
    if not isinstance(code, str) or not code.strip():
        return {"ok": False, "error": "missing_code"}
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
    env["PYTHONIOENCODING"] = "utf-8"
    flags = _CREATE_NO_WINDOW if sys.platform == "win32" else 0
    started = time.monotonic()
    timed_out = False
    try:
        proc = subprocess.run(
            [sys.executable, "-B", "-c", code],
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
            "capability": "python.exec",
            "code": code[:500],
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
