"""Scoped file capabilities (read, bounded write, collision-safe archive move)."""

from __future__ import annotations

import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

from elora.config import Policy

MAX_READ_BYTES = 262144
MAX_WRITE_BYTES = 262144


def _require_str(args: dict, key: str) -> str:
    val = args.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"Missing or invalid string argument: {key!r}")
    return val


def read_file(args: dict, policy: Policy) -> dict:
    p = Path(_require_str(args, "path")).resolve()
    if not p.is_file():
        return {"ok": False, "error": "not_a_file"}
    if p.stat().st_size > MAX_READ_BYTES:
        return {"ok": False, "error": "file_too_large"}
    raw = p.read_bytes()
    if b"\x00" in raw:
        return {"ok": False, "error": "binary_file_rejected"}
    return {"ok": True, "path": str(p), "output": raw.decode("utf-8", errors="replace")}


def write_file(args: dict, policy: Policy) -> dict:
    """Atomic temp-file-and-replace inside writable_roots.

    Note: os.replace overwrites an existing file / replaces its directory entry.
    """
    p = Path(_require_str(args, "path")).resolve()
    content = args.get("content")
    if not isinstance(content, str):
        return {"ok": False, "error": "invalid_content"}
    data = content.encode("utf-8")
    if len(data) > MAX_WRITE_BYTES:
        return {"ok": False, "error": "content_too_large"}
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, p)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return {"ok": True, "path": str(p), "bytes": len(data), "output": f"wrote {len(data)} bytes"}


def archive_file(args: dict, policy: Policy) -> dict:
    """Move a file into policy.archive_root without overwriting existing backups."""
    src = Path(_require_str(args, "path")).resolve()
    if not src.is_file():
        return {"ok": False, "error": "not_a_file"}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest_dir = policy.archive_root.resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{stamp}_{src.name}"
    counter = 1
    while dest.exists():
        dest = dest_dir / f"{stamp}_{counter}_{src.name}"
        counter += 1
    shutil.move(str(src), str(dest))
    return {"ok": True, "archived_to": str(dest), "output": f"archived to {dest}"}
