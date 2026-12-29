"""Strict configuration, URL/header validation, and credential lookup."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping
from urllib.parse import urlparse

DEFAULT_SECRETS_DIR = Path(r"D:\.elora\secrets")
ALLOWED_EXTRA_HEADERS = frozenset(
    {
        "HTTP-Referer",
        "X-Title",
        "X-Request-Id",
        "Accept-Language",
    }
)
FORBIDDEN_HEADER_NAMES = frozenset(
    {
        "authorization",
        "host",
        "cookie",
        "set-cookie",
        "proxy-authorization",
        "content-length",
        "transfer-encoding",
        "connection",
        "upgrade",
    }
)
_KEY_ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
_SECRET_LIKE_RE = re.compile(r"(?:sk-|nvapi-|fai_|fm_|coa_|ghp_|github_pat_|AIza)")
_ALLOWED_DATA_CATEGORIES = frozenset({"chat", "code", "reasoning", "vision", "memory", "tools"})
_ALLOWED_CAPABILITIES = frozenset({"chat", "tools", "vision"})
_REQUIRED_LANES = ("fast", "coding", "reasoning", "vision")
_REQUIRED_SERVER_LIMITS = (
    "max_body_bytes",
    "max_threads",
    "max_sessions",
    "session_idle_ttl_s",
    "max_history_turns",
    "max_history_bytes",
    "read_timeout_s",
)


@dataclass(frozen=True)
class LaneTarget:
    provider: str
    base_url: str
    key_env: str
    model: str
    timeout_s: float
    enabled: bool = False
    billing_verified_at: str | None = None
    data_policy_reviewed: bool = False
    allowed_data_categories: tuple[str, ...] = ("chat",)
    supports_tools: bool = False
    capabilities: tuple[str, ...] = ("chat",)
    max_response_bytes: int = 1048576
    allow_env_proxy: bool = False
    extra_headers: dict[str, str] = field(default_factory=dict)

    @property
    def target_id(self) -> str:
        return f"{self.provider}:{self.model}"


@dataclass(frozen=True)
class ServerLimits:
    max_body_bytes: int
    max_threads: int
    max_sessions: int
    session_idle_ttl_s: int
    max_history_turns: int
    max_history_bytes: int
    read_timeout_s: int


@dataclass(frozen=True)
class Policy:
    allowed_roots: list[Path]
    writable_roots: list[Path]
    archive_root: Path
    secret_roots: list[Path]
    blocked_secret_globs: list[str]
    cooldown_s: int
    max_cooldown_s: int
    request_deadline_s: float
    max_loop_steps: int
    max_tool_output_chars: int
    lane_max_tokens: dict[str, int]
    ledger_max_bytes: int
    ledger_max_backups: int
    server_limits: ServerLimits
    temp_dir: Path = Path(r"D:\Developer\Caches\temp")
    full_authority: bool = False
    unrestricted: bool = False


def validate_provider_url(url: str) -> str:
    """Require clean HTTPS URL with no embedded credentials, query, or fragment."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Provider base_url must be a non-empty string")
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme != "https":
        raise ValueError(f"Provider base_url must use https:// (got scheme={parsed.scheme!r})")
    if not parsed.hostname:
        raise ValueError("Provider base_url must include a hostname")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Provider base_url must not contain embedded credentials")
    if parsed.query:
        raise ValueError("Provider base_url must not contain query strings")
    if parsed.fragment:
        raise ValueError("Provider base_url must not contain fragments")
    return cleaned.rstrip("/")


