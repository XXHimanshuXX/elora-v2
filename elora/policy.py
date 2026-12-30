"""Typed capability authorization, Windows path validation, and minimal child env."""

from __future__ import annotations

import fnmatch
import os
import re
import stat
import string
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from elora.config import Policy

VALID_DECISION_STATUSES = frozenset({"allow", "deny", "approval_required"})
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
_MINIMAL_INHERITED_ENV_KEYS = ("SYSTEMROOT", "WINDIR")
_DESKTOP_CAPABILITIES = frozenset(
    {
        "desktop.windows",
        "desktop.open_app",
        "desktop.focus",
        "desktop.click",
        "desktop.ui_tree",
        "desktop.click_element",
        "desktop.type",
        "desktop.key",
        "desktop.capture",
        "desktop.open_url",
    }
)
_SYSTEM_WRITE_DIRS = frozenset({"windows", "program files", "program files (x86)", "programdata"})


def _local_fixed_roots() -> list[Path]:
    """All local fixed drive roots (used only when owner full authority is granted)."""
    if os.name == "nt":
        roots: list[Path] = []
        for letter in string.ascii_uppercase:
            candidate = Path(f"{letter}:\\")
            try:
                if candidate.exists():
                    roots.append(candidate)
            except OSError:
                continue
        return roots or [Path("C:\\")]
    return [Path("/")]


def _is_system_write_location(resolved: Path) -> bool:
    """True for Windows/Program Files/ProgramData at the drive root (writes stay blocked)."""
    parts = [p.lower() for p in resolved.parts]
    return len(parts) >= 2 and parts[0].startswith("c:") and parts[1] in _SYSTEM_WRITE_DIRS


def _minimal_path_ok(raw_path: object) -> bool:
    """Unrestricted mode keeps only the basic sanity check: a non-empty path without NUL."""
    return isinstance(raw_path, (str, Path)) and bool(str(raw_path).strip()) and "\x00" not in str(raw_path)


@dataclass(frozen=True)
class GateDecision:
    status: str
    capability: str
    reason: str
    approval_id: str | None = None

    def __post_init__(self) -> None:
        if self.status not in VALID_DECISION_STATUSES:
            raise ValueError(f"Invalid GateDecision status: {self.status!r}")


def _deny(capability: str, reason: str) -> GateDecision:
    return GateDecision(status="deny", capability=capability, reason=reason)


def _is_within(child: Path, parent: Path) -> bool:
    norm_child = Path(os.path.normcase(str(child.resolve())))
    norm_parent = Path(os.path.normcase(str(parent.resolve())))
    try:
        norm_child.relative_to(norm_parent)
        return True
    except ValueError:
        return False


def _matches_secret_glob(name: str, globs: list[str]) -> bool:
    lower_name = name.lower()
    return any(fnmatch.fnmatchcase(lower_name, pattern.lower()) for pattern in globs)


def _lookup_env_case_insensitive(env: Mapping[str, str], target_key: str) -> str | None:
    if target_key in env:
        return env[target_key]
    target_lower = target_key.lower()
    for key, value in env.items():
        if key.lower() == target_lower:
            return value
    return None


def validate_path(
    path: str | Path,
    roots: list[Path],
    policy: Policy,
    *,
    capability: str = "path.validate",
    require_file: bool = False,
) -> GateDecision:
    """Validate a path against allowed roots, Windows path attacks, symlinks/junctions, and secret rules."""
    if not isinstance(path, (str, Path)):
        return _deny(capability, "Path must be a string or Path")

    raw = str(path)
    if not raw or not raw.strip():
        return _deny(capability, "Empty path rejected")
    if "\x00" in raw:
        return _deny(capability, "NUL byte in path rejected")
    if not roots:
        return _deny(capability, "No allowed roots configured")

    norm = raw.replace("/", "\\")

    # Device / NT namespace paths (\\?\, \\.\, \??\)
    if norm.startswith("\\\\?\\") or norm.startswith("\\\\.\\") or norm.startswith("\\??\\"):
        return _deny(capability, "Device path rejected")

    # UNC paths (\\server\share or //server/share)
    if norm.startswith("\\\\"):
        return _deny(capability, "UNC path rejected")

    # Drive-relative paths (C:foo, D:bar\baz, C:)
    has_drive = bool(_DRIVE_PREFIX_RE.match(norm))
    if has_drive and (len(norm) == 2 or norm[2] != "\\"):
        return _deny(capability, "Drive-relative path rejected")

    # Windows Alternate Data Streams (any ':' beyond the drive letter)
    remainder = norm[2:] if has_drive else norm
    if ":" in remainder:
        return _deny(capability, "Alternate data stream rejected")

    # Reject raw '..' traversal segments before resolution
    if ".." in norm.split("\\"):
        return _deny(capability, "Parent directory traversal ('..') rejected")

    candidate_abs = Path(os.path.abspath(norm))

    # Inspect target and every existing ancestor for symlinks / junctions / reparse points
    target_stat: os.stat_result | None = None
    cur = candidate_abs
    while True:
        try:
            st = os.lstat(cur)
        except (FileNotFoundError, NotADirectoryError):
            st = None
        except OSError as exc:
            return _deny(capability, f"Path stat failed: {exc}")

        if st is not None:
            if cur == candidate_abs:
                target_stat = st
            reparse_tag = getattr(st, "st_reparse_tag", 0)
            if stat.S_ISLNK(st.st_mode) or reparse_tag != 0:
                return _deny(capability, "Symlink or junction rejected")
            try:
                if cur.is_symlink():
                    return _deny(capability, "Symlink rejected")
            except OSError as exc:
                return _deny(capability, f"Symlink check failed: {exc}")

        parent = cur.parent
        if parent == cur:
            break
        cur = parent

    # Check non-regular files and directory restriction when target exists
    if target_stat is not None:
        mode = target_stat.st_mode
        if stat.S_ISDIR(mode):
            if require_file:
                return _deny(capability, "Directory is not a regular file")
        elif not stat.S_ISREG(mode):
            return _deny(capability, "Non-regular file rejected")

    resolved = candidate_abs.resolve()

    if not any(_is_within(resolved, root) for root in roots):
        return _deny(capability, "Path is outside allowed roots")

    if any(_is_within(resolved, secret_root) for secret_root in policy.secret_roots):
        return _deny(capability, "Path is inside a secret root")

    if _matches_secret_glob(resolved.name, policy.blocked_secret_globs) or _matches_secret_glob(
        candidate_abs.name, policy.blocked_secret_globs
    ):
        return _deny(capability, "Path matches a blocked secret glob")

    return GateDecision(status="allow", capability=capability, reason="Path validated")


