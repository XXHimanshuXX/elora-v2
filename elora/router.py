"""Hardened OpenAI-compatible failover router with metadata-only ledger."""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from elora.config import LaneTarget, Policy, resolve_key, validate_extra_headers, validate_provider_url

USER_AGENT = "ELORA-v2/2.0 (stdlib-urllib)"
_TOKEN_PATTERNS = re.compile(
    r"(?:Bearer\s+[A-Za-z0-9_\-\.=]{8,}|(?:sk|nvapi|fai|fm|coa|ghp|github_pat|AIza)[_\-]?[A-Za-z0-9_\-]{8,})",
    re.IGNORECASE,
)
_LEDGER_KEYS = ("ts", "request_id", "lane", "provider", "model", "outcome", "latency_ms", "attempts")


def redact_secrets(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    """Defense-in-depth masking for local diagnostics (never a primary secrecy guarantee)."""
    out = str(text or "")
    for sec in extra_secrets:
        if sec and len(sec) >= 6:
            out = out.replace(sec, "<REDACTED>")
    return _TOKEN_PATTERNS.sub("<REDACTED>", out)


def strip_thinking(text: str) -> str:
    """Best-effort formatting cleanup for balanced (including nested) <think>...</think> blocks.

    Not a confidentiality guarantee. Unclosed/malformed tags or thinking-only text
    are left intact so legitimate literal content is never silently discarded.
    """
    if not text or "<think>" not in text or "</think>" not in text:
        return text
    depth = 0
    i = 0
    n = len(text)
    chunks: list[str] = []
    start = 0
    while i < n:
        if text.startswith("<think>", i):
            if depth == 0:
                chunks.append(text[start:i])
            depth += 1
            i += 7
        elif text.startswith("</think>", i):
            if depth > 0:
                depth -= 1
                i += 8
                if depth == 0:
                    start = i
            else:
                i += 8
        else:
            i += 1
    if depth != 0:
        return text
    chunks.append(text[start:])
    cleaned = "".join(chunks).strip()
    return cleaned if cleaned else text.strip()


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse automatic redirects so Authorization headers never follow a 3xx."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"Redirect blocked ({code})", headers, fp)


def build_opener(allow_env_proxy: bool = False) -> urllib.request.OpenerDirector:
    handlers: list[urllib.request.BaseHandler] = [_NoRedirectHandler()]
    if not allow_env_proxy:
        handlers.insert(0, urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


@dataclass(frozen=True)
class RequestPolicy:
    approved_providers: frozenset[str]
    allowed_data_categories: frozenset[str] = frozenset({"chat"})


@dataclass
class RouterResult:
    ok: bool
    text: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    provider: str = ""
    model: str = ""
    outcome: str = "no_target"
    latency_ms: int = 0
    attempts: int = 0
    fallback_from: list[str] = field(default_factory=list)
    error_code: str = ""


class CircuitBreaker:
    """Epoch-persisted cooldown state (atomic temp-replace; last-write-wins across CLIs)."""

    def __init__(
        self,
        cooldown_s: int,
        max_cooldown_s: int = 3600,
        state_path: Path | None = None,
        max_entries: int = 64,
        clock: Callable[[], float] = time.time,
    ):
        self.cooldown_s = max(1, int(cooldown_s))
        self.max_cooldown_s = max(self.cooldown_s, int(max_cooldown_s))
        self.state_path = Path(state_path) if state_path is not None else None
        self.max_entries = max(1, int(max_entries))
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[str, float] = {}
        self._load()

    def _load(self) -> None:
        if self.state_path is None or not self.state_path.is_file():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._entries = {}
            return
        if not isinstance(raw, dict):
            self._entries = {}
            return
        now = self._clock()
        cleaned: dict[str, float] = {}
        for k, v in raw.items():
            if not isinstance(k, str):
                continue
            try:
                exp = float(v)
            except (TypeError, ValueError):
                continue
            if exp <= now:
                continue
            # Clamp unreasonable future timestamps (corrupt state / clock skew)
            if exp > now + self.max_cooldown_s:
                exp = now + self.max_cooldown_s
            cleaned[k] = exp
        self._entries = self._bound(cleaned)

    def _bound(self, entries: dict[str, float]) -> dict[str, float]:
        if len(entries) <= self.max_entries:
            return entries
        # Prefer longest remaining cooldown; on ties keep the most recently inserted.
        indexed = list(enumerate(entries.items()))
        keep = sorted(indexed, key=lambda item: (item[1][1], item[0]), reverse=True)[: self.max_entries]
        return {k: v for _, (k, v) in sorted(keep, key=lambda item: item[0])}

    def _save(self) -> None:
        if self.state_path is None:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(self._entries, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self.state_path)
        except OSError:
            pass

    def prune(self) -> None:
        with self._lock:
            now = self._clock()
            self._entries = self._bound({k: v for k, v in self._entries.items() if v > now})

    def is_open(self, key: str) -> bool:
        with self._lock:
            now = self._clock()
            exp = self._entries.get(key)
            if exp is None:
                return False
            if exp <= now:
                self._entries.pop(key, None)
                return False
            return True

    def trip(self, key: str, category: str = "transient") -> None:
        with self._lock:
            now = self._clock()
            dur = self.max_cooldown_s if category == "auth" else self.cooldown_s
            self._entries.pop(key, None)
            self._entries[key] = now + dur
            self._entries = self._bound({k: v for k, v in self._entries.items() if v > now})
            self._save()

    def active_count(self) -> int:
        self.prune()
        with self._lock:
            return len(self._entries)

    def clear(self) -> int:
        """Clear all open circuit-breaker cooldowns (returns count cleared)."""
        with self._lock:
            n = len(self._entries)
            self._entries.clear()
            self._save()
            return n


class MetadataLedger:
    """Thread-safe rotating JSONL ledger storing ONLY allowlisted metadata fields."""

    def __init__(self, path: Path, max_bytes: int = 1048576, max_backups: int = 3):
        self.path = Path(path)
        self.max_bytes = max(128, int(max_bytes))
        self.max_backups = max(0, int(max_backups))
        self._lock = threading.Lock()

    def _rotate_if_needed(self) -> None:
        if not self.path.is_file():
            return
        if self.path.stat().st_size < self.max_bytes:
            return
        if self.max_backups == 0:
            self.path.unlink(missing_ok=True)
            return
        oldest = self.path.with_name(f"{self.path.name}.{self.max_backups}")
        oldest.unlink(missing_ok=True)
        for i in range(self.max_backups - 1, 0, -1):
            src = self.path.with_name(f"{self.path.name}.{i}")
            if src.exists():
                os.replace(src, self.path.with_name(f"{self.path.name}.{i + 1}"))
        os.replace(self.path, self.path.with_name(f"{self.path.name}.1"))

    def record(
        self,
        *,
        request_id: str,
        lane: str,
        provider: str,
        model: str,
        outcome: str,
        latency_ms: int,
        attempts: int,
    ) -> None:
        row = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "request_id": str(request_id)[:64],
            "lane": str(lane)[:32],
            "provider": str(provider)[:40],
            "model": str(model)[:80],
            "outcome": str(outcome)[:32],
            "latency_ms": max(0, int(latency_ms)),
            "attempts": max(0, int(attempts)),
        }
        line = json.dumps({k: row[k] for k in _LEDGER_KEYS}, separators=(",", ":")) + "\n"
        with self._lock:
            try:
                if self.path.exists() and self.path.is_dir():
                    return
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._rotate_if_needed()
                with self.path.open("a", encoding="utf-8") as fh:
                    fh.write(line)
            except OSError:
                # Non-fatal: never drop a user reply if the ledger is full or unwritable
                pass


def _default_http(req: urllib.request.Request, timeout_s: float, target: LaneTarget):
    opener = build_opener(allow_env_proxy=target.allow_env_proxy)
    return opener.open(req, timeout=timeout_s)


def _classify_http_status(code: int) -> str:
    if code in (301, 302, 303, 307, 308):
        return "redirect_blocked"
    if code in (401, 403):
        return "auth"
    if code == 404:
        return "not_found"
    if code == 429:
        return "rate_limit"
    if 500 <= code < 600:
        return "server_error"
    return f"http_{code}"


class Router:
    """Privacy-aware, HTTPS-only OpenAI-compatible failover router."""

    def __init__(
        self,
        lanes: dict[str, list[LaneTarget]],
        policy: Policy,
        key_fn: Callable[[str], str | None] = resolve_key,
        http_fn: Callable | None = None,
        ledger: MetadataLedger | None = None,
        breaker: CircuitBreaker | None = None,
        mono_clock: Callable[[], float] = time.monotonic,
    ):
        self.lanes = lanes
        self.policy = policy
        self._key_fn = key_fn
        self._http_fn = _default_http if http_fn is None else http_fn
        self.ledger = ledger
        self.breaker = breaker or CircuitBreaker(policy.cooldown_s, policy.max_cooldown_s)
        self._mono = mono_clock
        self._ledger_cache_ts: float = -999.0
        self._ledger_cache: dict[str, tuple[float, float, int]] = {}

    def _load_ledger_ranking(self) -> dict[str, tuple[float, float, int]]:
        """Return ``lane:provider:model -> (ok_rate, avg_ms, total)`` cached for 5s."""
        if self.ledger is None:
            return {}
        now = self._mono()
        if (now - self._ledger_cache_ts) < 5.0:
            return self._ledger_cache
        self._ledger_cache_ts = now
        path = getattr(self.ledger, "path", None)
        if not path or not Path(path).is_file():
            self._ledger_cache = {}
            return self._ledger_cache
        counts: dict[str, list[int]] = {}
        lats: dict[str, list[int]] = {}
        try:
            lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()[-500:]
        except OSError:
            self._ledger_cache = {}
            return self._ledger_cache
        for line in lines:
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            key = f"{rec.get('lane')}:{rec.get('provider')}:{rec.get('model')}"
            bucket = counts.setdefault(key, [0, 0])
            bucket[1] += 1
            if rec.get("outcome") == "ok":
                bucket[0] += 1
                ms = rec.get("latency_ms")
                if isinstance(ms, (int, float)):
                    lats.setdefault(key, []).append(int(ms))
        out: dict[str, tuple[float, float, int]] = {}
        for key, (ok_n, total_n) in counts.items():
            samples = lats.get(key) or []
            avg_ms = sum(samples) / len(samples) if samples else 15000.0
            out[key] = (ok_n / total_n, avg_ms, total_n)
        self._ledger_cache = out
        return out

    def eligible_targets(
        self,
        lane: str,
        request_policy: RequestPolicy,
        tools: list[dict] | None = None,
        preferred_target: str | None = None,
        pin_target: bool = False,
    ) -> list[LaneTarget]:
        targets = self.lanes.get(lane, [])
        need_tools = bool(tools)
        out: list[LaneTarget] = []
        for t in targets:
            if not (t.enabled and t.billing_verified_at and t.data_policy_reviewed):
                continue
            if t.provider not in request_policy.approved_providers:
                continue
            if not request_policy.allowed_data_categories.issubset(set(t.allowed_data_categories)):
                continue
            if need_tools and not t.supports_tools:
                continue
            if self.breaker.is_open(t.target_id):
                continue
            if pin_target and preferred_target and t.target_id != preferred_target:
                continue
            out.append(t)
        if preferred_target and not pin_target:
            out.sort(key=lambda t: 0 if t.target_id == preferred_target else 1)
        elif not pin_target and self.ledger is not None and len(out) > 1:
            stats = self._load_ledger_ranking()
            if stats:
                def _rank(idx_target: tuple[int, LaneTarget]) -> tuple[int, float, float, int]:
                    idx, t = idx_target
                    info = stats.get(f"{lane}:{t.provider}:{t.model}")
                    if info is None or info[2] < 2:
                        # Neutral middle tier for untested routes so new targets stay discoverable
                        return (1, -0.70, 5000.0, idx)
                    ok_rate, avg_ms, _total = info
                    tier = 0 if ok_rate >= 0.5 else 2
                    return (tier, -ok_rate, avg_ms, idx)

                out = [t for _, t in sorted(enumerate(out), key=_rank)]
        return out

    def ask(
        self,
        messages: list[dict],
        lane: str,
        request_policy: RequestPolicy,
        tools: list[dict] | None = None,
        max_tokens: int | None = None,
        timeout_s: float | None = None,
        deadline_s: float | None = None,
        preferred_target: str | None = None,
        pin_target: bool = False,
    ) -> RouterResult:
        """Send one chat request with best-effort deadline and failover across approved targets."""
        req_id = uuid.uuid4().hex[:12]
        start_mono = self._mono()
        overall_deadline = start_mono + (
            self.policy.request_deadline_s if deadline_s is None else float(deadline_s)
        )
        token_limit = (
            self.policy.lane_max_tokens.get(lane, 1024) if max_tokens is None else int(max_tokens)
        )

        candidates = self.eligible_targets(
            lane,
            request_policy,
            tools=tools,
            preferred_target=preferred_target,
            pin_target=pin_target,
        )
        fallback_from: list[str] = []
        attempts = 0
        last_outcome = "no_target"

        for target in candidates:
            now_mono = self._mono()
            remaining = overall_deadline - now_mono
            if remaining <= 0:
                last_outcome = "deadline_exceeded"
                break

            key = self._key_fn(target.key_env)
            if not key:
                fallback_from.append(target.target_id)
                last_outcome = "missing_key"
                continue

            # Re-validate URL and headers before every outbound credentialed call
            base_url = validate_provider_url(target.base_url)
            safe_headers = validate_extra_headers(target.extra_headers)

            payload: dict = {
                "model": target.model,  # Verbatim — never strip prefixes
                "messages": messages,
                "max_tokens": token_limit,
                "stream": False,
            }
            if tools:
                payload["tools"] = tools

            headers = {
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
                "Authorization": f"Bearer {key}",
            }
            headers.update(safe_headers)

            req = urllib.request.Request(
                f"{base_url}/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            eff_timeout = min(
                float(target.timeout_s if timeout_s is None else timeout_s),
                remaining,
            )

            attempts += 1
            t0 = self._mono()
            outcome = "unknown"
            try:
                with self._http_fn(req, eff_timeout, target) as resp:
                    ctype = str(resp.headers.get("Content-Type", "")).lower()
                    if "json" not in ctype:
                        outcome = "bad_content_type"
                        raise ValueError(outcome)
                    raw_bytes = resp.read(target.max_response_bytes + 1)
                    if len(raw_bytes) > target.max_response_bytes:
                        outcome = "response_too_large"
                        raise ValueError(outcome)
                data = json.loads(raw_bytes.decode("utf-8"))
                if not isinstance(data, dict):
                    outcome = "bad_json"
                    raise ValueError(outcome)
                choices = data.get("choices")
                if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                    outcome = "bad_response"
                    raise ValueError(outcome)
                finish_reason = choices[0].get("finish_reason")
                if finish_reason is not None and not isinstance(finish_reason, str):
                    outcome = "bad_response"
                    raise ValueError(outcome)
                msg = choices[0].get("message")
                if not isinstance(msg, dict):
                    outcome = "bad_response"
                    raise ValueError(outcome)
                raw_content = msg.get("content")
                if raw_content is not None and not isinstance(raw_content, str):
                    outcome = "bad_response"
                    raise ValueError(outcome)
                raw_tool_calls = msg.get("tool_calls")
                tool_calls: list[dict] = []
                if raw_tool_calls is not None:
                    if not isinstance(raw_tool_calls, list):
                        outcome = "bad_response"
                        raise ValueError(outcome)
                    for tc in raw_tool_calls:
                        fn = tc.get("function") if isinstance(tc, dict) else None
                        if not isinstance(fn, dict) or not isinstance(fn.get("name"), str) or not fn.get("name"):
                            outcome = "bad_response"
                            raise ValueError(outcome)
                        tool_calls.append(tc)

                text = strip_thinking(raw_content) if isinstance(raw_content, str) else ""
                if not text.strip() and not tool_calls:
                    outcome = "empty_content"
                    raise ValueError(outcome)

                elapsed_ms = int((self._mono() - t0) * 1000)
                if self.ledger:
                    self.ledger.record(
                        request_id=req_id,
                        lane=lane,
                        provider=target.provider,
                        model=target.model,
                        outcome="ok",
                        latency_ms=elapsed_ms,
                        attempts=attempts,
                    )
                return RouterResult(
                    ok=True,
                    text=text,
                    tool_calls=tool_calls,
                    provider=target.provider,
                    model=target.model,
                    outcome="ok",
                    latency_ms=elapsed_ms,
                    attempts=attempts,
                    fallback_from=fallback_from,
                )
            except urllib.error.HTTPError as exc:
                try:
                    exc.close()
                except Exception:
                    pass
                outcome = _classify_http_status(exc.code)
                self.breaker.trip(target.target_id, outcome)
            except TimeoutError:
                outcome = "timeout"
                self.breaker.trip(target.target_id, outcome)
            except (urllib.error.URLError, OSError):
                outcome = "network_error"
                self.breaker.trip(target.target_id, outcome)
            except (UnicodeDecodeError, json.JSONDecodeError):
                outcome = "bad_json"
                self.breaker.trip(target.target_id, outcome)
            except ValueError:
                if outcome == "unknown":
                    outcome = "bad_response"
                self.breaker.trip(target.target_id, outcome)

            elapsed_ms = int((self._mono() - t0) * 1000)
            last_outcome = outcome
            fallback_from.append(target.target_id)
            if self.ledger:
                self.ledger.record(
                    request_id=req_id,
                    lane=lane,
                    provider=target.provider,
                    model=target.model,
                    outcome=outcome,
                    latency_ms=elapsed_ms,
                    attempts=attempts,
                )

        total_ms = int((self._mono() - start_mono) * 1000)
        return RouterResult(
            ok=False,
            outcome=last_outcome,
            latency_ms=total_ms,
            attempts=attempts,
            fallback_from=fallback_from,
            error_code=last_outcome,
        )
