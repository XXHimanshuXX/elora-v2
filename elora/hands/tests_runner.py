"""Fixed-template unittest runner (shell=False, minimal_child_env, NOT an OS sandbox)."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from elora.config import Policy
from elora.policy import minimal_child_env, validate_path

DEFAULT_TIMEOUT_S = 30
MAX_OUTPUT_BYTES = 16384


def _kill_proc_tree(proc: subprocess.Popen) -> None:
    if sys.platform == "win32":
        taskkill = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "taskkill.exe"
        if taskkill.is_file():
            try:
                subprocess.run(
                    [str(taskkill), "/T", "/F", "/PID", str(proc.pid)],
                    shell=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
                return
            except (OSError, subprocess.SubprocessError):
                pass
    try:
        proc.kill()
    except OSError:
        pass


def run_unittest(args: dict, policy: Policy) -> dict:
    start_raw = args.get("start_dir")
    if not isinstance(start_raw, str) or not start_raw.strip():
        return {"ok": False, "error": "missing_start_dir"}
    decision = validate_path(start_raw, policy.allowed_roots, policy, capability="tests.run", require_file=False)
    if decision.status != "allow":
        return {"ok": False, "error": decision.reason}
    start_dir = Path(start_raw).resolve()
    if not start_dir.is_dir():
        return {"ok": False, "error": "start_dir_not_directory"}
    pattern = args.get("pattern", "test_*.py")
    if (
        not isinstance(pattern, str)
        or pattern.startswith("-")
        or "/" in pattern
        or "\\" in pattern
        or ".." in pattern
        or not pattern.endswith(".py")
    ):
        return {"ok": False, "error": "invalid_pattern"}

    policy.temp_dir.mkdir(parents=True, exist_ok=True)
    env = minimal_child_env(policy)
    exe = str(Path(sys.executable).resolve())
    cmd = [exe, "-m", "unittest", "discover", "-s", str(start_dir), "-p", pattern, "-v"]
    proc = subprocess.Popen(
        cmd,
        cwd=str(start_dir),
        env=env,
        shell=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    chunks: list[bytes] = []
    total = 0
    truncated = False
    deadline = time.monotonic() + DEFAULT_TIMEOUT_S
    try:
        assert proc.stdout is not None
        while True:
            if time.monotonic() >= deadline:
                _kill_proc_tree(proc)
                return {
                    "ok": False,
                    "error": "timeout",
                    "output": b"".join(chunks).decode("utf-8", errors="replace"),
                }
            chunk = proc.stdout.read(4096)
            if not chunk:
                break
            if total < MAX_OUTPUT_BYTES:
                take = chunk[: MAX_OUTPUT_BYTES - total]
                chunks.append(take)
                total += len(take)
            if total >= MAX_OUTPUT_BYTES:
                truncated = True
                _kill_proc_tree(proc)
                break
        proc.wait(timeout=max(0.1, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        _kill_proc_tree(proc)
        return {"ok": False, "error": "timeout", "output": b"".join(chunks).decode("utf-8", errors="replace")}
    finally:
        if proc.stdout:
            proc.stdout.close()
    text = b"".join(chunks).decode("utf-8", errors="replace")
    if truncated:
        return {"ok": False, "error": "output_limit_exceeded", "output": text}
    return {"ok": proc.returncode == 0, "returncode": proc.returncode, "output": text}