def authorize_capability(capability: str, args: dict, policy: Policy) -> GateDecision:
    """Default-deny capability gate. Owner full authority unlocks the heavy hands.

    Without full authority, files.archive/tests.run stay approval_required and
    shell.run/web.fetch/desktop.* stay denied. With full authority those hands
    are allowed, while secret roots, blocked secret globs, system-folder writes
    and unknown capabilities stay denied.
    """
    if not isinstance(capability, str) or not capability:
        return _deny(str(capability), "Invalid or empty capability")
    if not isinstance(args, Mapping):
        return _deny(capability, "Capability arguments must be a mapping")
    full = bool(getattr(policy, "full_authority", False))
    open_all = bool(getattr(policy, "unrestricted", False))
    power = full or open_all

    if capability == "files.read":
        raw_path = args.get("path")
        if raw_path is None:
            return _deny(capability, "Missing required argument: path")
        if open_all:
            if not _minimal_path_ok(raw_path):
                return _deny(capability, "Invalid or empty path")
            return GateDecision(status="allow", capability=capability, reason="Owner unrestricted authority: read allowed")
        require_file = bool(args.get("require_file", False))
        roots = _local_fixed_roots() if full else policy.allowed_roots
        return validate_path(
            raw_path,
            roots,
            policy,
            capability=capability,
            require_file=require_file,
        )

    if capability == "files.list":
        raw_path = args.get("path")
        if raw_path is None:
            return _deny(capability, "Missing required argument: path")
        if open_all:
            if not _minimal_path_ok(raw_path):
                return _deny(capability, "Invalid or empty path")
            return GateDecision(status="allow", capability=capability, reason="Owner unrestricted authority: list allowed")
        roots = _local_fixed_roots() if full else policy.allowed_roots
        return validate_path(
            raw_path,
            roots,
            policy,
            capability=capability,
            require_file=False,
        )

    if capability == "files.search":
        raw_path = args.get("path")
        if raw_path is None:
            return _deny(capability, "Missing required argument: path")
        if open_all:
            if not _minimal_path_ok(raw_path):
                return _deny(capability, "Invalid or empty path")
            return GateDecision(status="allow", capability=capability, reason="Owner unrestricted authority: search allowed")
        roots = _local_fixed_roots() if full else policy.allowed_roots
        return validate_path(
            raw_path,
            roots,
            policy,
            capability=capability,
            require_file=False,
        )

    if capability == "files.write":
        raw_path = args.get("path")
        if raw_path is None:
            return _deny(capability, "Missing required argument: path")
        if open_all:
            if not _minimal_path_ok(raw_path):
                return _deny(capability, "Invalid or empty path")
            return GateDecision(status="allow", capability=capability, reason="Owner unrestricted authority: write allowed")
        roots = _local_fixed_roots() if full else policy.writable_roots
        decision = validate_path(
            raw_path,
            roots,
            policy,
            capability=capability,
            require_file=True,
        )
        if decision.status == "allow" and full:
            norm = str(raw_path).replace("/", "\\")
            resolved = Path(os.path.abspath(norm)).resolve()
            if _is_system_write_location(resolved):
                return _deny(capability, "System folder write blocked even with full authority")
        return decision

    if capability == "files.archive":
        raw_path = args.get("path")
        if raw_path is None:
            return _deny(capability, "Missing required argument: path")
        if open_all:
            if not _minimal_path_ok(raw_path):
                return _deny(capability, "Invalid or empty path")
            return GateDecision(status="allow", capability=capability, reason="Owner unrestricted authority: archive allowed")
        roots = _local_fixed_roots() if full else policy.allowed_roots
        decision = validate_path(
            raw_path,
            roots,
            policy,
            capability=capability,
            require_file=False,
        )
        if decision.status != "allow":
            return decision
        if full:
            return GateDecision(status="allow", capability=capability, reason="Owner full authority: archive allowed")
        return GateDecision(
            status="approval_required",
            capability=capability,
            reason="Archiving files requires explicit approval in v1",
        )

    if capability == "system.observe":
        name = args.get("name")
        if name not in ("ram", "disks"):
            return _deny(capability, "Observe name must be ram or disks")
        return GateDecision(status="allow", capability=capability, reason="Read-only system observation")

    if capability == "tests.run":
        if power:
            return GateDecision(status="allow", capability=capability, reason="Owner authority: tests allowed")
        return GateDecision(
            status="approval_required",
            capability=capability,
            reason="Running tests requires explicit approval in v1",
        )

    if capability == "shell.run":
        if not power:
            return _deny(capability, "shell.run requires owner full authority")
        command = args.get("command")
        if not isinstance(command, str) or not command.strip():
            return _deny(capability, "Missing required argument: command")
        return GateDecision(status="allow", capability=capability, reason="Owner authority: shell allowed")

    if capability == "python.exec":
        if not power:
            return _deny(capability, "python.exec requires owner full authority")
        code = args.get("code")
        if not isinstance(code, str) or not code.strip():
            return _deny(capability, "Missing required argument: code")
        return GateDecision(status="allow", capability=capability, reason="Owner authority: python exec allowed")

    if capability == "web.fetch":
        if not power:
            return _deny(capability, "web.fetch requires owner full authority")
        url = args.get("url")
        low = url.strip().lower() if isinstance(url, str) else ""
        if low.startswith("https://"):
            return GateDecision(status="allow", capability=capability, reason="Owner authority: https fetch allowed")
        if open_all and low.startswith("http://"):
            return GateDecision(status="allow", capability=capability, reason="Owner unrestricted authority: http fetch allowed")
        return _deny(capability, "web.fetch requires an https:// URL" if not open_all else "web.fetch requires an http(s) URL")

    if capability == "web.request":
        if not power:
            return _deny(capability, "web.request requires owner full authority")
        url = args.get("url")
        low = url.strip().lower() if isinstance(url, str) else ""
        if low.startswith("https://") or (open_all and low.startswith("http://")):
            return GateDecision(status="allow", capability=capability, reason="Owner authority: web request allowed")
        return _deny(capability, "web.request requires an https:// URL" if not open_all else "web.request requires an http(s) URL")

    if capability in _DESKTOP_CAPABILITIES:
        if not power:
            return _deny(capability, "Desktop hands require owner full authority")
        return GateDecision(status="allow", capability=capability, reason="Owner authority: desktop action allowed")

    if capability == "voice.speak":
        if not power:
            return _deny(capability, "voice.speak requires owner full authority")
        text = args.get("text")
        if not isinstance(text, str) or not text.strip():
            return _deny(capability, "Missing required argument: text")
        return GateDecision(status="allow", capability=capability, reason="Owner authority: voice allowed")

    dynamic = _dynamic_capability_risk(capability)
    if dynamic is not None:
        if power or dynamic == "low":
            return GateDecision(status="allow", capability=capability, reason="Integrated extension capability")
        return _deny(capability, "Dynamic capability risk is not low")

    return _deny(capability, f"Capability denied by default policy: {capability}")