def validate_extra_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Allowlist safe extra headers and block sensitive/control headers and CRLF."""
    if not isinstance(headers, Mapping):
        raise ValueError("extra_headers must be an object")
    clean: dict[str, str] = {}
    for raw_k, raw_v in headers.items():
        if not isinstance(raw_k, str) or not isinstance(raw_v, str):
            raise ValueError("Header names and values must be strings")
        k = raw_k.strip()
        if "\r" in k or "\n" in k or "\r" in raw_v or "\n" in raw_v:
            raise ValueError(f"Header contains CRLF characters: {k!r}")
        if k.lower() in FORBIDDEN_HEADER_NAMES:
            raise ValueError(f"Forbidden header in extra_headers: {k!r}")
        if k not in ALLOWED_EXTRA_HEADERS:
            raise ValueError(f"Header not in allowlist: {k!r}")
        clean[k] = raw_v.strip()
    return clean


def _validate_no_secret_string(value: str, field_name: str) -> None:
    if _SECRET_LIKE_RE.search(value):
        raise ValueError(f"Secret-like string rejected in config field {field_name!r}")


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def load_lanes(path: Path) -> dict[str, list[LaneTarget]]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not raw:
        raise ValueError("lanes.json must be a non-empty JSON object")

    lanes: dict[str, list[LaneTarget]] = {}
    for lane_name, entries in raw.items():
        if not isinstance(entries, list):
            raise ValueError(f"Lane {lane_name!r} must be a list")
        seen_ids: set[str] = set()
        targets: list[LaneTarget] = []
        for idx, item in enumerate(entries):
            if not isinstance(item, dict):
                raise ValueError(f"Lane {lane_name!r}[{idx}] must be an object")
            provider = str(item.get("provider", "")).strip()
            model = str(item.get("model", "")).strip()
            key_env = str(item.get("key_env", "")).strip()
            if not provider or not model:
                raise ValueError(f"Lane {lane_name!r}[{idx}] missing provider or model")
            _validate_no_secret_string(provider, "provider")
            _validate_no_secret_string(model, "model")
            _validate_no_secret_string(key_env, "key_env")
            if not _KEY_ENV_RE.match(key_env):
                raise ValueError(f"Invalid key_env name in {lane_name!r}[{idx}]: {key_env!r}")
            base_url = validate_provider_url(item.get("base_url", ""))
            timeout_s = float(item.get("timeout_s", 0))
            if timeout_s <= 0 or timeout_s > 120:
                raise ValueError(f"Invalid timeout_s in {lane_name!r}[{idx}]: {timeout_s}")
            max_resp = int(item.get("max_response_bytes", 1048576))
            if max_resp <= 0 or max_resp > 16 * 1024 * 1024:
                raise ValueError(f"Invalid max_response_bytes in {lane_name!r}[{idx}]")
            enabled = item.get("enabled", False)
            reviewed = item.get("data_policy_reviewed", False)
            supports_tools = item.get("supports_tools", False)
            allow_env_proxy = item.get("allow_env_proxy", False)
            for bname, bval in (
                ("enabled", enabled),
                ("data_policy_reviewed", reviewed),
                ("supports_tools", supports_tools),
                ("allow_env_proxy", allow_env_proxy),
            ):
                if not isinstance(bval, bool):
                    raise ValueError(f"{bname} must be boolean in {lane_name!r}[{idx}]")
            bver = item.get("billing_verified_at", None)
            if bver is not None and (not isinstance(bver, str) or not bver.strip()):
                raise ValueError(f"billing_verified_at must be string or null in {lane_name!r}[{idx}]")
            cats = tuple(str(c) for c in item.get("allowed_data_categories", ["chat"]))
            if not cats or any(c not in _ALLOWED_DATA_CATEGORIES for c in cats):
                raise ValueError(f"Invalid allowed_data_categories in {lane_name!r}[{idx}]")
            caps = tuple(str(c) for c in item.get("capabilities", ["chat"]))
            if not caps or any(c not in _ALLOWED_CAPABILITIES for c in caps):
                raise ValueError(f"Invalid capabilities in {lane_name!r}[{idx}]")
            extra_headers = validate_extra_headers(item.get("extra_headers", {}))

            target = LaneTarget(
                provider=provider,
                base_url=base_url,
                key_env=key_env,
                model=model,
                timeout_s=timeout_s,
                enabled=enabled,
                billing_verified_at=bver,
                data_policy_reviewed=reviewed,
                allowed_data_categories=cats,
                supports_tools=supports_tools,
                capabilities=caps,
                max_response_bytes=max_resp,
                allow_env_proxy=allow_env_proxy,
                extra_headers=extra_headers,
            )
            if target.target_id in seen_ids:
                raise ValueError(f"Duplicate target {target.target_id!r} in lane {lane_name!r}")
            seen_ids.add(target.target_id)
            targets.append(target)
        lanes[lane_name] = targets
    return lanes


def load_policy(path: Path) -> Policy:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("policy.json must be a JSON object")

    def _paths(key: str) -> list[Path]:
        vals = raw.get(key)
        if not isinstance(vals, list) or not vals:
            raise ValueError(f"{key} must be a non-empty list")
        resolved: list[Path] = []
        for entry in vals:
            if not isinstance(entry, str) or not entry.strip():
                raise ValueError(f"Invalid path entry in {key}")
            resolved.append(Path(entry).resolve())
        return resolved

    allowed_roots = _paths("allowed_roots")
    writable_roots = _paths("writable_roots")
    secret_roots = _paths("secret_roots")
    archive_raw = raw.get("archive_root")
    if not isinstance(archive_raw, str) or not archive_raw.strip():
        raise ValueError("archive_root must be a non-empty string")
    archive_root = Path(archive_raw).resolve()

    # Reject UNC / device / C:\ paths for app-controlled writable/archive/temp locations
    def _reject_unsafe_loc(p: Path, raw_entry: str, label: str) -> None:
        if raw_entry.startswith(("\\\\", "//")):
            raise ValueError(f"{label} must not be UNC or device path: {raw_entry!r}")
        if p.drive and p.drive.upper() == "C:":
            raise ValueError(f"{label} on C: drive is forbidden: {p}")

    _reject_unsafe_loc(archive_root, archive_raw, "archive_root")
    temp_raw = str(raw.get("temp_dir", r"D:\Developer\Caches\temp"))
    temp_dir = Path(temp_raw).resolve()
    _reject_unsafe_loc(temp_dir, temp_raw, "temp_dir")

    # Enforce writable roots stay off C:/UNC and inside allowed_roots (containment permitted)
    for wr_raw, wr in zip(raw.get("writable_roots", []), writable_roots):
        _reject_unsafe_loc(wr, wr_raw, "Writable root")
        if not any(_is_within(wr, ar) for ar in allowed_roots):
            raise ValueError(f"Writable root must be contained within allowed_roots: {wr}")
        if any(_is_within(wr, sr) or _is_within(sr, wr) for sr in secret_roots):
            raise ValueError(f"Writable root overlaps secret_roots: {wr}")

    if any(_is_within(archive_root, sr) or _is_within(sr, archive_root) for sr in secret_roots):
        raise ValueError(f"archive_root overlaps secret_roots: {archive_root}")

    globs = raw.get("blocked_secret_globs")
    if not isinstance(globs, list) or not globs or not all(isinstance(g, str) and g for g in globs):
        raise ValueError("blocked_secret_globs must be a non-empty list of strings")

    cooldown_s = int(raw["cooldown_s"])
    max_cooldown_s = int(raw["max_cooldown_s"])
    request_deadline_s = float(raw["request_deadline_s"])
    max_loop_steps = int(raw["max_loop_steps"])
    max_tool_output_chars = int(raw["max_tool_output_chars"])
    ledger_max_bytes = int(raw["ledger_max_bytes"])
    ledger_max_backups = int(raw["ledger_max_backups"])
    if cooldown_s <= 0 or max_cooldown_s < cooldown_s or request_deadline_s <= 0:
        raise ValueError("Invalid cooldown or deadline values in policy.json")
    if max_loop_steps <= 0 or max_tool_output_chars <= 0:
        raise ValueError("Invalid loop/output bounds in policy.json")
    if ledger_max_bytes <= 0 or ledger_max_backups < 0:
        raise ValueError("Invalid ledger rotation values in policy.json")

    lmt_raw = raw.get("lane_max_tokens")
    if not isinstance(lmt_raw, dict):
        raise ValueError("lane_max_tokens must be an object")
    lane_max_tokens = {str(k): int(v) for k, v in lmt_raw.items()}
    for lane in _REQUIRED_LANES:
        if lane not in lane_max_tokens or lane_max_tokens[lane] <= 0:
            raise ValueError(f"lane_max_tokens missing or invalid for {lane!r}")

    sl_raw = raw.get("server_limits")
    if not isinstance(sl_raw, dict):
        raise ValueError("server_limits must be an object")
    for req in _REQUIRED_SERVER_LIMITS:
        if req not in sl_raw or int(sl_raw[req]) <= 0:
            raise ValueError(f"server_limits missing or invalid for {req!r}")
    server_limits = ServerLimits(**{k: int(sl_raw[k]) for k in _REQUIRED_SERVER_LIMITS})

    return Policy(
        allowed_roots=allowed_roots,
        writable_roots=writable_roots,
        archive_root=archive_root,
        secret_roots=secret_roots,
        blocked_secret_globs=list(globs),
        cooldown_s=cooldown_s,
        max_cooldown_s=max_cooldown_s,
        request_deadline_s=request_deadline_s,
        max_loop_steps=max_loop_steps,
        max_tool_output_chars=max_tool_output_chars,
        lane_max_tokens=lane_max_tokens,
        ledger_max_bytes=ledger_max_bytes,
        ledger_max_backups=ledger_max_backups,
        server_limits=server_limits,
        temp_dir=temp_dir,
    )


def resolve_key(
    key_env: str,
    env: Mapping[str, str] | None = None,
    secrets_dir: Path | None = None,
) -> str | None:
    """Resolve credential by env var name, then D:\\.elora\\secrets\\<lower>. Never prints value."""
    source_env = os.environ if env is None else env
    val = (source_env.get(key_env) or "").strip()
    if val:
        return val
    sdir = DEFAULT_SECRETS_DIR if secrets_dir is None else Path(secrets_dir)
    candidate = sdir / key_env.lower()
    if candidate.is_file():
        text = candidate.read_text(encoding="utf-8", errors="replace").strip()
        if text:
            return text
    return None
