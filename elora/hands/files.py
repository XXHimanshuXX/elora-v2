"""Scoped file capabilities (read, bounded write, collision-safe archive move)."""

from __future__ import annotations

import os
import shutil
import tempfile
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
    with p.open("rb") as fh:
        raw = fh.read(MAX_READ_BYTES + 1)
    if len(raw) > MAX_READ_BYTES:
        return {"ok": False, "error": "file_too_large"}
    if b"\x00" in raw:
        return {"ok": False, "error": "binary_file_rejected"}
    return {"ok": True, "path": str(p), "output": raw.decode("utf-8", errors="replace")}


def list_dir(args: dict, policy: Policy) -> dict:
    """List directory entries (name, type, size), bounded to 200 entries."""
    p = Path(_require_str(args, "path")).resolve()
    if not p.is_dir():
        return {"ok": False, "error": "not_a_directory"}
    try:
        children = sorted(p.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower()))
    except OSError as exc:
        return {"ok": False, "error": type(exc).__name__}
    entries = []
    for child in children[:200]:
        try:
            st = child.stat()
            entries.append({"name": child.name, "type": "dir" if child.is_dir() else "file", "size": int(st.st_size)})
        except OSError:
            entries.append({"name": child.name, "type": "unknown", "size": 0})
    return {"ok": True, "path": str(p), "count": len(children), "entries": entries, "output": ", ".join(e["name"] for e in entries)}


def search_files(args: dict, policy: Policy) -> dict:
    """Find files by name substring or text content under a directory (bounded)."""
    raw = _require_str(args, "path")
    pattern = args.get("pattern")
    if not isinstance(pattern, str) or not pattern.strip():
        return {"ok": False, "error": "missing_pattern"}
    needle = pattern.lower()
    mode = str(args.get("mode") or "name").lower()
    if mode not in ("name", "content"):
        return {"ok": False, "error": "invalid_mode"}
    max_results = args.get("max_results", 20)
    if isinstance(max_results, bool) or not isinstance(max_results, int):
        max_results = 20
    max_results = max(1, min(100, max_results))
    root = Path(raw).resolve()
    if not root.is_dir():
        return {"ok": False, "error": "not_a_directory"}
    skip_dirs = {".git", "__pycache__", "node_modules", ".venv", "venv"}
    matches: list[dict] = []
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        for fname in sorted(filenames):
            scanned += 1
            fpath = Path(dirpath) / fname
            if mode == "name":
                if needle in fname.lower():
                    matches.append({"path": str(fpath)})
            else:
                try:
                    if fpath.stat().st_size > MAX_READ_BYTES:
                        continue
                    blob = fpath.read_bytes()
                except OSError:
                    continue
                if b"\x00" in blob:
                    continue
                for lineno, line in enumerate(blob.decode("utf-8", errors="replace").splitlines(), 1):
                    if needle in line.lower():
                        matches.append({"path": str(fpath), "line": lineno, "text": line.strip()[:200]})
                        break
            if len(matches) >= max_results or scanned >= 5000:
                break
        if len(matches) >= max_results or scanned >= 5000:
            break
    lines = [f"{m['path']}:{m.get('line', '')}: {m.get('text', '')}".rstrip(": ") for m in matches]
    return {
        "ok": True,
        "path": str(root),
        "pattern": pattern,
        "mode": mode,
        "scanned": scanned,
        "count": len(matches),
        "matches": matches,
        "output": "\n".join(lines),
    }


def write_file(args: dict, policy: Policy) -> dict:
    """Atomic mkstemp-and-replace inside writable_roots.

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
    fd, tmp_name = tempfile.mkstemp(prefix=".elora_", suffix=".tmp", dir=str(p.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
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
