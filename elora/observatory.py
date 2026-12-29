"""Read-only Windows system observatory and defense posture snapshot (zero installs)."""

from __future__ import annotations

import ctypes
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from elora.config import Policy

_CACHE_TTL_S = 2.0
_cached_snapshot: dict[str, Any] | None = None
_cached_at: float = 0.0

_POWERSHELL_PROBE = r"""
$ErrorActionPreference = 'SilentlyContinue'
$procs = Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 12 | ForEach-Object {
  [pscustomobject]@{
    pid = $_.Id
    name = $_.ProcessName
    ram_mb = [math]::Round($_.WorkingSet64 / 1MB, 1)
    cpu_s = if ($null -ne $_.CPU) { [math]::Round($_.CPU, 1) } else { 0 }
  }
}
$procMap = @{}
Get-Process | ForEach-Object { $procMap[[int]$_.Id] = $_.ProcessName }
$listeners = Get-NetTCPConnection -State Listen | Sort-Object LocalPort -Unique | Select-Object -First 20 | ForEach-Object {
  $ownPid = [int]$_.OwningProcess
  [pscustomobject]@{
    port = $_.LocalPort
    addr = $_.LocalAddress
    pid = $ownPid
    process = if ($procMap.ContainsKey($ownPid)) { $procMap[$ownPid] } else { 'unknown' }
  }
}
$fw = Get-NetFirewallProfile | ForEach-Object {
  [pscustomobject]@{ name = $_.Name; enabled = [bool]$_.Enabled }
}
$def = Get-MpComputerStatus
$startup = @(
  (Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' | Select-Object -Property * -ExcludeProperty PS*).PSObject.Properties |
    ForEach-Object { [pscustomobject]@{ scope = 'HKCU'; name = $_.Name } }
) | Select-Object -First 12
[pscustomobject]@{
  processes = @($procs)
  listeners = @($listeners)
  firewall = @($fw)
  defender_realtime = if ($null -ne $def) { [bool]$def.RealTimeProtectionEnabled } else { $null }
  defender_antivirus = if ($null -ne $def) { [bool]$def.AntivirusEnabled } else { $null }
  startup = @($startup)
} | ConvertTo-Json -Depth 4 -Compress
"""


def _memory_info_mb() -> tuple[float, float]:
    if sys.platform != "win32":
        return 0.0, 0.0
    try:
        class _MemStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        st = _MemStatus()
        st.dwLength = ctypes.sizeof(_MemStatus)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
        total = round(st.ullTotalPhys / (1024 * 1024), 1)
        avail = round(st.ullAvailPhys / (1024 * 1024), 1)
        return avail, total
    except Exception:
        return 0.0, 0.0


def _disk_info_gb(drive: str) -> dict[str, float]:
    try:
        u = shutil.disk_usage(drive)
        return {
            "free_gb": round(u.free / (1024**3), 1),
            "total_gb": round(u.total / (1024**3), 1),
        }
    except OSError:
        return {"free_gb": 0.0, "total_gb": 0.0}


def _count_memory_items(memory_dir: Path) -> dict[str, int]:
    notes_dir = memory_dir / "notes"
    notes_count = sum(1 for p in notes_dir.glob("*.md")) if notes_dir.is_dir() else 0
    decisions_path = memory_dir / "decisions.md"
    decisions_lines = 0
    if decisions_path.is_file():
        decisions_lines = sum(
            1 for ln in decisions_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()
        )
    return {
        "notes": notes_count,
        "decisions_lines": decisions_lines,
        "persona_present": int((memory_dir / "persona.md").is_file()),
        "profile_present": int((memory_dir / "profile.md").is_file()),
    }


def collect_observatory(
    policy: Policy,
    memory_dir: Path,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Collect a safe, read-only snapshot of this PC and ELORA's internal modules."""
    global _cached_snapshot, _cached_at
    now = time.monotonic()
    if not force and _cached_snapshot is not None and (now - _cached_at) < _CACHE_TTL_S:
        return _cached_snapshot

    avail_mb, total_mb = _memory_info_mb()
    ps_data: dict[str, Any] = {
        "processes": [],
        "listeners": [],
        "firewall": [],
        "defender_realtime": None,
        "defender_antivirus": None,
        "startup": [],
    }
    probe_error = ""
    if sys.platform == "win32":
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", _POWERSHELL_PROBE],
                capture_output=True,
                text=True,
                timeout=8,
                creationflags=0x08000000,  # CREATE_NO_WINDOW
            )
            if proc.returncode == 0 and proc.stdout.strip():
                parsed = json.loads(proc.stdout.strip())
                if isinstance(parsed, dict):
                    ps_data.update(parsed)
            else:
                probe_error = "powershell_probe_failed"
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
            probe_error = type(exc).__name__

    from elora.authority import load_authority
    auth = load_authority()
    if auth.get("unrestricted"):
        gate_detail = "unrestricted: all path & hand gates open by owner grant"
        gate_status = "open"
    elif auth.get("granted"):
        gate_detail = f"full authority ({len(auth.get('scopes') or [])} scopes)"
        gate_status = "live"
    else:
        gate_detail = "default-deny & arms toggle"
        gate_status = "live"

    snapshot: dict[str, Any] = {
        "ok": True,
        "ram": {
            "free_mb": avail_mb,
            "total_mb": total_mb,
            "used_mb": round(max(0.0, total_mb - avail_mb), 1),
        },
        "disks": {
            "C:": _disk_info_gb("C:\\"),
            "D:": _disk_info_gb("D:\\"),
        },
        "processes": ps_data.get("processes", []),
        "listeners": ps_data.get("listeners", []),
        "firewall": ps_data.get("firewall", []),
        "defender": {
            "realtime": ps_data.get("defender_realtime"),
            "antivirus": ps_data.get("defender_antivirus"),
        },
        "startup": ps_data.get("startup", []),
        "anatomy": [
            {"id": "brain", "name": "Brain / Router", "status": "live", "detail": "elora/router.py · failover & cooldowns"},
            {"id": "control", "name": "Control Unit / Gates", "status": gate_status, "detail": f"elora/policy.py · {gate_detail}"},
            {"id": "memory", "name": "Memory Vault", "status": "live", "detail": f"elora/memory.py · {_count_memory_items(memory_dir)['notes']} notes"},
            {"id": "hands", "name": "Desktop Hands", "status": "live", "detail": "open · focus · click · type · keys (gated in UI)"},
            {"id": "eyes", "name": "Screen Eyes", "status": "live", "detail": "live PNG capture + click-to-act canvas"},
            {"id": "shield", "name": "Defense Shield", "status": "live", "detail": "read-only ports · processes · Defender · audit"},
        ],
        "authority": auth,
        "memory_stats": _count_memory_items(memory_dir),
        "policy": {
            "allowed_roots": [str(p) for p in policy.allowed_roots],
            "writable_roots": [str(p) for p in policy.writable_roots],
            "secret_roots_count": len(policy.secret_roots),
        },
        "probe_error": probe_error,
        "ts": int(time.time()),
    }
    _cached_snapshot = snapshot
    _cached_at = now
    return snapshot