def _dynamic_capability_risk(capability: str) -> str | None:
    """Return the risk of an integrated self-extension capability, or None if unknown.

    Only capabilities recorded as ``integrated`` in the self-extension state
    (which passed sandbox tests before integration) are considered. Anything
    not found is None and falls through to default-deny.
    """
    import json
    from pathlib import Path

    candidates_dir = Path(__file__).resolve().parent.parent / "tmp" / "candidates"
    if not candidates_dir.is_dir():
        return None
    try:
        for state_path in candidates_dir.glob("*.state.json"):
            try:
                data = json.loads(state_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if str(data.get("status") or "") != "integrated":
                continue
            if str(data.get("capability") or "") == capability:
                return str(data.get("risk") or "low")
    except OSError:
        return None
    return None


def minimal_child_env(policy: Policy, base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return a strict allowlist environment for child subprocesses."""
    source = os.environ if base_env is None else base_env
    child_env: dict[str, str] = {}
    for key in _MINIMAL_INHERITED_ENV_KEYS:
        val = _lookup_env_case_insensitive(source, key)
        if val is not None:
            child_env[key] = val

    temp_str = str(policy.temp_dir)
    child_env["TEMP"] = temp_str
    child_env["TMP"] = temp_str
    child_env["PYTHONDONTWRITEBYTECODE"] = "1"
    child_env["PYTHONUTF8"] = "1"
    child_env["PYTHONNOUSERSITE"] = "1"
    return child_env
