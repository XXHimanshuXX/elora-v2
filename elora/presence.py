"""Authoritative backend presence state machine, authority splitter, and bounded event bus.

Pure Python stdlib. No PowerShell, no network, no blocking I/O in reducers.
``offline`` is intentionally NOT a backend state — it is rendered client-side
when stream heartbeats go stale.
"""

from __future__ import annotations

import collections
import secrets
import threading
import time
from typing import Any, Callable

from elora.router import redact_secrets

# Canonical 9 backend states, ordered from highest to lowest priority.
PRESENCE_PRIORITY: tuple[str, ...] = (
    "halted",
    "alert",
    "healing",
    "listening",
    "speaking",
    "acting",
    "thinking",
    "training",
    "standby",
)

_PRIORITY_SCORE: dict[str, int] = {
    "halted": 90,
    "alert": 80,
    "healing": 70,
    "listening": 60,
    "speaking": 50,
    "acting": 40,
    "thinking": 30,
    "training": 20,
    "standby": 10,
}

PRESENCE_STATES: frozenset[str] = frozenset(PRESENCE_PRIORITY)

EVENT_ORGANS: frozenset[str] = frozenset(
    {"host", "presence", "daemon", "router", "voice", "training", "authority", "memory", "desktop", "loop", "system"}
)
EVENT_SEVERITIES: frozenset[str] = frozenset({"info", "success", "warn", "error", "critical"})

HEARTBEAT_INTERVAL_S = 10.0


def telemetry_interval_s(state: str, *, desktop_armed: bool = False) -> float:
    """Adaptive telemetry cadence: slowest at standby, faster when active, fastest when Armed."""
    if desktop_armed:
        return 0.5
    if state in ("acting", "thinking", "speaking", "listening", "training", "healing", "alert"):
        return 1.5
    return 5.0


def reduce_presence(signals: dict[str, Any]) -> tuple[str, str, int]:
    """Deterministically resolve the single authoritative backend state from real signals.

    Returns ``(state, reason, priority)``.
    """
    if bool(signals.get("halted")):
        return "halted", str(signals.get("halted_reason") or "owner_halt"), _PRIORITY_SCORE["halted"]

    findings = signals.get("findings")
    has_findings = isinstance(findings, list) and len(findings) > 0
    heal_unhealthy = signals.get("heal_healthy") is False
    if has_findings:
        first_key = ""
        if isinstance(findings[0], dict):
            first_key = str(findings[0].get("key") or "finding")
        return "alert", f"finding:{first_key or 'active'}", _PRIORITY_SCORE["alert"]
    if heal_unhealthy:
        return "alert", "heal_unhealthy", _PRIORITY_SCORE["alert"]

    if bool(signals.get("healing")):
        return "healing", str(signals.get("healing_reason") or "repair_active"), _PRIORITY_SCORE["healing"]

    if bool(signals.get("listening")):
        return "listening", "voice_input_active", _PRIORITY_SCORE["listening"]

    if bool(signals.get("speaking")):
        return "speaking", "tts_playback_active", _PRIORITY_SCORE["speaking"]

    if int(signals.get("acting_count") or 0) > 0:
        return "acting", str(signals.get("acting_tool") or "tool_executing"), _PRIORITY_SCORE["acting"]

    if int(signals.get("thinking_count") or 0) > 0:
        return "thinking", str(signals.get("thinking_stage") or "model_active"), _PRIORITY_SCORE["thinking"]

    if bool(signals.get("training")):
        return "training", "self_training_running", _PRIORITY_SCORE["training"]

    return "standby", "idle_ready", _PRIORITY_SCORE["standby"]


