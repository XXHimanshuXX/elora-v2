"""Read-only system observation hand for self-diagnosis/perception goals.

Only a closed set of whitelisted names is accepted; there is no shell, no
process kill, no mutation. Goal text (including anything a model wrote) never
reaches a command line here.
"""

from __future__ import annotations

from typing import Any

from elora.config import Policy

_ALLOWED = ("ram", "disks")


def observe_system(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    from elora.observatory import _disk_info_gb, _memory_info_mb

    name = str(args.get("name") or "")
    if name == "ram":
        free_mb, total_mb = _memory_info_mb()
        out = {"free_mb": free_mb, "total_mb": total_mb}
    elif name == "disks":
        out = {"C:": _disk_info_gb("C:\\"), "D:": _disk_info_gb("D:\\")}
    else:
        return {"ok": False, "status": "deny", "error": f"unknown_observation:{name}", "allowed": list(_ALLOWED)}
    return {"ok": True, **out}
