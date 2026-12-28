"""Fixed-template unittest runner (shell=False, minimal_child_env, NOT an OS sandbox)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from elora.config import Policy
from elora.policy import minimal_child_env, validate_path

DEFAULT_TIMEOUT_S = 30
MAX_OUTPUT_BYTES = 16384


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
    if not isinstance(pattern, str) or "/" in pattern or "\\" in pattern or ".." in pattern or not pattern.endswith(".py"):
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
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        out, _ = proc.communicate(timeout=DEFAULT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, _ = proc.communicate(timeout=5)
        return {"ok": False, "error": "timeout", "output": (out or "")[:MAX_OUTPUT_BYTES]}
    capped = (out or "")[:MAX_OUTPUT_BYTES]
    return {"ok": proc.returncode == 0, "returncode": proc.returncode, "output": capped}