class PresenceMachine:
    """Thread-safe stateful wrapper that keeps ``since_ts`` stable until state actually changes."""

    def __init__(self, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        now = float(clock())
        self._state = "standby"
        self._reason = "boot"
        self._priority = _PRIORITY_SCORE["standby"]
        self._since_ts = now
        self._transitions = 0

    def update(self, signals: dict[str, Any], *, now_ts: float | None = None) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Evaluate ``signals`` and return ``(current_snapshot, transition_or_None)``."""
        now = float(self._clock() if now_ts is None else now_ts)
        next_state, next_reason, next_prio = reduce_presence(signals)
        transition: dict[str, Any] | None = None
        with self._lock:
            if next_state != self._state:
                transition = {
                    "from": self._state,
                    "to": next_state,
                    "reason": next_reason,
                    "ts": round(now, 3),
                }
                self._state = next_state
                self._reason = next_reason
                self._priority = next_prio
                self._since_ts = now
                self._transitions += 1
            else:
                self._reason = next_reason
            snap = {
                "state": self._state,
                "reason": self._reason,
                "priority": self._priority,
                "since_ts": round(self._since_ts, 3),
                "transitions": self._transitions,
            }
        return snap, transition

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": self._state,
                "reason": self._reason,
                "priority": self._priority,
                "since_ts": round(self._since_ts, 3),
                "transitions": self._transitions,
            }


class DesktopGate:
    """Server-owned per-session desktop actuation latch. Separate from persisted owner authority."""

    def __init__(self, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._armed = False
        self._changed_ts = float(clock())
        self._changed_by = "init"

    def is_armed(self) -> bool:
        with self._lock:
            return self._armed

    def arm(self, *, by: str = "owner") -> dict[str, Any]:
        with self._lock:
            self._armed = True
            self._changed_ts = float(self._clock())
            self._changed_by = str(by or "owner")[:64]
            return self._snap_unlocked()

    def disarm(self, *, by: str = "owner") -> dict[str, Any]:
        with self._lock:
            self._armed = False
            self._changed_ts = float(self._clock())
            self._changed_by = str(by or "owner")[:64]
            return self._snap_unlocked()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._snap_unlocked()

    def _snap_unlocked(self) -> dict[str, Any]:
        return {
            "armed": self._armed,
            "changed_ts": round(self._changed_ts, 3),
            "changed_by": self._changed_by,
        }


def build_authority_snapshot(owner_info: dict[str, Any] | None, desktop_gate: DesktopGate) -> dict[str, Any]:
    """Return strictly separated owner authority and desktop gate state."""
    info = owner_info if isinstance(owner_info, dict) else {}
    granted = bool(info.get("granted", False))
    unrestricted = granted and bool(info.get("unrestricted", False))
    scopes_raw = info.get("scopes")
    scopes = [str(s) for s in scopes_raw] if isinstance(scopes_raw, list) else []
    gate = desktop_gate.snapshot()
    return {
        "owner_granted": granted,
        "unrestricted": unrestricted,
        "scopes": scopes,
        "granted_ts": info.get("granted_ts"),
        "desktop_armed": bool(gate["armed"]),
        "desktop_gate": gate,
    }


def _redact_payload(value: Any, *, depth: int = 0) -> Any:
    if depth > 4:
        return "[truncated]"
    if isinstance(value, str):
        return redact_secrets(value)[:400]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, list):
        return [_redact_payload(v, depth=depth + 1) for v in value[:20]]
    if isinstance(value, dict):
        return {str(k)[:64]: _redact_payload(v, depth=depth + 1) for k, v in list(value.items())[:24]}
    return redact_secrets(str(value))[:240]


class EventBus:
    """Thread-safe bounded ring-buffer event bus with monotonic sequence IDs and resume cursor."""

    def __init__(self, *, max_events: int = 256, boot_id: str | None = None, clock: Callable[[], float] = time.time) -> None:
        self.boot_id = boot_id or secrets.token_hex(6)
        self._max_events = max(16, int(max_events))
        self._clock = clock
        self._ring: collections.deque[tuple[int, dict[str, Any]]] = collections.deque(maxlen=self._max_events)
        self._seq = 0
        self._evicted = 0
        self._cond = threading.Condition()

    @property
    def current_seq(self) -> int:
        with self._cond:
            return self._seq

    @property
    def ring_len(self) -> int:
        with self._cond:
            return len(self._ring)

    def cursor(self) -> str:
        with self._cond:
            return f"{self.boot_id}:{self._seq}"

    def parse_cursor(self, raw: str | None) -> tuple[bool, int]:
        """Parse ``Last-Event-ID`` / cursor. Returns ``(same_boot, seq)``."""
        text = str(raw or "").strip()
        if not text:
            return True, self.current_seq
        if ":" in text:
            bid, seq_str = text.rsplit(":", 1)
            if not seq_str.isdigit():
                return False, 0
            return bid == self.boot_id, int(seq_str)
        if text.isdigit():
            return True, int(text)
        return False, 0

    def publish(
        self,
        organ: str,
        event_type: str,
        *,
        severity: str = "info",
        correlation_id: str = "",
        payload: dict[str, Any] | None = None,
        ttl_s: int = 60,
    ) -> dict[str, Any]:
        safe_organ = organ if organ in EVENT_ORGANS else "system"
        safe_sev = severity if severity in EVENT_SEVERITIES else "info"
        safe_payload = _redact_payload(payload if isinstance(payload, dict) else {})
        with self._cond:
            self._seq += 1
            seq = self._seq
            if len(self._ring) == self._max_events:
                self._evicted += 1
            ev = {
                "id": f"{self.boot_id}:{seq}",
                "ts": round(float(self._clock()), 3),
                "organ": safe_organ,
                "type": str(event_type or "event")[:64],
                "severity": safe_sev,
                "correlation_id": str(correlation_id or "")[:64],
                "payload": safe_payload,
                "ttl_s": max(5, min(3600, int(ttl_s))),
            }
            self._ring.append((seq, ev))
            self._cond.notify_all()
            return ev

    def read_since(self, cursor_raw: str | None) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        """Return ``(events, gap_event_or_None)`` for a resume cursor."""
        with self._cond:
            if not cursor_raw:
                return [], None
            text = str(cursor_raw).strip()
            same_boot = True
            last_seq = self._seq
            if ":" in text:
                bid, seq_str = text.rsplit(":", 1)
                if not seq_str.isdigit():
                    same_boot = False
                    last_seq = 0
                else:
                    same_boot = bid == self.boot_id
                    last_seq = int(seq_str)
            elif text.isdigit():
                last_seq = int(text)
            else:
                same_boot = False
                last_seq = 0

            if not same_boot:
                gap = {
                    "id": f"{self.boot_id}:{self._seq}",
                    "ts": round(float(self._clock()), 3),
                    "organ": "system",
                    "type": "gap",
                    "severity": "warn",
                    "correlation_id": "",
                    "payload": {"since": text[:64], "reason": "boot_changed", "cursor": f"{self.boot_id}:{self._seq}"},
                    "ttl_s": 30,
                }
                return [], gap

            earliest_seq = self._ring[0][0] if self._ring else self._seq + 1
            if self._evicted > 0 and last_seq < (earliest_seq - 1):
                gap = {
                    "id": f"{self.boot_id}:{self._seq}",
                    "ts": round(float(self._clock()), 3),
                    "organ": "system",
                    "type": "gap",
                    "severity": "warn",
                    "correlation_id": "",
                    "payload": {"since": text[:64], "reason": "evicted", "earliest_seq": earliest_seq, "cursor": f"{self.boot_id}:{self._seq}"},
                    "ttl_s": 30,
                }
                events = [ev for seq, ev in self._ring if seq > last_seq]
                return events, gap

            return [ev for seq, ev in self._ring if seq > last_seq], None

    def wait_for_events(self, after_seq: int, timeout_s: float) -> list[dict[str, Any]]:
        """Block up to ``timeout_s`` until at least one event with ``seq > after_seq`` exists."""
        deadline = time.monotonic() + max(0.05, timeout_s)
        with self._cond:
            while True:
                items = [ev for seq, ev in self._ring if seq > after_seq]
                if items:
                    return items
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return []
                self._cond.wait(timeout=rem)
