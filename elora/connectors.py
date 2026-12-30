"""Connectors inventory, API key presence matrix, git project context, and backups.

Never returns secret values. Stdlib only.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Any

from elora.config import resolve_key

_CREATION_FLAGS = 0x08000000 if sys.platform == "win32" else 0


def key_status_matrix(lanes_path: Path) -> list[dict[str, Any]]:
    """Return presence status (set/missing) for every key env var in lanes.json."""
    try:
        data = json.loads(Path(lanes_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    by_env: dict[str, set[str]] = {}
    for targets in data.values():
        if not isinstance(targets, list):
            continue
        for t in targets:
            env_name = str(t.get("key_env") or "").strip()
            prov = str(t.get("provider") or "").strip()
            if env_name:
                by_env.setdefault(env_name, set()).add(prov)
    out: list[dict[str, Any]] = []
    for env_name in sorted(by_env):
        present = bool(resolve_key(env_name))
        out.append({
            "env": env_name,
            "providers": sorted(by_env[env_name]),
            "present": present,
            "status": "set" if present else "missing",
        })
    return out


def project_context(root: Path) -> dict[str, Any]:
    """Read-only git branch, HEAD commit, and dirty file summary for ``root``."""
    repo = Path(root)
    info: dict[str, Any] = {
        "name": repo.name,
        "root": str(repo),
        "branch": "",
        "head": "",
        "dirty_count": 0,
        "dirty_files": [],
    }
    git_bin = shutil.which("git")
    if not git_bin or not (repo / ".git").exists():
        return info
    try:
        br = subprocess.run(
            [git_bin, "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=3, creationflags=_CREATION_FLAGS,
        )
        if br.returncode == 0:
            info["branch"] = br.stdout.strip()
        hd = subprocess.run(
            [git_bin, "-C", str(repo), "log", "-n", "1", "--oneline"],
            capture_output=True, text=True, timeout=3, creationflags=_CREATION_FLAGS,
        )
        if hd.returncode == 0:
            info["head"] = hd.stdout.strip()[:120]
        st = subprocess.run(
            [git_bin, "-C", str(repo), "status", "--porcelain"],
            capture_output=True, text=True, timeout=3, creationflags=_CREATION_FLAGS,
        )
        if st.returncode == 0:
            lines = [ln for ln in st.stdout.splitlines() if ln.strip()]
            info["dirty_count"] = len(lines)
            info["dirty_files"] = [ln[3:].strip() for ln in lines[:10]]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return info


def connectors_status(root: Path, lanes_path: Path) -> list[dict[str, Any]]:
    """Honest status of local and external connectors available to ELORA."""
    rt = Path(root)
    keys = key_status_matrix(lanes_path)
    set_n = sum(1 for k in keys if k["present"])
    items: list[dict[str, Any]] = [
        {
            "id": "llm_gateways",
            "name": "LLM Gateways",
            "status": "connected" if set_n > 0 else "missing",
            "detail": f"{set_n}/{len(keys)} provider API key(s) configured in env",
        }
    ]
    from elora.voice import status as voice_status

    vs = voice_status()
    items.append({
        "id": "sapi_voice",
        "name": "Windows SAPI Voice",
        "status": "connected" if (vs.get("tts") or vs.get("stt")) else "missing",
        "detail": f"TTS: {len(vs.get('voices') or [])} voice(s) · STT: {len(vs.get('input_devices') or [])} mic(s)",
    })
    from elora.service import status as service_status

    try:
        ss = service_status(rt)
    except Exception:
        ss = {"installed": False, "mode": "unknown"}
    items.append({
        "id": "logon_service",
        "name": "Always-On Logon Service",
        "status": "connected" if ss.get("installed") else "available",
        "detail": f"mode={ss.get('mode') or 'not installed'}",
    })
    gh_bin = shutil.which("gh")
    gh_ok = False
    gh_detail = "gh CLI not installed"
    if gh_bin:
        try:
            r = subprocess.run(
                [gh_bin, "auth", "status"],
                capture_output=True, text=True, timeout=4, creationflags=_CREATION_FLAGS,
            )
            gh_ok = r.returncode == 0
            gh_detail = "authenticated via gh CLI" if gh_ok else "installed (not logged in)"
        except (OSError, subprocess.TimeoutExpired):
            gh_detail = "gh check timed out"
    items.append({
        "id": "github_cli",
        "name": "GitHub CLI (gh)",
        "status": "connected" if gh_ok else "available",
        "detail": gh_detail,
    })
    radar = rt.parent / "elora-radar"
    if radar.is_dir():
        items.append({
            "id": "elora_radar",
            "name": "elora-radar (local repo)",
            "status": "available",
            "detail": str(radar),
        })
    items.append({
        "id": "host_mcp",
        "name": "Host MCP Plugins (Firecrawl / Zapier)",
        "status": "host",
        "detail": "Managed by IDE/agent host; not directly callable from loopback server.py",
    })
    return items


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def create_backup(root: Path, *, out_dir: Path | None = None) -> dict[str, Any]:
    """Create a zip backup snapshot of ``memory/`` and ``state/`` with SHA-256."""
    rt = Path(root)
    dest = Path(out_dir) if out_dir is not None else rt / "tmp" / "backups"
    dest.mkdir(parents=True, exist_ok=True)
    ts = int(time.time())
    archive = dest / f"elora-backup-{ts}.zip"
    tmp_zip = archive.with_suffix(".zip.tmp")
    count = 0
    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for folder in ("memory", "state"):
            base = rt / folder
            if not base.is_dir():
                continue
            for p in sorted(base.rglob("*")):
                if not p.is_file() or p.name.endswith(".tmp") or p.name.startswith("."):
                    continue
                rel = p.relative_to(rt).as_posix()
                try:
                    zf.write(p, arcname=rel)
                    count += 1
                except OSError:
                    continue
    os.replace(tmp_zip, archive)
    return {
        "ok": True,
        "name": archive.name,
        "path": str(archive),
        "ts": ts,
        "files": count,
        "size_bytes": archive.stat().st_size,
        "sha256": _sha256_file(archive),
    }


def list_backups(root: Path, *, out_dir: Path | None = None) -> list[dict[str, Any]]:
    dest = Path(out_dir) if out_dir is not None else Path(root) / "tmp" / "backups"
    if not dest.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for p in sorted(dest.glob("elora-backup-*.zip"), key=lambda x: x.stat().st_mtime, reverse=True)[:20]:
        st = p.stat()
        out.append({
            "name": p.name,
            "path": str(p),
            "size_bytes": st.st_size,
            "ts": int(st.st_mtime),
        })
    return out
