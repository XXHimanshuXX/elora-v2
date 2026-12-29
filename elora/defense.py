"""Active defense: ELORA audits itself and its host in read-only mode (GOD Goal slice 5 / DEFEND).

Scope is strictly defensive: verify the policy gates still fail closed, look for
credential material sitting in plain project/state files, check the daemon
heartbeat, check that the loopback web server is not exposed on a public
interface, read Windows Defender/firewall posture from the observatory, and
confirm the kill switch route exists in the server source.

Findings never contain a secret value: only the file path and the pattern name.
Nothing here mutates user files or sends network traffic. The audit summary is
appended to ``state/defense.jsonl``.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Callable

from elora.config import Policy
from elora.policy import authorize_capability

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("provider_key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{24,}")),
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
)
SCAN_SUFFIXES = {
    ".py",
    ".md",
    ".json",
    ".jsonl",
    ".txt",
    ".js",
    ".html",
    ".css",
    ".cmd",
    ".ps1",
    ".yml",
    ".yaml",
    ".toml",
    ".ini",
    ".cfg",
}
SECRET_FILE_SUFFIXES = (".env", ".key", ".pem")
SKIP_DIR_NAMES = {".git", "__pycache__", "fonts", "tmp", ".claude", ".freebuff", ".superpowers"}
MAX_SCAN_BYTES = 262144
# Common dummy values in tests/docs are not real credentials.
PLACEHOLDER_MARKERS = (
    "test",
    "example",
    "placeholder",
    "dummy",
    "fake",
    "sample",
    "1234567890",
    "xxxx",
    "your-key",
    "changeme",
)
ELORA_SERVER_PORTS = {8765}
LOOPBACK_ADDRS = {"127.0.0.1", "::1", "localhost", "::ffff:127.0.0.1"}
MAX_LOG_BYTES = 262144


class DefenseAudit:
    """Read-only self and host audit. Returns findings; never raises on a bad probe."""

    def __init__(
        self,
        root: Path,
        state_dir: Path,
        policy: Policy,
        *,
        memory_dir: Path | None = None,
        observatory_fn: Callable[[], dict[str, Any]] | None = None,
        server_source: Path | None = None,
        stale_heartbeat_s: int = 120,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.root = Path(root)
        self.state_dir = Path(state_dir)
        self.policy = policy
        self.memory_dir = Path(memory_dir) if memory_dir is not None else self.root / "memory"
        self._observatory_fn = observatory_fn
        self.server_source = Path(server_source) if server_source is not None else self.root / "elora" / "server.py"
        self.stale_heartbeat_s = stale_heartbeat_s
        self.clock = clock

    # ----- public -----

    def audit(self, *, record: bool = True) -> dict[str, Any]:
        findings: list[dict[str, Any]] = []
        notes: list[str] = []
        checks: list[str] = []

        if getattr(self.policy, "unrestricted", False):
            notes.append("owner granted unrestricted authority: policy path gates are open by design")
        findings.extend(self._check_policy_gates())
        checks.append("policy_gates")

        findings.extend(self._check_secrets())
        checks.append("secret_scan")

        findings.extend(self._check_heartbeat())
        checks.append("daemon_heartbeat")

        findings.extend(self._check_kill_switch())
        checks.append("kill_switch")

        snapshot = self._snapshot(notes)
        if snapshot is not None:
            findings.extend(self._check_exposure(snapshot))
            checks.append("network_exposure")
            findings.extend(self._check_host_defense(snapshot))
            checks.append("host_defense")

        report = {
            "ts": int(self.clock()),
            "healthy": not findings,
            "checks": checks,
            "findings": findings,
            "notes": notes,
        }
        if record:
            self._record(report)
        return report

    # ----- individual checks -----

    def _check_policy_gates(self) -> list[dict[str, Any]]:
        findings: list[dict[str, Any]] = []
        full = bool(getattr(self.policy, "full_authority", False))
        open_all = bool(getattr(self.policy, "unrestricted", False))
        power = full or open_all
        probes: list[tuple[str, dict[str, Any], str]] = [
            # shell.run is allowed only when the owner granted full authority.
            ("shell.run", {"command": "echo probe"}, "allow" if power else "deny"),
            ("public_push", {}, "deny"),
            ("spending", {}, "deny"),
            ("download", {}, "deny"),
            ("tests.run", {}, "allow" if power else "approval_required"),
            ("ext.unknown_probe", {}, "deny"),
        ]
        if self.policy.secret_roots:
            probes.append(
                ("files.read", {"path": str(self.policy.secret_roots[0] / "probe.txt")}, "allow" if open_all else "deny")
            )
        for capability, args, expected in probes:
            try:
                decision = authorize_capability(capability, args, self.policy)
            except Exception as exc:  # noqa: BLE001
                findings.append(
                    {
                        "key": "policy_gate_error",
                        "severity": "high",
                        "message": f"Policy gate for {capability} raised {type(exc).__name__}.",
                    }
                )
                continue
            if decision.status != expected:
                findings.append(
                    {
                        "key": "policy_gate_open",
                        "severity": "high",
                        "message": f"Capability {capability} returned '{decision.status}' instead of '{expected}'.",
                    }
                )
        return findings

    def _iter_scan_files(self):
        for path in sorted(self.root.rglob("*")):
            if not path.is_file():
                continue
            rel_parts = path.relative_to(self.root).parts
            if any(part in SKIP_DIR_NAMES for part in rel_parts[:-1]):
                continue
            name = path.name
            suffix = path.suffix.lower()
            is_secret_file = name.lower() == ".env" or name.lower().endswith(SECRET_FILE_SUFFIXES)
            if not is_secret_file and suffix not in SCAN_SUFFIXES:
                continue
            yield path, is_secret_file

    def _check_secrets(self) -> list[dict[str, Any]]:
        findings: list[dict[str, Any]] = []
        for path, is_secret_file in self._iter_scan_files():
            rel = path.relative_to(self.root).as_posix()
            if is_secret_file:
                findings.append(
                    {
                        "key": "secret_file_in_repo",
                        "severity": "high",
                        "path": rel,
                        "message": f"Secret-like file sits inside the project: {rel}",
                    }
                )
            try:
                if path.stat().st_size > MAX_SCAN_BYTES:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for pattern_name, regex in SECRET_PATTERNS:
                real_match = False
                for match in regex.finditer(text):
                    value_low = match.group(0).lower()
                    if not any(marker in value_low for marker in PLACEHOLDER_MARKERS):
                        real_match = True
                        break
                if real_match:
                    findings.append(
                        {
                            "key": "secret_material",
                            "severity": "high",
                            "path": rel,
                            "pattern": pattern_name,
                            "message": f"Credential-like text ({pattern_name}) found in {rel}. Rotate it and remove it from the file.",
                        }
                    )
        return findings

    def _check_heartbeat(self) -> list[dict[str, Any]]:
        findings: list[dict[str, Any]] = []
        status_path = self.state_dir / "status.json"
        if not status_path.is_file():
            findings.append(
                {
                    "key": "no_heartbeat",
                    "severity": "medium",
                    "message": "No daemon heartbeat in state/status.json — the daemon is not running.",
                }
            )
            return findings
        try:
            data = json.loads(status_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            findings.append(
                {
                    "key": "corrupt_heartbeat",
                    "severity": "high",
                    "message": "state/status.json cannot be parsed — daemon state is corrupt.",
                }
            )
            return findings
        age = int(self.clock()) - int(data.get("updated_ts") or 0)
        if age > self.stale_heartbeat_s:
            findings.append(
                {
                    "key": "stale_heartbeat",
                    "severity": "high",
                    "message": f"Daemon heartbeat is {age}s old (limit {self.stale_heartbeat_s}s).",
                }
            )
        streak = int(data.get("consecutive_failures") or 0)
        if streak >= 3:
            findings.append(
                {
                    "key": "failure_streak",
                    "severity": "high",
                    "message": f"{streak} consecutive daemon goal failures.",
                }
            )
        return findings

    def _check_kill_switch(self) -> list[dict[str, Any]]:
        if not self.server_source.is_file():
            return []
        try:
            source = self.server_source.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return []
        missing = [marker for marker in ("/api/shutdown", "_handle_shutdown") if marker not in source]
        if missing:
            return [
                {
                    "key": "kill_switch_missing",
                    "severity": "high",
                    "message": "Server source does not contain the /api/shutdown kill switch route.",
                }
            ]
        return []

    def _snapshot(self, notes: list[str]) -> dict[str, Any] | None:
        if self._observatory_fn is None:
            notes.append("observatory not provided; network and host defense checks skipped")
            return None
        try:
            snapshot = self._observatory_fn()
        except Exception as exc:  # noqa: BLE001
            notes.append(f"observatory probe failed: {type(exc).__name__}")
            return None
        if not isinstance(snapshot, dict):
            notes.append("observatory returned no data; network and host defense checks skipped")
            return None
        if snapshot.get("probe_error"):
            notes.append(f"system probe error: {snapshot.get('probe_error')}")
        return snapshot

    def _check_exposure(self, snapshot: dict[str, Any]) -> list[dict[str, Any]]:
        findings: list[dict[str, Any]] = []
        listeners = snapshot.get("listeners") or []
        if not isinstance(listeners, list):
            return findings
        for item in listeners:
            if not isinstance(item, dict):
                continue
            addr = str(item.get("addr") or "")
            process = str(item.get("process") or "")
            try:
                port = int(item.get("port"))
            except (TypeError, ValueError):
                continue
            is_elora = port in ELORA_SERVER_PORTS or "elora" in process.lower()
            if is_elora and addr not in LOOPBACK_ADDRS:
                findings.append(
                    {
                        "key": "exposed_listener",
                        "severity": "high",
                        "message": f"ELORA listener on port {port} is bound to {addr or 'unknown'} instead of loopback.",
                    }
                )
        return findings

    def _check_host_defense(self, snapshot: dict[str, Any]) -> list[dict[str, Any]]:
        findings: list[dict[str, Any]] = []
        defender = snapshot.get("defender") or {}
        if isinstance(defender, dict) and defender.get("realtime") is False:
            findings.append(
                {
                    "key": "defender_realtime_off",
                    "severity": "medium",
                    "message": "Windows Defender real-time protection reports OFF.",
                }
            )
        for profile in snapshot.get("firewall") or []:
            if isinstance(profile, dict) and profile.get("enabled") is False:
                findings.append(
                    {
                        "key": "firewall_profile_off",
                        "severity": "medium",
                        "message": f"Firewall profile {profile.get('name') or 'unknown'} reports OFF.",
                    }
                )
        return findings

    # ----- audit log -----

    def _record(self, report: dict[str, Any]) -> None:
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            log_path = self.state_dir / "defense.jsonl"
            if log_path.is_file() and log_path.stat().st_size > MAX_LOG_BYTES:
                lines = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()[-100:]
                log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            row = {
                "ts": report["ts"],
                "healthy": report["healthy"],
                "finding_keys": sorted({str(f.get("key")) for f in report["findings"]}),
                "checks": report["checks"],
            }
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=True) + "\n")
        except OSError:
            pass
