"""Owner full-authority grant (GOD Goal: give ELORA every permission it is built for).

The owner can grant ELORA full authority with ``elora.py authority grant``.
The grant is persisted to ``state/authority.json`` (override with the
``ELORA_AUTHORITY_PATH`` env var) and is read by ``apply_to_policy`` when the
CLI builds the policy, so every entry point (run, daemon, serve, build,
benchmark, defense) sees the same authority state.

What the grant unlocks:
- all hand groups enabled for goals with no explicit hands list
- files read anywhere on local fixed drives; files write anywhere on local fixed
  drives except Windows/Program Files/ProgramData top-level folders
- files.list, files.archive, tests.run, shell.run, web.fetch, desktop.* hands
- every integrated self-extension plugin, regardless of recorded risk

What the grant never unlocks (hard safety spine):
- secret roots and blocked secret globs (keys stay unreadable, keys come from env)
- unknown capabilities (public_push, spending, download, arbitrary names)
- the loopback host/token gate and the /api/shutdown kill switch
- the defense audit stays active and records every audit run
"""

from __future__ import annotations

import dataclasses
import json
import os
import time
from pathlib import Path
from typing import Any

from elora.config import Policy

SCOPES = (
    "files",
    "system",
    "tests",
    "shell",
    "web",
    "desktop",
    "plugins",
    "skills",
)


def default_authority_path() -> Path:
    override = os.environ.get("ELORA_AUTHORITY_PATH", "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parent.parent / "state" / "authority.json"


def _write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_authority(path: Path | None = None) -> dict[str, Any]:
    """Read the owner grant. Missing or corrupt file means authority is OFF."""
    target = Path(path) if path is not None else default_authority_path()
    empty = {"granted": False, "granted_ts": None, "granted_by": "", "scopes": []}
    if not target.is_file():
        return empty
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty
    if not isinstance(data, dict) or data.get("granted") is not True:
        return empty
    scopes = data.get("scopes")
    return {
        "granted": True,
        "granted_ts": data.get("granted_ts"),
        "granted_by": str(data.get("granted_by") or "owner"),
        "scopes": [str(s) for s in scopes] if isinstance(scopes, list) else list(SCOPES),
    }


def grant(path: Path | None = None, *, granted_by: str = "owner", scopes: tuple[str, ...] | list[str] = SCOPES) -> dict[str, Any]:
    """Grant full authority to ELORA and persist it."""
    target = Path(path) if path is not None else default_authority_path()
    payload = {
        "granted": True,
        "granted_ts": int(time.time()),
        "granted_by": str(granted_by),
        "scopes": [str(s) for s in scopes],
    }
    _write(target, payload)
    return load_authority(target)


def revoke(path: Path | None = None) -> dict[str, Any]:
    """Revoke full authority (back to default-deny gated mode)."""
    target = Path(path) if path is not None else default_authority_path()
    payload = {"granted": False, "revoked_ts": int(time.time())}
    _write(target, payload)
    return load_authority(target)


def apply_to_policy(policy: Policy, path: Path | None = None) -> Policy:
    """Return a copy of the policy with full_authority set from the owner grant."""
    granted = bool(load_authority(path).get("granted"))
    if granted == bool(getattr(policy, "full_authority", False)):
        return policy
    return dataclasses.replace(policy, full_authority=granted)
