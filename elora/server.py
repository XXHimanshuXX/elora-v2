"""Hardened loopback-only HTTP chat server with strict CSP and bounded sessions."""

from __future__ import annotations

import hmac
import html
import json
import re
import secrets
import select
import socket
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from elora.builder import BuildError, Builder
from elora.chats import ChatHistoryStore
from elora.config import Policy, ServerLimits
from elora.connectors import (
    connectors_status,
    create_backup,
    key_status_matrix,
    list_backups,
    project_context,
)
from elora.authority import load_authority
from elora.daemon import GoalQueue
from elora.events import (
    ApprovalQueue,
    ScheduleStore,
    collect_events,
    is_daemon_paused,
    set_daemon_paused,
)
from elora.hands import desktop as desktop_api
from elora.hands import desktop_hands
from elora.hands.registry import build_default_registry
from elora.learning import LearningStore
from elora.loop import run_goal
from elora.memory import delete_note, list_notes, save_note, search_vault
from elora.observatory import collect_observatory
from elora.persona import build_system_prompt
from elora.planner import decompose_goal, judge_result
from elora.presence import (
    HEARTBEAT_INTERVAL_S,
    DesktopGate,
    EventBus,
    PresenceMachine,
    build_authority_snapshot,
    telemetry_interval_s,
)
from elora.reflexes import ReflexEngine
from elora import voice as voice_mod
from elora import voice_studio
from elora.trainer import SelfTrainer
from elora.defense import DefenseAudit
from elora.router import RequestPolicy, Router, redact_secrets
from elora.self_extension import SelfExtensionHarness
from elora.skills import skills_prompt
from elora.wake import wake_status

CSP_HEADER = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self' blob:; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
TOKEN_PLACEHOLDER = "__ELORA_TOKEN__"
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_TRAINING_LOCK = threading.Lock()
_TRAINING_STATE: dict[str, Any] = {"running": False, "started_at": 0, "last_error": ""}
_STATIC_ALLOWLIST: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/v2": ("v2.html", "text/html; charset=utf-8"),
    "/v2.css": ("v2.css", "text/css; charset=utf-8"),
    "/v2.js": ("v2.js", "application/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/fonts/manrope.woff2": ("fonts/manrope.woff2", "font/woff2"),
    "/fonts/unbounded.woff2": ("fonts/unbounded.woff2", "font/woff2"),
    "/fonts/geist-mono.woff2": ("fonts/geist-mono.woff2", "font/woff2"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
}
_DEFAULT_UI_DIR = Path(__file__).resolve().parent.parent / "ui"
_PULSE_CACHE_TTL_S = 2.0
_EVOLUTION_MAX_TAIL = 200


def _read_json_safe(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def _read_jsonl_tail(path: Path, limit: int = _EVOLUTION_MAX_TAIL, *, max_bytes: int = 262_144) -> list[dict[str, Any]]:
    """Read up to ``limit`` valid JSON objects from the end of a JSONL file."""
    cap = max(1, min(_EVOLUTION_MAX_TAIL, int(limit)))
    if not path.is_file():
        return []
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
                raw = fh.read()
                nl = raw.find(b"\n")
                if nl >= 0:
                    raw = raw[nl + 1 :]
            else:
                raw = fh.read()
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for ln in raw.decode("utf-8", errors="replace").splitlines()[-cap:]:
        if not ln.strip():
            continue
        try:
            obj = json.loads(ln)
            if isinstance(obj, dict):
                out.append(obj)
        except json.JSONDecodeError:
            continue
    return out


def _file_sig(path: Path) -> tuple[int, int]:
    try:
        st = path.stat()
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return (0, 0)


def _trim_training_run(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    return {
        "ts": int(row.get("ts") or 0),
        "baseline_rate": float(row.get("baseline_rate") or 0.0),
        "treatment_rate": float(row.get("treatment_rate") or 0.0),
        "delta": float(row.get("delta") or 0.0),
        "promoted": bool(row.get("promoted", False)),
        "train_count": int(row.get("train_count") or 0),
        "heldout_count": int(row.get("heldout_count") or 0),
        "weak_origins": [str(x)[:60] for x in (row.get("weak_origins") or [])[:6]],
    }


def _last_reflection_line(path: Path) -> str:
    if not path.is_file():
        return ""
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            if size > 4096:
                fh.seek(size - 4096)
            raw = fh.read()
    except OSError:
        return ""
    lines = [ln.strip() for ln in raw.decode("utf-8", errors="replace").splitlines() if ln.strip()]
    if not lines:
        return ""
    return redact_secrets(lines[-1])[:280]


def _float_or_zero(val: Any, ndigits: int = 1) -> float:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return 0.0
    if num != num:
        return 0.0
    return round(num, ndigits)


def _int_or_zero(val: Any) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return 0


def _messages_byte_size(messages: list[dict]) -> int:
    return sum(len(str(m.get("content", "")).encode("utf-8")) for m in messages)


@dataclass
class _Session:
    last_used: float
    messages: list[dict] = field(default_factory=list)


class SessionStore:
    """Thread-safe LRU session store with idle TTL and turn/byte caps."""

    def __init__(
        self,
        *,
        max_sessions: int,
        idle_ttl_s: int,
        max_history_turns: int,
        max_history_bytes: int,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.max_sessions = max(1, int(max_sessions))
        self.idle_ttl_s = max(1, int(idle_ttl_s))
        self.max_history_turns = max(1, int(max_history_turns))
        self.max_history_bytes = max(1, int(max_history_bytes))
        self._clock = clock
        self._lock = threading.Lock()
        self._sessions: OrderedDict[str, _Session] = OrderedDict()

    def _prune_locked(self, now: float) -> None:
        expired = [sid for sid, sess in self._sessions.items() if now - sess.last_used >= self.idle_ttl_s]
        for sid in expired:
            self._sessions.pop(sid, None)

    def _trim_locked(self, sess: _Session) -> None:
        max_msgs = self.max_history_turns * 2
        while sess.messages and (
            len(sess.messages) > max_msgs or _messages_byte_size(sess.messages) > self.max_history_bytes
        ):
            if len(sess.messages) >= 2:
                del sess.messages[:2]
            else:
                sess.messages.clear()

    def get_history(self, session_id: str) -> list[dict]:
        with self._lock:
            now = self._clock()
            self._prune_locked(now)
            sess = self._sessions.get(session_id)
            if sess is None:
                return []
            sess.last_used = now
            self._sessions.move_to_end(session_id)
            return [dict(m) for m in sess.messages]

    def record_turn(self, session_id: str, user_text: str, assistant_text: str) -> None:
        with self._lock:
            now = self._clock()
            self._prune_locked(now)
            sess = self._sessions.get(session_id)
            if sess is None:
                while len(self._sessions) >= self.max_sessions:
                    self._sessions.popitem(last=False)
                sess = _Session(last_used=now)
                self._sessions[session_id] = sess
            else:
                sess.last_used = now
                self._sessions.move_to_end(session_id)
            sess.messages.append({"role": "user", "content": user_text})
            sess.messages.append({"role": "assistant", "content": assistant_text})
            self._trim_locked(sess)

    def active_count(self) -> int:
        with self._lock:
            self._prune_locked(self._clock())
            return len(self._sessions)


class _EloraRequestHandler(BaseHTTPRequestHandler):
    server: EloraHTTPServer
    protocol_version = "HTTP/1.1"

    def setup(self) -> None:
        self.timeout = float(self.server.limits.read_timeout_s)
        super().setup()

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        # Never log URLs, tokens, or request content.
        return

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", CSP_HEADER)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Connection", "close")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()
        self.close_connection = True
        if status >= 400 and self.command in ("POST", "PUT", "PATCH", "DELETE"):
            try:
                self.connection.shutdown(socket.SHUT_WR)
                deadline = time.monotonic() + 0.15
                drained = 0
                while drained < 16384 and time.monotonic() < deadline:
                    rlist, _, _ = select.select([self.connection], [], [], max(0.0, deadline - time.monotonic()))
                    if not rlist:
                        break
                    chunk = self.connection.recv(4096)
                    if not chunk:
                        break
                    drained += len(chunk)
            except OSError:
                pass

    def _send_json(
        self,
        status: int,
        payload: dict,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self._send_bytes(status, data, "application/json; charset=utf-8", extra_headers=extra_headers)

    def _check_host(self) -> bool:
        hosts = self.headers.get_all("Host")
        if not hosts or len(hosts) != 1:
            return False
        return hosts[0] == self.server.expected_host

    def _check_api_auth(self, *, require_origin: bool) -> bool:
        origins = self.headers.get_all("Origin") or []
        if require_origin:
            if len(origins) != 1 or origins[0] != self.server.expected_origin:
                return False
        elif origins:
            if len(origins) != 1 or origins[0] != self.server.expected_origin:
                return False

        clients = self.headers.get_all("X-Elora-Client") or []
        if len(clients) != 1 or clients[0] != "ui":
            return False

        tokens = self.headers.get_all("X-Elora-Token") or []
        if len(tokens) != 1:
            return False
        return hmac.compare_digest(
            tokens[0].encode("utf-8"),
            self.server.token.encode("utf-8"),
        )

    def _reject_host(self) -> None:
        self._send_json(403, {"ok": False, "error_code": "forbidden_host"})

    def _reject_auth(self) -> None:
        self._send_json(403, {"ok": False, "error_code": "forbidden"})

    def _reject_method(self, allow: str = "GET, POST") -> None:
        if not self._check_host():
            self._reject_host()
            return
        self._send_json(405, {"ok": False, "error_code": "method_not_allowed"}, extra_headers={"Allow": allow})

    def _route_path(self) -> str:
        return urlsplit(self.path).path

    def _read_body_bounded(self, *, allow_empty: bool = False) -> tuple[bytes | None, int | None]:
        if self.headers.get_all("Transfer-Encoding"):
            return None, 400
        lengths = self.headers.get_all("Content-Length") or []
        if not lengths:
            return (b"", None) if allow_empty else (None, 400)
        if len(lengths) != 1:
            return None, 400
        try:
            length = int(lengths[0])
        except ValueError:
            return None, 400
        if length < 0:
            return None, 400
        if length > self.server.limits.max_body_bytes:
            return None, 413
        if length == 0:
            return (b"", None) if allow_empty else (None, 400)
        try:
            raw = self.rfile.read(length)
        except (TimeoutError, OSError):
            return None, 400
        if len(raw) != length:
            return None, 400
        return raw, None

    def do_GET(self) -> None:  # noqa: N802
        if not self._check_host():
            self._reject_host()
            return

        path = self._route_path()
        if path in _STATIC_ALLOWLIST:
            _, ctype = _STATIC_ALLOWLIST[path]
            body = self.server.static_assets[path]
            self._send_bytes(200, body, ctype)
            return

        if path == "/api/status":
            if not self._check_api_auth(require_origin=False):
                self._reject_auth()
                return
            self._handle_status()
            return

        if path == "/api/observatory":
            if not self._check_api_auth(require_origin=False):
                self._reject_auth()
                return
            self._handle_observatory()
            return

        if path == "/api/windows":
            if not self._check_api_auth(require_origin=False):
                self._reject_auth()
                return
            self._handle_windows()
            return

        if path == "/api/screen/latest":
            if not self._check_api_auth(require_origin=False):
                self._reject_auth()
                return
            self._handle_screen_latest()
            return

        if path == "/api/sessions":
            if not self._check_api_auth(require_origin=False):
                self._reject_auth()
                return
            self._handle_sessions_list()
            return

        if path.startswith("/api/sessions/"):
            if not self._check_api_auth(require_origin=False):
                self._reject_auth()
                return
            sid = path.removeprefix("/api/sessions/")
            self._handle_session_get(sid)
            return

        if path == "/api/voice/status":
            if not self._check_api_auth(require_origin=False):
                self._reject_auth()
                return
            self._handle_voice_status()
            return

        if path == "/api/defense":
            if not self._check_api_auth(require_origin=False):
                self._reject_auth()
                return
            self._handle_defense()
            return

        if path == "/api/ops":
            if not self._check_api_auth(require_origin=False):
                self._reject_auth()
                return
            self._handle_ops()
            return

        if path == "/api/memory":
            if not self._check_api_auth(require_origin=False):
                self._reject_auth()
                return
            self._handle_memory_get()
            return

        get_routes = {
            "/api/pulse": self._handle_pulse,
            "/api/evolution": self._handle_evolution,
            "/api/events": self._handle_events_get,
            "/api/approvals": self._handle_approvals_get,
            "/api/shipyard": self._handle_shipyard_get,
            "/api/schedules": self._handle_schedules_get,
            "/api/daemon/pause": self._handle_daemon_pause_get,
            "/api/keys": self._handle_keys_get,
            "/api/connectors": self._handle_connectors_get,
            "/api/project": self._handle_project_get,
            "/api/backups": self._handle_backups_get,
            "/api/voice/studio": self._handle_voice_studio_get,
            "/api/training": self._handle_training_get,
            "/api/v2/snapshot": self._handle_v2_snapshot,
            "/api/v2/stream": self._handle_v2_stream,
            "/api/v2/windows": self._handle_v2_windows,
            "/api/v2/reflexes": self._handle_v2_reflexes,
        }
        if path in get_routes:
            if not self._check_api_auth(require_origin=False):
                self._reject_auth()
                return
            get_routes[path]()
            return

        if path in (
            "/api/chat",
            "/api/chat/stream",
            "/api/shutdown",
            "/api/screen",
            "/api/action",
            "/api/sessions/archive",
            "/api/voice/speak",
            "/api/voice/listen",
            "/api/voice/device",
            "/api/voice/level",
            "/api/voice/tts",
            "/api/voice/studio/save",
            "/api/voice/studio/select",
            "/api/voice/studio/delete",
            "/api/voice/studio/autonomy",
            "/api/voice/studio/render",
            "/api/voice/studio/stop",
            "/api/voice/transcribe",
            "/api/training/toggle",
            "/api/training/run",
            "/api/v2/halt",
            "/api/v2/desktop/arm",
            "/api/v2/desktop/action",
            "/api/v2/reflexes/toggle",
            "/api/goals",
            "/api/memory/delete",
            "/api/approvals/decide",
            "/api/shipyard/action",
            "/api/schedules/toggle",
            "/api/schedules/delete",
            "/api/cooldowns/clear",
            "/api/backup",
        ):
            self._send_json(405, {"ok": False, "error_code": "method_not_allowed"}, extra_headers={"Allow": "POST"})
            return

        self._send_json(404, {"ok": False, "error_code": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        if not self._check_host():
            self._reject_host()
            return

        path = self._route_path()
        if path == "/api/chat":
            if not self._check_api_auth(require_origin=True):
                self._reject_auth()
                return
            self._handle_chat()
            return

        if path == "/api/screen":
            if not self._check_api_auth(require_origin=True):
                self._reject_auth()
                return
            self._handle_screen_capture()
            return

        if path == "/api/action":
            if not self._check_api_auth(require_origin=True):
                self._reject_auth()
                return
            self._handle_action()
            return

        if path == "/api/sessions/archive":
            if not self._check_api_auth(require_origin=True):
                self._reject_auth()
                return
            self._handle_session_archive()
            return

        if path == "/api/shutdown":
            if not self._check_api_auth(require_origin=True):
                self._reject_auth()
                return
            self._handle_shutdown()
            return

        if path == "/api/voice/speak":
            if not self._check_api_auth(require_origin=True):
                self._reject_auth()
                return
            self._handle_voice_speak()
            return

        if path == "/api/voice/listen":
            if not self._check_api_auth(require_origin=True):
                self._reject_auth()
                return
            self._handle_voice_listen()
            return

        if path == "/api/voice/device":
            if not self._check_api_auth(require_origin=True):
                self._reject_auth()
                return
            self._handle_voice_device()
            return

        if path == "/api/goals":
            if not self._check_api_auth(require_origin=True):
                self._reject_auth()
                return
            self._handle_goal_add()
            return

        if path == "/api/memory":
            if not self._check_api_auth(require_origin=True):
                self._reject_auth()
                return
            self._handle_memory_save()
            return

        if path == "/api/memory/delete":
            if not self._check_api_auth(require_origin=True):
                self._reject_auth()
                return
            self._handle_memory_delete()
            return

        post_routes = {
            "/api/chat/stream": self._handle_chat_stream,
            "/api/approvals": self._handle_approvals_add,
            "/api/approvals/decide": self._handle_approvals_decide,
            "/api/shipyard/action": self._handle_shipyard_action,
            "/api/schedules": self._handle_schedules_add,
            "/api/schedules/toggle": self._handle_schedules_toggle,
            "/api/schedules/delete": self._handle_schedules_delete,
            "/api/daemon/pause": self._handle_daemon_pause_set,
            "/api/cooldowns/clear": self._handle_cooldowns_clear,
            "/api/backup": self._handle_backup_create,
            "/api/voice/level": self._handle_voice_level,
            "/api/voice/tts": self._handle_voice_tts,
            "/api/voice/studio/save": self._handle_voice_studio_save,
            "/api/voice/studio/select": self._handle_voice_studio_select,
            "/api/voice/studio/delete": self._handle_voice_studio_delete,
            "/api/voice/studio/autonomy": self._handle_voice_studio_autonomy,
            "/api/voice/studio/render": self._handle_voice_studio_render,
            "/api/voice/studio/stop": self._handle_voice_studio_stop,
            "/api/voice/transcribe": self._handle_voice_transcribe,
            "/api/training/toggle": self._handle_training_toggle,
            "/api/training/run": self._handle_training_run,
            "/api/v2/halt": self._handle_v2_halt,
            "/api/v2/desktop/arm": self._handle_v2_desktop_arm,
            "/api/v2/desktop/action": self._handle_v2_desktop_action,
            "/api/v2/reflexes/toggle": self._handle_v2_reflexes_toggle,
        }
        if path in post_routes:
            if not self._check_api_auth(require_origin=True):
                self._reject_auth()
                return
            post_routes[path]()
            return

        if path in _STATIC_ALLOWLIST or path in (
            "/api/status",
            "/api/pulse",
            "/api/evolution",
            "/api/observatory",
            "/api/windows",
            "/api/screen/latest",
            "/api/voice/status",
            "/api/defense",
            "/api/ops",
            "/api/events",
            "/api/shipyard",
            "/api/keys",
            "/api/connectors",
            "/api/project",
            "/api/backups",
            "/api/voice/studio",
            "/api/training",
            "/api/v2/snapshot",
            "/api/v2/stream",
            "/api/v2/windows",
            "/api/v2/reflexes",
        ):
            self._send_json(405, {"ok": False, "error_code": "method_not_allowed"}, extra_headers={"Allow": "GET"})
            return

        self._send_json(404, {"ok": False, "error_code": "not_found"})

    def do_HEAD(self) -> None:  # noqa: N802
        self._reject_method()

    def do_PUT(self) -> None:  # noqa: N802
        self._reject_method()

    def do_DELETE(self) -> None:  # noqa: N802
        self._reject_method()

    def do_PATCH(self) -> None:  # noqa: N802
        self._reject_method()

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._reject_method()

    def do_TRACE(self) -> None:  # noqa: N802
        self._reject_method()

    def do_CONNECT(self) -> None:  # noqa: N802
        self._reject_method()

    def _ledger_stats(self) -> dict[str, dict]:
        ledger_path = self.server.persona_path.parent / "ledger.jsonl"
        if not ledger_path.is_file():
            return {}
        counts: dict[str, list[int]] = {}
        lats: dict[str, list[int]] = {}
        try:
            lines = ledger_path.read_text(encoding="utf-8", errors="replace").splitlines()[-500:]
        except OSError:
            return {}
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
        out: dict[str, dict] = {}
        for key, (ok_n, total_n) in counts.items():
            samples = lats.get(key) or []
            out[key] = {
                "ok": ok_n,
                "total": total_n,
                "ok_rate": round(ok_n / total_n, 2) if total_n else None,
                "avg_ms": int(sum(samples) / len(samples)) if samples else None,
            }
        return out

    def _handle_status(self) -> None:
        router = self.server.router
        ledger = self._ledger_stats()
        lanes_summary: dict[str, list[dict]] = {}
        for lane_name, targets in router.lanes.items():
            lanes_summary[lane_name] = [
                {
                    "provider": t.provider,
                    "model": t.model,
                    "enabled": bool(t.enabled),
                    "supports_tools": bool(t.supports_tools),
                    "cooling_down": router.breaker.is_open(t.target_id),
                    "health": ledger.get(f"{lane_name}:{t.provider}:{t.model}"),
                }
                for t in targets
            ]
        self._send_json(
            200,
            {
                "ok": True,
                "lanes": lanes_summary,
                "cooldowns": router.breaker.active_count(),
                "active_sessions": self.server.sessions.active_count(),
            },
        )

    def _handle_ops(self) -> None:
        state_dir = self.server.persona_path.parent.parent / "state"
        def _read_json(name: str) -> dict:
            p = state_dir / name
            if not p.is_file():
                return {}
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
            except (OSError, json.JSONDecodeError):
                return {}

        def _read_jsonl(name: str, limit: int = 20) -> list[dict]:
            p = state_dir / name
            if not p.is_file():
                return []
            out: list[dict] = []
            try:
                lines = p.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
            except OSError:
                return []
            for ln in lines:
                try:
                    item = json.loads(ln)
                    if isinstance(item, dict):
                        out.append(item)
                except json.JSONDecodeError:
                    continue
            return out

        daemon_status = _read_json("status.json")
        daemon_age_s = None
        if daemon_status.get("updated_ts"):
            daemon_age_s = max(0, int(time.time()) - int(daemon_status["updated_ts"]))
        goals = GoalQueue(state_dir / "goals.json").list()
        actions = _read_jsonl("actions.jsonl", 20)
        for act in actions:
            for k in ("command", "code", "output", "url"):
                if k in act and isinstance(act[k], str):
                    act[k] = redact_secrets(act[k])[:300]
        lessons = LearningStore(state_dir).load_lessons()
        wake_info = wake_status(state_dir)
        auth = load_authority(state_dir / "authority.json")
        self._send_json(
            200,
            {
                "ok": True,
                "daemon": {
                    "alive": daemon_age_s is not None and daemon_age_s <= 120,
                    "age_s": daemon_age_s,
                    **daemon_status,
                },
                "wake": wake_info,
                "authority": auth,
                "goals": goals[-25:][::-1],
                "actions": actions[::-1],
                "lessons": lessons,
                "ts": int(time.time()),
            },
        )

    def _handle_memory_get(self) -> None:
        from urllib.parse import parse_qs

        qs = parse_qs(urlsplit(self.path).query)
        q = (qs.get("q") or [""])[0].strip()
        mem_dir = self.server.persona_path.parent
        state_dir = mem_dir.parent / "state"
        notes = list_notes(mem_dir)
        lessons = LearningStore(state_dir).load_lessons()
        hits = search_vault(mem_dir, q, limit=20) if q else []
        self._send_json(
            200,
            {
                "ok": True,
                "query": q,
                "notes": notes,
                "lessons": lessons,
                "hits": hits,
            },
        )

    def _handle_memory_save(self) -> None:
        raw, err_status = self._read_body_bounded(allow_empty=False)
        if err_status is not None or raw is None:
            self._send_json(err_status or 400, {"ok": False, "error_code": "bad_request"})
            return
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"ok": False, "error_code": "invalid_json"})
            return
        if not isinstance(data, dict):
            self._send_json(400, {"ok": False, "error_code": "invalid_payload"})
            return
        topic = str(data.get("topic") or "").strip()
        content = str(data.get("content") or "").strip()
        try:
            note = save_note(self.server.persona_path.parent, topic, content)
        except ValueError as exc:
            self._send_json(400, {"ok": False, "error_code": "invalid_note", "error": str(exc)})
            return
        self._send_json(200, {"ok": True, "note": note})

    def _handle_memory_delete(self) -> None:
        raw, err_status = self._read_body_bounded(allow_empty=False)
        if err_status is not None or raw is None:
            self._send_json(err_status or 400, {"ok": False, "error_code": "bad_request"})
            return
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"ok": False, "error_code": "invalid_json"})
            return
        slug = str(data.get("slug") or "").strip() if isinstance(data, dict) else ""
        try:
            deleted = delete_note(self.server.persona_path.parent, slug)
        except ValueError as exc:
            self._send_json(400, {"ok": False, "error_code": "invalid_slug", "error": str(exc)})
            return
        self._send_json(200 if deleted else 404, {"ok": deleted, "slug": slug})

    def _handle_goal_add(self) -> None:
        raw, err_status = self._read_body_bounded(allow_empty=False)
        if err_status is not None or raw is None:
            self._send_json(err_status or 400, {"ok": False, "error_code": "bad_request"})
            return
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"ok": False, "error_code": "invalid_json"})
            return
        title = str(data.get("title") or "").strip() if isinstance(data, dict) else ""
        if not title:
            self._send_json(400, {"ok": False, "error_code": "invalid_title"})
            return
        lane = str(data.get("lane") or "coding").strip()
        if lane not in self.server.router.lanes:
            lane = "coding" if "coding" in self.server.router.lanes else next(iter(self.server.router.lanes), "fast")
        state_dir = self.server.persona_path.parent.parent / "state"
        queue = GoalQueue(state_dir / "goals.json")
        goal = queue.enqueue(title, lane=lane, origin="ui")
        self._send_json(200, {"ok": True, "goal": goal})

    # ----- Command Centre Wave 3 handlers -----

    def _repo_root(self) -> Path:
        return self.server.persona_path.parent.parent

    def _state_dir(self) -> Path:
        return self._repo_root() / "state"

    def _read_json_body(self) -> dict | None:
        raw, err_status = self._read_body_bounded(allow_empty=True)
        if err_status is not None or raw is None:
            self._send_json(err_status or 400, {"ok": False, "error_code": "bad_request"})
            return None
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"ok": False, "error_code": "invalid_json"})
            return None
        if not isinstance(data, dict):
            self._send_json(400, {"ok": False, "error_code": "invalid_payload"})
            return None
        return data

    def _handle_events_get(self) -> None:
        from urllib.parse import parse_qs

        qs = parse_qs(urlsplit(self.path).query)
        kind = (qs.get("kind") or ["all"])[0]
        try:
            limit = int((qs.get("limit") or ["80"])[0])
        except ValueError:
            limit = 80
        events = collect_events(self._state_dir(), root=self._repo_root(), kind=kind, limit=limit)
        self._send_json(200, {"ok": True, "events": events, "kind": kind})

    def _handle_approvals_get(self) -> None:
        items = ApprovalQueue(self._state_dir() / "approvals.json").list(limit=60)
        pending = sum(1 for i in items if i.get("status") == "pending")
        self._send_json(200, {"ok": True, "approvals": items, "pending": pending})

    def _handle_approvals_add(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        summary = str(data.get("summary") or "").strip()
        if not summary:
            self._send_json(400, {"ok": False, "error_code": "invalid_summary"})
            return
        item = ApprovalQueue(self._state_dir() / "approvals.json").request(
            str(data.get("kind") or "action"),
            summary,
            detail=str(data.get("detail") or ""),
            risk=str(data.get("risk") or "medium"),
            payload=data.get("payload") if isinstance(data.get("payload"), dict) else {},
        )
        self._send_json(200, {"ok": True, "approval": item})

    def _handle_approvals_decide(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        aid = str(data.get("id") or "").strip()
        dec = str(data.get("decision") or "").strip()
        try:
            updated = ApprovalQueue(self._state_dir() / "approvals.json").decide(
                aid, dec, note=str(data.get("note") or "")
            )
        except ValueError as exc:
            self._send_json(400, {"ok": False, "error_code": "invalid_decision", "error": str(exc)})
            return
        if updated is None:
            self._send_json(404, {"ok": False, "error_code": "not_found"})
            return
        self._send_json(200, {"ok": True, "approval": updated})

    def _handle_shipyard_get(self) -> None:
        root = self._repo_root()
        builds_dir = root / "tmp" / "builds"
        builds: list[dict] = []
        if builds_dir.is_dir():
            for d in sorted(builds_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
                if not d.is_dir():
                    continue
                meta_p = d / "build_result.json"
                meta: dict = {}
                if meta_p.is_file():
                    try:
                        meta = json.loads(meta_p.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        meta = {}
                dist_dir = d / "dist"
                packages = sorted(p.name for p in dist_dir.glob("*.zip")) if dist_dir.is_dir() else []
                builds.append({
                    "name": d.name,
                    "ok": bool(meta.get("ok")),
                    "ts": meta.get("ts"),
                    "files": meta.get("files") or [],
                    "rounds": meta.get("rounds", 0),
                    "package": meta.get("package"),
                    "packages": packages,
                })
        ext_harness = SelfExtensionHarness(root)
        proposals = ext_harness.list_proposals()
        dep_log = root / "tmp" / "deployed" / "deployments.jsonl"
        deployments: list[dict] = []
        if dep_log.is_file():
            for ln in dep_log.read_text(encoding="utf-8", errors="replace").splitlines()[-20:]:
                try:
                    item = json.loads(ln)
                    if isinstance(item, dict):
                        deployments.append(item)
                except json.JSONDecodeError:
                    continue
        self._send_json(200, {
            "ok": True,
            "builds": builds,
            "extensions": proposals,
            "deployments": deployments[::-1],
        })

    def _handle_shipyard_action(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        action = str(data.get("action") or "").strip()
        name = str(data.get("name") or "").strip()
        version = str(data.get("version") or "0.1.0").strip()
        root = self._repo_root()
        if not action or not name:
            self._send_json(400, {"ok": False, "error_code": "invalid_request"})
            return
        try:
            if action == "pack":
                b = Builder(root / "tmp" / "builds", name=name)
                res = b.package(version=version)
                self._send_json(200, {"ok": True, "action": action, "result": dict(res)})
                return
            if action == "deploy":
                b = Builder(root / "tmp" / "builds", name=name)
                res = b.deploy(root / "tmp" / "deployed", version=version)
                self._send_json(200, {"ok": bool(res.get("ok")), "action": action, "result": dict(res)})
                return
            if action == "rollback":
                res = Builder.rollback_deploy(root / "tmp" / "deployed", name)
                self._send_json(200 if res.get("ok") else 400, {"ok": bool(res.get("ok")), "action": action, "result": dict(res)})
                return
            if action in ("extension_test", "extension_integrate", "extension_rollback"):
                h = SelfExtensionHarness(root)
                if action == "extension_test":
                    ok = h.test(name)
                elif action == "extension_integrate":
                    ok = h.integrate(name)
                else:
                    ok = h.rollback(name)
                self._send_json(200, {"ok": bool(ok), "action": action, "name": name})
                return
        except BuildError as exc:
            self._send_json(400, {"ok": False, "error_code": "build_error", "error": str(exc)})
            return
        self._send_json(400, {"ok": False, "error_code": "unknown_action"})

    def _handle_schedules_get(self) -> None:
        items = ScheduleStore(self._state_dir() / "schedules.json").list()
        self._send_json(200, {"ok": True, "schedules": items})

    def _handle_schedules_add(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        title = str(data.get("title") or "").strip()
        try:
            interval_s = int(data.get("interval_s", 3600))
            sched = ScheduleStore(self._state_dir() / "schedules.json").add(
                title, interval_s, lane=str(data.get("lane") or "coding")
            )
        except (ValueError, TypeError) as exc:
            self._send_json(400, {"ok": False, "error_code": "invalid_schedule", "error": str(exc)})
            return
        self._send_json(200, {"ok": True, "schedule": sched})

    def _handle_schedules_toggle(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        updated = ScheduleStore(self._state_dir() / "schedules.json").toggle(
            str(data.get("id") or ""), bool(data.get("enabled", True))
        )
        self._send_json(200 if updated else 404, {"ok": bool(updated), "schedule": updated})

    def _handle_schedules_delete(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        ok = ScheduleStore(self._state_dir() / "schedules.json").delete(str(data.get("id") or ""))
        self._send_json(200 if ok else 404, {"ok": ok})

    def _handle_daemon_pause_get(self) -> None:
        self._send_json(200, {"ok": True, "paused": is_daemon_paused(self._state_dir())})

    def _handle_daemon_pause_set(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        paused = set_daemon_paused(self._state_dir(), bool(data.get("paused", False)))
        self._send_json(200, {"ok": True, "paused": paused})

    def _handle_keys_get(self) -> None:
        keys = key_status_matrix(self._repo_root() / "config" / "lanes.json")
        self._send_json(200, {"ok": True, "keys": keys})

    def _handle_cooldowns_clear(self) -> None:
        cleared = self.server.router.breaker.clear()
        self._send_json(200, {"ok": True, "cleared": cleared})

    def _handle_connectors_get(self) -> None:
        try:
            items = connectors_status(self._repo_root(), self._repo_root() / "config" / "lanes.json")
            self._send_json(200, {"ok": True, "connectors": items})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error_code": "connectors_error", "error": type(exc).__name__})

    def _handle_project_get(self) -> None:
        self._send_json(200, {"ok": True, "project": project_context(self._repo_root())})

    def _handle_backups_get(self) -> None:
        self._send_json(200, {"ok": True, "backups": list_backups(self._repo_root())})

    def _handle_backup_create(self) -> None:
        res = create_backup(self._repo_root())
        self._send_json(200, res)

    def _handle_voice_level(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        try:
            dur = float(data.get("duration", 1.0))
        except (TypeError, ValueError):
            dur = 1.0
        dev = data.get("device")
        res = voice_mod.measure_input_level(duration_s=dur, device=(str(dev) if dev else None))
        self._send_json(200 if res.get("ok") else 400, res)

    def _handle_voice_tts(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        voice_name = data.get("voice")
        rate = data.get("rate")
        try:
            rate_i = int(rate) if rate is not None else None
        except (TypeError, ValueError):
            self._send_json(400, {"ok": False, "error_code": "invalid_rate"})
            return
        res = voice_mod.set_tts_settings(
            voice_name=(str(voice_name) if voice_name is not None else None),
            rate=rate_i,
        )
        self._send_json(200, res)

    def _handle_voice_studio_get(self) -> None:
        self._send_json(200, voice_studio.get_studio_state())

    def _handle_voice_studio_save(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        res = voice_studio.save_profile(data)
        self._send_json(200 if res.get("ok") else 400, res)

    def _handle_voice_studio_select(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        res = voice_studio.select_profile(str(data.get("slug") or ""))
        self._send_json(200 if res.get("ok") else 404, res)

    def _handle_voice_studio_delete(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        res = voice_studio.delete_profile(str(data.get("slug") or ""))
        self._send_json(200 if res.get("ok") else 400, res)

    def _handle_voice_studio_autonomy(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        res = voice_studio.set_autonomy_settings(data)
        self._send_json(200, res)

    def _handle_voice_studio_render(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        text = str(data.get("text") or "I am ELORA. Autonomous voice check complete.").strip()[:1500]
        slug = str(data.get("slug") or "").strip() or None
        play = bool(data.get("play", True))
        res = voice_studio.speak_with_profile(text, slug=slug, play=play, play_async=True)
        self._send_json(200 if res.get("ok") else 400, res)

    def _handle_voice_studio_stop(self) -> None:
        res = voice_studio.stop_speaking()
        self._send_json(200 if res.get("ok") else 400, res)

    def _handle_voice_transcribe(self) -> None:
        """Transcribe uploaded base64 audio offline via Vosk (loopback + token gated)."""
        import base64
        import binascii
        import tempfile
        from elora import offline_stt

        if self.headers.get_all("Transfer-Encoding"):
            self._send_json(400, {"ok": False, "error_code": "bad_request"})
            return
        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) != 1:
            self._send_json(400, {"ok": False, "error_code": "bad_request"})
            return
        try:
            length = int(lengths[0])
        except ValueError:
            self._send_json(400, {"ok": False, "error_code": "bad_request"})
            return
        max_json = 5_600_000
        if length <= 0:
            self._send_json(400, {"ok": False, "error_code": "empty_body"})
            return
        if length > max_json:
            self._send_json(413, {"ok": False, "error_code": "payload_too_large"})
            return
        try:
            raw = self.rfile.read(length)
        except (TimeoutError, OSError):
            self._send_json(400, {"ok": False, "error_code": "bad_request"})
            return
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"ok": False, "error_code": "invalid_json"})
            return
        if not isinstance(data, dict):
            self._send_json(400, {"ok": False, "error_code": "invalid_payload"})
            return
        b64 = str(data.get("audio_b64") or "").strip()
        if not b64:
            self._send_json(400, {"ok": False, "error_code": "missing_audio"})
            return
        if "," in b64 and b64.startswith("data:"):
            b64 = b64.split(",", 1)[1].strip()
        ext = str(data.get("ext") or "wav").strip().lower().lstrip(".")
        if ext not in ("wav", "webm", "ogg", "mp3", "m4a"):
            ext = "wav"
        try:
            audio_bytes = base64.b64decode(b64, validate=True)
        except (binascii.Error, ValueError):
            self._send_json(400, {"ok": False, "error_code": "invalid_base64"})
            return
        if len(audio_bytes) < 44:
            self._send_json(400, {"ok": False, "error_code": "audio_too_short"})
            return
        if len(audio_bytes) > 4_000_000:
            self._send_json(413, {"ok": False, "error_code": "audio_too_large"})
            return

        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / f"upload.{ext}"
            src.write_bytes(audio_bytes)
            self.server.begin_listening()
            try:
                res = offline_stt.transcribe_wav(src)
            finally:
                self.server.end_listening()
        self._send_json(200 if res.get("ok") else 400, res)

    def _build_pulse_snapshot(self) -> dict[str, Any]:
        """Pure file-read snapshot for /api/pulse (zero subprocesses, 2s TTL/mtime cached)."""
        state_dir = self._state_dir()
        mem_dir = self.server.persona_path.parent
        repo_root = self._repo_root()
        profiles_path = voice_studio._profiles_path()
        watched = (
            state_dir / "status.json",
            state_dir / "wake.json",
            state_dir / "approvals.json",
            state_dir / "training_runs.jsonl",
            state_dir / "goals.json",
            state_dir / "daemon_pause.flag",
            mem_dir / "reflections.md",
            profiles_path,
            state_dir / "actions.jsonl",
            state_dir / "episodes.jsonl",
            state_dir / "defense.jsonl",
            state_dir / "heal.jsonl",
            state_dir / "supervisor.jsonl",
            state_dir / "wake.jsonl",
        )
        sig = tuple(_file_sig(p) for p in watched)
        now_mono = time.monotonic()
        now_wall = time.time()

        with self.server._pulse_lock:
            cached = self.server._pulse_cache
            if cached is not None and cached["sig"] == sig and (now_mono - cached["ts_mono"]) < _PULSE_CACHE_TTL_S:
                snap = dict(cached["data"])
                snap["daemon"] = dict(snap["daemon"])
                snap["wake"] = dict(snap["wake"])
                snap["training"] = dict(snap["training"])
                snap["voice"] = dict(snap["voice"])
                updated_ts = cached["daemon_updated_ts"]
                if updated_ts is not None:
                    age_s = round(max(0.0, now_wall - updated_ts), 1)
                    snap["daemon"]["age_s"] = age_s
                    snap["daemon"]["alive"] = age_s <= 120.0
                wake_updated_ts = cached["wake_updated_ts"]
                if wake_updated_ts is not None:
                    snap["wake"]["alive"] = max(0.0, now_wall - wake_updated_ts) <= 120.0
            else:
                status_raw = _read_json_safe(state_dir / "status.json")
                status_obj = status_raw if isinstance(status_raw, dict) else {}
                raw_upd = status_obj.get("updated_ts")
                daemon_updated_ts: float | None = None
                try:
                    if raw_upd is not None:
                        daemon_updated_ts = float(raw_upd)
                except (TypeError, ValueError):
                    daemon_updated_ts = None
                age_s = round(max(0.0, now_wall - daemon_updated_ts), 1) if daemon_updated_ts is not None else -1.0
                daemon_alive = daemon_updated_ts is not None and age_s <= 120.0

                q_counts = {"queued": 0, "running": 0, "done": 0, "failed": 0}
                q_raw = status_obj.get("queue")
                if isinstance(q_raw, dict):
                    for k in q_counts:
                        q_counts[k] = _int_or_zero(q_raw.get(k))
                else:
                    goals_raw = _read_json_safe(state_dir / "goals.json")
                    g_items = goals_raw if isinstance(goals_raw, list) else (
                        goals_raw.get("goals") if isinstance(goals_raw, dict) and isinstance(goals_raw.get("goals"), list) else (
                            goals_raw.get("items") if isinstance(goals_raw, dict) and isinstance(goals_raw.get("items"), list) else []
                        )
                    )
                    for g in g_items:
                        if isinstance(g, dict):
                            st = str(g.get("status") or "")
                            if st in q_counts:
                                q_counts[st] += 1

                perc = status_obj.get("perception") if isinstance(status_obj.get("perception"), dict) else {}
                env_raw = perc.get("env") if isinstance(perc.get("env"), dict) else {}
                env = {
                    "ram_free_mb": _float_or_zero(env_raw.get("ram_free_mb"), 1),
                    "ram_total_mb": _float_or_zero(env_raw.get("ram_total_mb"), 1),
                    "c_free_gb": _float_or_zero(env_raw.get("c_free_gb"), 1),
                }
                prev_valid_env = cached.get("last_valid_env") if isinstance(cached, dict) else None
                if env["ram_total_mb"] <= 0.0:
                    if isinstance(prev_valid_env, dict) and _float_or_zero(prev_valid_env.get("ram_total_mb"), 1) > 0.0:
                        env = dict(prev_valid_env)
                    else:
                        for row in reversed(_read_jsonl_tail(state_dir / "perception.jsonl", 10, max_bytes=32_768)):
                            row_env = row.get("env")
                            if isinstance(row_env, dict) and _float_or_zero(row_env.get("ram_total_mb"), 1) > 0.0:
                                env = {
                                    "ram_free_mb": _float_or_zero(row_env.get("ram_free_mb"), 1),
                                    "ram_total_mb": _float_or_zero(row_env.get("ram_total_mb"), 1),
                                    "c_free_gb": _float_or_zero(row_env.get("c_free_gb"), 1),
                                }
                                break
                last_valid_env = dict(env) if env["ram_total_mb"] > 0.0 else None
                findings_raw = perc.get("findings") if isinstance(perc.get("findings"), list) else []
                findings = [
                    {
                        "key": str(f.get("key") or "")[:64],
                        "message": redact_secrets(str(f.get("message") or ""))[:240],
                    }
                    for f in findings_raw[:10]
                    if isinstance(f, dict)
                ]
                heal_raw = status_obj.get("heal")
                heal = dict(heal_raw) if isinstance(heal_raw, dict) else {}
                try:
                    paused = bool(is_daemon_paused(state_dir))
                except Exception:
                    paused = False

                wake_raw = _read_json_safe(state_dir / "wake.json")
                wake_obj = wake_raw if isinstance(wake_raw, dict) else {}
                wake_upd_raw = wake_obj.get("updated_ts")
                wake_updated_ts: float | None = None
                try:
                    if wake_upd_raw is not None:
                        wake_updated_ts = float(wake_upd_raw)
                except (TypeError, ValueError):
                    wake_updated_ts = None
                wake_alive = wake_updated_ts is not None and max(0.0, now_wall - wake_updated_ts) <= 120.0

                approvals_raw = _read_json_safe(state_dir / "approvals.json")
                ap_items: list[Any] = []
                if isinstance(approvals_raw, dict) and isinstance(approvals_raw.get("items"), list):
                    ap_items = approvals_raw["items"]
                elif isinstance(approvals_raw, list):
                    ap_items = approvals_raw
                approvals_pending = sum(
                    1 for item in ap_items if isinstance(item, dict) and item.get("status") == "pending"
                )

                runs_tail = _read_jsonl_tail(state_dir / "training_runs.jsonl", _EVOLUTION_MAX_TAIL)
                promoted_runs = sum(1 for r in runs_tail if r.get("promoted"))
                latest_run = _trim_training_run(runs_tail[-1]) if runs_tail else None

                active_slug = ""
                active_name = ""
                engine = ""
                auto_enabled = False
                try:
                    vst = voice_studio.get_studio_state()
                    active_slug = str(vst.get("active") or "")
                    profiles = vst.get("profiles") if isinstance(vst.get("profiles"), list) else []
                    active_prof = next((p for p in profiles if isinstance(p, dict) and p.get("slug") == active_slug), None)
                    if active_prof is None and profiles and isinstance(profiles[0], dict):
                        active_prof = profiles[0]
                    if active_prof is not None:
                        active_name = str(active_prof.get("name") or "")
                        engine = str(active_prof.get("engine") or "")
                    auto_obj = vst.get("autonomy") if isinstance(vst.get("autonomy"), dict) else {}
                    auto_enabled = bool(auto_obj.get("enabled", False))
                except Exception:
                    pass

                last_event: dict[str, Any] | None = None
                try:
                    evs = collect_events(state_dir, root=repo_root, kind="all", limit=1)
                    if evs:
                        ev0 = evs[0]
                        last_event = {
                            "kind": str(ev0.get("kind") or ""),
                            "ts": _int_or_zero(ev0.get("ts")),
                            "title": redact_secrets(str(ev0.get("title") or ""))[:180],
                            "detail": redact_secrets(str(ev0.get("detail") or ""))[:260],
                            "level": str(ev0.get("level") or "info"),
                        }
                except Exception:
                    last_event = None

                last_reflection = _last_reflection_line(mem_dir / "reflections.md")

                snap = {
                    "ok": True,
                    "ts": int(now_wall),
                    "daemon": {
                        "alive": daemon_alive,
                        "pid": _int_or_zero(status_obj.get("pid")),
                        "age_s": age_s,
                        "cycles": _int_or_zero(status_obj.get("cycles")),
                        "paused": paused,
                        "last_outcome": str(status_obj.get("last_outcome") or ""),
                        "queue": q_counts,
                        "env": env,
                        "findings": findings,
                        "heal": heal,
                    },
                    "wake": {
                        "alive": wake_alive,
                        "listening": bool(wake_obj.get("listening", False)),
                        "device": str(wake_obj.get("device") or ""),
                        "last_heard": redact_secrets(str(wake_obj.get("last_heard") or ""))[:200],
                    },
                    "training": {
                        "running": False,
                        "started_at": 0,
                        "runs": len(runs_tail),
                        "promoted_runs": promoted_runs,
                        "latest": latest_run,
                    },
                    "voice": {
                        "active_slug": active_slug,
                        "active_name": active_name,
                        "engine": engine,
                        "auto_enabled": auto_enabled,
                        "speaking": False,
                        "speaking_slug": "",
                    },
                    "approvals_pending": approvals_pending,
                    "cooldowns": 0,
                    "last_event": last_event,
                    "last_reflection": last_reflection,
                }
                self.server._pulse_cache = {
                    "sig": sig,
                    "ts_mono": now_mono,
                    "daemon_updated_ts": daemon_updated_ts,
                    "wake_updated_ts": wake_updated_ts,
                    "last_valid_env": last_valid_env,
                    "data": {
                        **snap,
                        "daemon": dict(snap["daemon"]),
                        "wake": dict(snap["wake"]),
                        "training": dict(snap["training"]),
                        "voice": dict(snap["voice"]),
                    },
                }

        # Always overlay volatile in-memory state so live transitions show immediately.
        speak_st = voice_studio.get_speak_state()
        snap["ts"] = int(now_wall)
        snap["training"]["running"] = bool(_TRAINING_STATE["running"])
        snap["training"]["started_at"] = _int_or_zero(_TRAINING_STATE["started_at"])
        snap["voice"]["speaking"] = bool(speak_st.get("speaking"))
        snap["voice"]["speaking_slug"] = str(speak_st.get("slug") or "")
        snap["cooldowns"] = int(self.server.router.breaker.active_count())
        return snap

    def _handle_pulse(self) -> None:
        self._send_json(200, self._build_pulse_snapshot())

    def _build_v2_snapshot(self) -> dict[str, Any]:
        """Lightweight v2 organism snapshot (zero PowerShell, explicit stale flags, separated authority)."""
        now_wall = time.time()
        pulse = self._build_pulse_snapshot()
        daemon_obj = pulse.get("daemon") if isinstance(pulse.get("daemon"), dict) else {}
        env_obj = daemon_obj.get("env") if isinstance(daemon_obj.get("env"), dict) else {}
        age_s = float(daemon_obj.get("age_s", -1.0))
        daemon_alive = bool(daemon_obj.get("alive", False))

        ram_total = _float_or_zero(env_obj.get("ram_total_mb"), 1)
        ram_free = _float_or_zero(env_obj.get("ram_free_mb"), 1)
        c_free = _float_or_zero(env_obj.get("c_free_gb"), 1)
        host_stale = (not daemon_alive) or ram_total <= 0.0
        host_reading_ts = round(now_wall - age_s, 1) if (age_s >= 0.0 and ram_total > 0.0) else None

        host = {
            "ram_free_mb": ram_free if ram_total > 0.0 else None,
            "ram_total_mb": ram_total if ram_total > 0.0 else None,
            "c_free_gb": c_free if c_free > 0.0 else None,
            "reading_ts": host_reading_ts,
            "age_s": age_s if age_s >= 0.0 else None,
            "stale": host_stale,
            "readings": {
                "ram_free_mb": {"value": ram_free if ram_total > 0.0 else None, "stale": host_stale},
                "ram_total_mb": {"value": ram_total if ram_total > 0.0 else None, "stale": host_stale},
                "c_free_gb": {"value": c_free if c_free > 0.0 else None, "stale": (not daemon_alive) or c_free <= 0.0},
            },
        }

        owner_auth = load_authority(self._state_dir() / "authority.json")
        authority = build_authority_snapshot(owner_auth, self.server.desktop_gate)

        voice_obj = pulse.get("voice") if isinstance(pulse.get("voice"), dict) else {}
        wake_obj = pulse.get("wake") if isinstance(pulse.get("wake"), dict) else {}
        training_obj = pulse.get("training") if isinstance(pulse.get("training"), dict) else {}
        heal_obj = daemon_obj.get("heal") if isinstance(daemon_obj.get("heal"), dict) else {}
        findings = daemon_obj.get("findings") if isinstance(daemon_obj.get("findings"), list) else []

        activity = self.server.activity_snapshot()
        halted, halt_reason, halt_ts = self.server.halt_state()
        signals = {
            "halted": halted,
            "halted_reason": halt_reason,
            "findings": findings if daemon_alive else [],
            "heal_healthy": heal_obj.get("healthy") if daemon_alive else None,
            "healing": False,
            "listening": self.server.is_listening(),
            "speaking": bool(voice_obj.get("speaking", False)),
            "acting_count": activity["acting_count"],
            "acting_tool": activity["acting_tool"],
            "thinking_count": activity["thinking_count"],
            "thinking_stage": activity["thinking_stage"],
            "training": bool(training_obj.get("running", False)),
        }
        presence_snap, transition = self.server.presence.update(signals, now_ts=now_wall)
        if transition is not None:
            self.server.event_bus.publish(
                "presence",
                "presence.changed",
                severity="warn" if transition["to"] in ("alert", "halted") else "info",
                payload=transition,
                ttl_s=60,
            )

        lanes_out: dict[str, list[dict[str, Any]]] = {}
        try:
            breaker = self.server.router.breaker
            ledger_stats = self._ledger_stats()
            for lname, targets in self.server.router.lanes.items():
                items = []
                for t in targets:
                    st = ledger_stats.get(f"{lname}:{t.provider}:{t.model}") or {}
                    samples = _int_or_zero(st.get("total"))
                    ok_rate = st.get("ok_rate") if samples > 0 else None
                    avg_ms = st.get("avg_ms") if samples > 0 else None
                    items.append({
                        "provider": str(t.provider),
                        "model": str(t.model),
                        "enabled": bool(t.enabled),
                        "supports_tools": bool(t.supports_tools),
                        "cooling_down": bool(breaker.is_open(t.target_id)),
                        "ok_rate": ok_rate,
                        "samples": samples,
                        "avg_ms": avg_ms,
                        "stale": samples == 0,
                    })
                lanes_out[str(lname)] = items
        except Exception:
            lanes_out = {}

        interval_s = telemetry_interval_s(presence_snap["state"], desktop_armed=bool(authority["desktop_armed"]))
        return {
            "ok": True,
            "schema_version": "elora.v2.snapshot",
            "ts": round(now_wall, 3),
            "boot_id": self.server.event_bus.boot_id,
            "seq": self.server.event_bus.current_seq,
            "cursor": self.server.event_bus.cursor(),
            "presence": presence_snap,
            "authority": authority,
            "halted": halted,
            "halted_ts": halt_ts,
            "telemetry_interval_s": interval_s,
            "host": host,
            "daemon": {
                "alive": daemon_alive,
                "pid": _int_or_zero(daemon_obj.get("pid")),
                "age_s": age_s if age_s >= 0.0 else None,
                "cycles": _int_or_zero(daemon_obj.get("cycles")),
                "paused": bool(daemon_obj.get("paused", False)),
                "queue": daemon_obj.get("queue") or {},
                "heal": heal_obj,
                "findings": findings,
                "stale": not daemon_alive,
            },
            "wake": {
                "alive": bool(wake_obj.get("alive", False)),
                "listening": bool(wake_obj.get("listening", False)),
                "device": str(wake_obj.get("device") or ""),
                "stale": not bool(wake_obj.get("alive", False)),
            },
            "voice": {
                "speaking": bool(voice_obj.get("speaking", False)),
                "active_name": str(voice_obj.get("active_name") or ""),
                "engine": str(voice_obj.get("engine") or ""),
                "stale": False,
            },
            "training": {
                "running": bool(training_obj.get("running", False)),
                "runs": _int_or_zero(training_obj.get("runs")),
                "promoted_runs": _int_or_zero(training_obj.get("promoted_runs")),
                "latest": training_obj.get("latest"),
                "stale": False,
            },
            "routes": {
                "cooldowns": _int_or_zero(pulse.get("cooldowns")),
                "lanes": lanes_out,
                "stale": not bool(lanes_out),
            },
            "alerts": findings,
            "stale": host_stale,
        }

    def _handle_v2_snapshot(self) -> None:
        self._send_json(200, self._build_v2_snapshot())

    def _handle_v2_windows(self) -> None:
        """Fast Win32 EnumWindows with real rects for the 3D Window Radar (zero PowerShell)."""
        wins = desktop_api.list_windows_fast()
        sl, st, sw, sh = desktop_api.virtual_screen_bounds()
        wl, wt, ww, wh = desktop_api.work_area_bounds()
        self._send_json(
            200,
            {
                "ok": True,
                "windows": wins,
                "screen": {"left": sl, "top": st, "width": sw, "height": sh},
                "work_area": {"left": wl, "top": wt, "width": ww, "height": wh},
                "ts": round(time.time(), 3),
            },
        )

    def _handle_v2_desktop_arm(self) -> None:
        """Toggle server-owned session desktop gate (requires owner authority to arm)."""
        data = self._read_json_body()
        if data is None:
            return
        want = bool(data.get("armed", False))
        if want:
            if self.server.is_halted():
                self._send_json(403, {"ok": False, "error_code": "halted"})
                return
            owner = load_authority(self._state_dir() / "authority.json")
            if not owner.get("granted"):
                self._send_json(403, {"ok": False, "error_code": "authority_required"})
                return
            gate = self.server.desktop_gate.arm(by="owner")
        else:
            gate = self.server.desktop_gate.disarm(by="owner")
        self.server.event_bus.publish(
            "authority",
            "desktop_gate.changed",
            severity="warn" if gate["armed"] else "info",
            payload={"desktop_armed": bool(gate["armed"])},
            ttl_s=60,
        )
        self._send_json(200, {"ok": True, "desktop_armed": bool(gate["armed"]), "desktop_gate": gate})

    def _handle_v2_desktop_action(self) -> None:
        """Execute window choreography requiring NOT halted AND owner_granted AND desktop_armed."""
        data = self._read_json_body()
        if data is None:
            return
        if self.server.is_halted():
            self._send_json(403, {"ok": False, "error_code": "halted"})
            return
        owner = load_authority(self._state_dir() / "authority.json")
        if not owner.get("granted"):
            self._send_json(403, {"ok": False, "error_code": "authority_required"})
            return
        if not self.server.desktop_gate.is_armed():
            self._send_json(403, {"ok": False, "error_code": "hands_disarmed"})
            return

        kind = str(data.get("kind") or "").strip()
        args = data.get("args") if isinstance(data.get("args"), dict) else {}
        policy = self.server.policy
        self.server.begin_acting(kind)
        t0 = time.monotonic()
        try:
            if kind == "desktop.move_window":
                res = desktop_hands.move_window(args, policy)
            elif kind == "desktop.snap_window":
                res = desktop_hands.snap_window(args, policy)
            elif kind == "desktop.close_window":
                res = desktop_hands.close_window(args, policy)
            elif kind == "desktop.focus":
                res = desktop_hands.focus_window(args, policy)
            else:
                self._send_json(400, {"ok": False, "error_code": "unknown_action"})
                return
        finally:
            self.server.end_acting()
        ms = max(0, int((time.monotonic() - t0) * 1000))
        self.server.event_bus.publish(
            "desktop",
            "stage.execute",
            severity="success" if res.get("ok") else "error",
            payload={"tool": kind, "ok": bool(res.get("ok")), "duration_ms": ms, "error": str(res.get("error_code") or "")},
            ttl_s=60,
        )
        self._send_json(200 if res.get("ok") else 400, {"kind": kind, **res})

    def _handle_v2_reflexes(self) -> None:
        """Return rule configs and runtime diagnostics (auth + CSP enforced)."""
        eng = self.server.get_reflex_engine(self._state_dir(), self._repo_root())
        self._send_json(200, eng.status())

    def _handle_v2_reflexes_toggle(self) -> None:
        """Enable/disable/dry_run a reflex rule or trigger a workspace preset."""
        data = self._read_json_body()
        if data is None:
            return
        rule_id = str(data.get("id") or data.get("rule_id") or "").strip()
        if not rule_id:
            self._send_json(400, {"ok": False, "error_code": "missing_rule_id"})
            return
        state_dir = self._state_dir()
        eng = self.server.get_reflex_engine(state_dir, self._repo_root())
        owner = load_authority(state_dir / "authority.json")
        enabled = data["enabled"] if "enabled" in data and isinstance(data["enabled"], bool) else None
        dry_run = data["dry_run"] if "dry_run" in data and isinstance(data["dry_run"], bool) else None
        preset = str(data["trigger_preset"]).strip() if "trigger_preset" in data and data["trigger_preset"] is not None else None
        res = eng.toggle(
            rule_id,
            enabled=enabled,
            dry_run=dry_run,
            trigger_preset=preset,
            halted=self.server.is_halted(),
            owner_granted=bool(owner.get("granted")),
            desktop_armed=self.server.desktop_gate.is_armed(),
        )
        code = int(res.pop("status_code", 200 if res.get("ok") else 400))
        self._send_json(code, res)

    def _handle_v2_stream(self) -> None:
        """Authenticated NDJSON live event stream over fetch (never accepts token in URL)."""
        from urllib.parse import parse_qs

        qs = parse_qs(urlsplit(self.path).query)
        if "token" in qs or "elora_token" in qs:
            self._send_json(403, {"ok": False, "error_code": "token_in_url_forbidden"})
            return

        if not self.server._stream_sem.acquire(blocking=False):
            self._send_json(503, {"ok": False, "error_code": "too_many_streams"})
            return

        try:
            cursor_hdr = self.headers.get("Last-Event-ID") or self.headers.get("X-Elora-Cursor") or ""
            try:
                max_events = int((qs.get("max_events") or ["0"])[0])
            except ValueError:
                max_events = 0
            try:
                max_seconds = float((qs.get("max_seconds") or ["0"])[0])
            except ValueError:
                max_seconds = 0.0

            self.close_connection = True
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", CSP_HEADER)
            self.send_header("Connection", "close")
            self.end_headers()

            sent = 0
            deadline = (time.monotonic() + max_seconds) if max_seconds > 0 else 0.0

            def _write_ev(ev: dict[str, Any]) -> bool:
                nonlocal sent
                try:
                    raw = (json.dumps(ev, ensure_ascii=False) + "\n").encode("utf-8")
                    self.wfile.write(raw)
                    self.wfile.flush()
                    sent += 1
                    return True
                except OSError:
                    return False

            def _make_hb(cur_s: dict[str, Any], seq_val: int) -> dict[str, Any]:
                return {
                    "id": self.server.event_bus.cursor(),
                    "ts": round(time.time(), 3),
                    "organ": "system",
                    "type": "heartbeat",
                    "severity": "info",
                    "correlation_id": "",
                    "payload": {
                        "seq": seq_val,
                        "state": cur_s["presence"]["state"],
                        "stale": cur_s["stale"],
                        "ram_free_mb": cur_s["host"]["ram_free_mb"],
                        "interval_s": cur_s["telemetry_interval_s"],
                    },
                    "ttl_s": 30,
                }

            snap = self._build_v2_snapshot()
            initial_seq = self.server.event_bus.current_seq
            sent_backlog = False
            if cursor_hdr:
                backlog, gap = self.server.event_bus.read_since(cursor_hdr)
                if gap is not None:
                    sent_backlog = True
                    if not _write_ev(gap):
                        return
                for ev in backlog:
                    sent_backlog = True
                    if not _write_ev(ev):
                        return
                    if max_events > 0 and sent >= max_events:
                        return
            if not sent_backlog:
                if not _write_ev(_make_hb(snap, initial_seq)):
                    return
                if max_events > 0 and sent >= max_events:
                    return

            last_seq = self.server.event_bus.current_seq
            while True:
                if deadline > 0 and time.monotonic() >= deadline:
                    return
                if max_events > 0 and sent >= max_events:
                    return
                cur_snap = self._build_v2_snapshot()
                wait_s = min(HEARTBEAT_INTERVAL_S, max(0.5, float(cur_snap["telemetry_interval_s"])))
                if deadline > 0:
                    wait_s = min(wait_s, max(0.05, deadline - time.monotonic()))
                events = self.server.event_bus.wait_for_events(last_seq, timeout_s=wait_s)
                if events:
                    for ev in events:
                        eid = str(ev.get("id") or "")
                        if ":" in eid:
                            _, s_part = eid.rsplit(":", 1)
                            if s_part.isdigit():
                                last_seq = max(last_seq, int(s_part))
                        if not _write_ev(ev):
                            return
                        if max_events > 0 and sent >= max_events:
                            return
                else:
                    if not _write_ev(_make_hb(cur_snap, last_seq)):
                        return
        finally:
            self.server._stream_sem.release()

    def _handle_v2_halt(self) -> None:
        """One-request instant Halt (<500ms, idempotent, distinct from /api/shutdown)."""
        t0 = time.monotonic()
        raw, err_status = self._read_body_bounded(allow_empty=True)
        if err_status is not None or raw is None:
            code = "payload_too_large" if err_status == 413 else "bad_request"
            self._send_json(err_status or 400, {"ok": False, "error_code": code})
            return
        reason = "owner_halt"
        if raw:
            try:
                body = json.loads(raw.decode("utf-8"))
                if isinstance(body, dict) and body.get("reason"):
                    reason = redact_secrets(str(body["reason"]))[:120]
            except (UnicodeDecodeError, json.JSONDecodeError):
                pass

        now_wall = time.time()
        already_halted = self.server.trigger_halt(reason=reason, now_ts=now_wall)
        gate_snap = self.server.desktop_gate.disarm(by="halt")
        voice_stopped = False
        try:
            if voice_studio.get_speak_state().get("speaking"):
                voice_studio.stop_speaking()
                voice_stopped = True
        except Exception:
            voice_stopped = False

        daemon_paused = False
        try:
            daemon_paused = bool(set_daemon_paused(self._state_dir(), True))
        except Exception:
            daemon_paused = False

        self.server.presence.update({"halted": True, "halted_reason": reason}, now_ts=now_wall)
        if not already_halted:
            actions_path = self._state_dir() / "actions.jsonl"
            try:
                actions_path.parent.mkdir(parents=True, exist_ok=True)
                rec = {
                    "ts": round(now_wall, 3),
                    "capability": "system.halt",
                    "ok": True,
                    "status": "halted",
                    "reason": reason,
                    "scope": ["desktop_gate", "in_flight_loop", "voice", "daemon_pause"],
                    "voice_stopped": voice_stopped,
                    "daemon_paused": daemon_paused,
                }
                with actions_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=True) + "\n")
            except OSError:
                pass
            self.server.event_bus.publish(
                "authority",
                "halt.changed",
                severity="critical",
                payload={"halted": True, "reason": reason, "voice_stopped": voice_stopped, "daemon_paused": daemon_paused},
                ttl_s=120,
            )

        elapsed_ms = max(0, int((time.monotonic() - t0) * 1000))
        self._send_json(
            200,
            {
                "ok": True,
                "halted": True,
                "already_halted": already_halted,
                "reason": reason,
                "desktop_armed": bool(gate_snap["armed"]),
                "voice_stopped": voice_stopped,
                "daemon_paused": daemon_paused,
                "scope": ["desktop_gate", "in_flight_loop", "voice", "daemon_pause"],
                "elapsed_ms": elapsed_ms,
                "ts": round(now_wall, 3),
            },
        )

    def _handle_evolution(self) -> None:
        from urllib.parse import parse_qs

        qs = parse_qs(urlsplit(self.path).query)
        try:
            limit = int((qs.get("limit") or [str(_EVOLUTION_MAX_TAIL)])[0])
        except ValueError:
            limit = _EVOLUTION_MAX_TAIL
        limit = max(1, min(_EVOLUTION_MAX_TAIL, limit))

        state_dir = self._state_dir()
        mem_dir = self.server.persona_path.parent

        # 1. Episodes aggregation (real buckets & origins, zero fake points)
        ep_rows = _read_jsonl_tail(state_dir / "episodes.jsonl", limit)
        ep_totals = {"total": 0, "done": 0, "failed": 0, "other": 0}
        ep_buckets: OrderedDict[str, dict[str, Any]] = OrderedDict()
        ep_origins: dict[str, dict[str, Any]] = {}
        for row in ep_rows:
            status = str(row.get("status") or "").lower()
            ep_totals["total"] += 1
            if status == "done":
                ep_totals["done"] += 1
            elif status == "failed":
                ep_totals["failed"] += 1
            else:
                ep_totals["other"] += 1
            ts_val = _int_or_zero(row.get("ts"))
            if ts_val > 0:
                dt = datetime.fromtimestamp(ts_val, tz=timezone.utc)
                bkey = dt.strftime("%m-%d %Hh")
                bucket = ep_buckets.setdefault(
                    bkey, {"label": bkey, "ts": ts_val, "done": 0, "failed": 0, "other": 0, "total": 0}
                )
                bucket["total"] += 1
                if status == "done":
                    bucket["done"] += 1
                elif status == "failed":
                    bucket["failed"] += 1
                else:
                    bucket["other"] += 1
            origin = str(row.get("origin") or "manual")[:60]
            ob = ep_origins.setdefault(origin, {"origin": origin, "done": 0, "failed": 0, "total": 0})
            ob["total"] += 1
            if status == "done":
                ob["done"] += 1
            elif status == "failed":
                ob["failed"] += 1
        recent_origins = sorted(ep_origins.values(), key=lambda r: (-r["total"], r["origin"]))[:10]
        bucket_list = list(ep_buckets.values())[-24:]

        # 2. Ledger aggregation (provider:model ok_rate, avg latency, recent latency points)
        ledger_rows = _read_jsonl_tail(mem_dir / "ledger.jsonl", limit)
        route_stats: dict[str, dict[str, Any]] = {}
        latency_points: list[dict[str, Any]] = []
        led_ok = 0
        led_total = 0
        led_lats: list[int] = []
        for row in ledger_rows:
            prov = str(row.get("provider") or "").strip()
            model = str(row.get("model") or "").strip()
            if not prov and not model:
                continue
            route = f"{prov}:{model}"
            rs = route_stats.setdefault(
                route, {"route": route, "provider": prov, "model": model, "ok": 0, "total": 0, "lats": []}
            )
            outcome = str(row.get("outcome") or "")
            is_ok = outcome == "ok"
            rs["total"] += 1
            led_total += 1
            if is_ok:
                rs["ok"] += 1
                led_ok += 1
            ms = row.get("latency_ms")
            if isinstance(ms, (int, float)) and not isinstance(ms, bool) and ms >= 0:
                ms_i = int(ms)
                if is_ok:
                    rs["lats"].append(ms_i)
                    led_lats.append(ms_i)
                latency_points.append({
                    "ts": str(row.get("ts") or "")[:32],
                    "route": route,
                    "latency_ms": ms_i,
                    "outcome": outcome[:24],
                })
        routes_out = []
        for rs in sorted(route_stats.values(), key=lambda r: (-r["total"], r["route"]))[:12]:
            lats = rs["lats"]
            routes_out.append({
                "route": rs["route"],
                "provider": rs["provider"],
                "model": rs["model"],
                "ok": rs["ok"],
                "total": rs["total"],
                "ok_rate": round(rs["ok"] / rs["total"], 3) if rs["total"] else None,
                "avg_ms": int(sum(lats) / len(lats)) if lats else None,
            })

        # 3. Perception RAM time series
        perc_rows = _read_jsonl_tail(state_dir / "perception.jsonl", limit)
        ram_series: list[dict[str, Any]] = []
        for row in perc_rows:
            env = row.get("env")
            if not isinstance(env, dict):
                continue
            raw_free = env.get("ram_free_mb")
            if isinstance(raw_free, bool) or not isinstance(raw_free, (int, float)):
                continue
            ram_series.append({
                "ts": _int_or_zero(row.get("ts")),
                "ram_free_mb": round(float(raw_free), 1),
                "ram_total_mb": _float_or_zero(env.get("ram_total_mb"), 1),
                "c_free_gb": _float_or_zero(env.get("c_free_gb"), 1),
            })
        ram_vals = [p["ram_free_mb"] for p in ram_series]

        # 4. Training runs (ONLY include series if len >= 3 — zero fake points)
        train_rows = _read_jsonl_tail(state_dir / "training_runs.jsonl", limit)
        promoted_runs = sum(1 for r in train_rows if r.get("promoted"))
        latest_train = _trim_training_run(train_rows[-1]) if train_rows else None
        train_series: list[dict[str, Any]] = []
        if len(train_rows) >= 3:
            for r in train_rows:
                trimmed = _trim_training_run(r)
                if trimmed is not None:
                    train_series.append({
                        "ts": trimmed["ts"],
                        "baseline_rate": trimmed["baseline_rate"],
                        "treatment_rate": trimmed["treatment_rate"],
                        "delta": trimmed["delta"],
                        "promoted": trimmed["promoted"],
                    })

        self._send_json(
            200,
            {
                "ok": True,
                "ts": int(time.time()),
                "limit": limit,
                "episodes": {
                    "totals": ep_totals,
                    "buckets": bucket_list,
                    "recent_origins": recent_origins,
                },
                "ledger": {
                    "totals": {
                        "total": led_total,
                        "ok": led_ok,
                        "ok_rate": round(led_ok / led_total, 3) if led_total else None,
                        "avg_ms": int(sum(led_lats) / len(led_lats)) if led_lats else None,
                    },
                    "routes": routes_out,
                    "latency_points": latency_points[-60:],
                },
                "perception": {
                    "count": len(ram_series),
                    "ram_series": ram_series,
                    "latest": ram_series[-1] if ram_series else None,
                    "min_mb": min(ram_vals) if ram_vals else None,
                    "max_mb": max(ram_vals) if ram_vals else None,
                },
                "training": {
                    "runs": len(train_rows),
                    "promoted_runs": promoted_runs,
                    "latest": latest_train,
                    "series": train_series,
                },
            },
        )

    def _handle_training_get(self) -> None:
        trainer = SelfTrainer(self._repo_root(), state_dir=self._state_dir())
        st = trainer.status()
        st["running"] = bool(_TRAINING_STATE["running"])
        st["started_at"] = int(_TRAINING_STATE["started_at"])
        st["last_error"] = str(_TRAINING_STATE["last_error"])
        self._send_json(200, st)

    def _handle_training_toggle(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        trainer = SelfTrainer(self._repo_root(), state_dir=self._state_dir())
        cfg = trainer.save_config(data)
        self._send_json(200, {"ok": True, "config": cfg})

    def _handle_training_run(self) -> None:
        if not _TRAINING_LOCK.acquire(blocking=False):
            self._send_json(409, {"ok": False, "error_code": "training_in_progress", "running": True})
            return
        repo_root = self._repo_root()
        state_dir = self._state_dir()
        persona_path = self.server.persona_path
        profile_path = self.server.profile_path
        router = self.server.router
        policy = self.server.policy
        req_policy = self.server.request_policy
        _TRAINING_STATE["running"] = True
        _TRAINING_STATE["started_at"] = int(time.time())
        _TRAINING_STATE["last_error"] = ""

        def _worker() -> None:
            try:
                trainer = SelfTrainer(repo_root, state_dir=state_dir)
                reg = build_default_registry()
                reg.load_integrated(repo_root / "tmp" / "candidates")
                base_prompt = build_system_prompt(persona_path, profile_path=profile_path)
                from elora.benchmark import make_run_goal_runner

                _run_probe = make_run_goal_runner(router, reg, policy, req_policy)
                res = trainer.run_cycle(_run_probe, base_prompt=base_prompt)
                try:
                    if res.get("promoted"):
                        voice_studio.announce_autonomous(
                            "training_win",
                            f"Self-training complete. Promoted improved lessons with delta {res.get('delta', 0)}.",
                        )
                except Exception:
                    pass
            except Exception as exc:
                _TRAINING_STATE["last_error"] = redact_secrets(f"{type(exc).__name__}: {exc}")[:200]
            finally:
                _TRAINING_STATE["running"] = False
                _TRAINING_LOCK.release()

        threading.Thread(target=_worker, name="elora-self-trainer", daemon=True).start()
        self._send_json(202, {"ok": True, "started": True, "running": True, "started_at": _TRAINING_STATE["started_at"]})

    def _handle_chat_stream(self) -> None:
        """NDJSON live progress stream for Deck chat (supports AbortController cancel)."""
        data = self._read_json_body()
        if data is None:
            return
        message = str(data.get("message") or "").strip()
        if not message:
            self._send_json(400, {"ok": False, "error_code": "invalid_message"})
            return
        attachment_text = str(data.get("attachment_text") or "").strip()[:16000]
        if attachment_text:
            message = f"{message}\n\n[Attached file content]\n{attachment_text}"
        default_lane = "fast" if "fast" in self.server.router.lanes else next(iter(self.server.router.lanes), "fast")
        lane = str(data.get("lane") or default_lane)
        if lane not in self.server.router.lanes:
            lane = default_lane
        no_memory = bool(data.get("no_memory", False))
        agent_mode = bool(data.get("agent_mode", False))
        sid_raw = str(data.get("session_id") or "")
        session_id = sid_raw if _SESSION_ID_RE.match(sid_raw) else secrets.token_urlsafe(16)
        preferred_target = str(data.get("target") or "").strip() or None
        pin_target = bool(data.get("pin_target", False))

        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", CSP_HEADER)
        self.send_header("Connection", "close")
        self.end_headers()

        def _emit(obj: dict) -> bool:
            try:
                line = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
                self.wfile.write(line)
                self.wfile.flush()
                return True
            except OSError:
                return False

        try:
            plan = decompose_goal(message) if agent_mode else []
            corr_id = f"turn-{session_id[:12]}"
            _emit({"event": "status", "stage": "planning", "lane": lane, "agent_mode": agent_mode, "plan": plan})
            self.server.event_bus.publish(
                "loop", "stage.intent", correlation_id=corr_id, payload={"lane": lane, "agent_mode": agent_mode}, ttl_s=60
            )

            system_prompt = build_system_prompt(
                self.server.persona_path,
                profile_path=self.server.profile_path,
                skill_text=skills_prompt(self.server.persona_path.parent / "skills"),
                include_memory=not no_memory,
            )
            base_rp = self.server.request_policy
            cats = set(base_rp.allowed_data_categories)
            for c in ("code", "reasoning", "vision"):
                cats.discard(c)
            if lane in ("coding", "reasoning", "vision"):
                cats.add("code" if lane == "coding" else lane)
            if no_memory:
                cats.discard("memory")
            elif "memory" in base_rp.allowed_data_categories:
                cats.add("memory")
            req_policy = RequestPolicy(base_rp.approved_providers, frozenset(cats or {"chat"}))

            if agent_mode:
                state_dir = self._state_dir()
                lessons_text = LearningStore(state_dir).system_prompt_addition()
                runtime_ctx = (
                    f"Runtime context: ELORA runs at {self.server.expected_origin} from repo {self._repo_root()}. "
                    "You have real tools bound in this session (files.read/list/search/write, shell.run, python.exec, "
                    "system.observe, desktop.capture/windows/ui_tree/click/click_element/type/key/open_app/open_url, web.fetch/request, tests.run, voice.speak). "
                    "When asked about your own UI or frontend, inspect ui/index.html, ui/style.css, ui/app.js or call desktop.capture instead of claiming you are text-only."
                )
                agent_sys = "\n\n".join(p for p in (system_prompt, runtime_ctx, lessons_text) if p).strip()
                reg = build_default_registry()
                reg.load_integrated(self._repo_root() / "tmp" / "candidates")
                auth = load_authority(state_dir / "authority.json")
                enabled = reg.all_groups() if auth.get("granted") else ["files", "system"]
                agent_lane = lane
                if not any(t.enabled and t.supports_tools for t in self.server.router.lanes.get(agent_lane, [])):
                    for cand in ("coding", "reasoning", "fast"):
                        if any(t.enabled and t.supports_tools for t in self.server.router.lanes.get(cand, [])):
                            agent_lane = cand
                            break
                goal_text = message
                if not no_memory:
                    hist = self.server.sessions.get_history(session_id)
                    if not hist:
                        saved = self.server.chat_history.load_session(session_id)
                        if saved and isinstance(saved.get("messages"), list):
                            hist = [
                                {"role": m.get("role"), "content": m.get("content", "")}
                                for m in saved["messages"]
                                if isinstance(m, dict) and m.get("role") in ("user", "assistant")
                            ][-self.server.limits.max_history_turns * 2 :]
                    if hist:
                        recent = hist[-8:]
                        hist_lines = [
                            f"{m['role']}: {str(m.get('content', ''))[:500]}"
                            for m in recent
                            if m.get("role") in ("user", "assistant")
                        ]
                        if hist_lines:
                            goal_text = "Recent conversation in this thread:\n" + "\n".join(hist_lines) + "\n\nCurrent request:\n" + message
                _emit({"event": "status", "stage": "executing", "lane": agent_lane, "tools_count": len(reg.schemas_for(enabled))})
                t0 = time.monotonic()

                def _loop_hook(ev: dict[str, Any]) -> None:
                    stage = str(ev.get("stage") or "")
                    tool_name = str(ev.get("tool") or "")
                    if stage == "execute":
                        rec = ev.get("record")
                        if isinstance(rec, dict):
                            if isinstance(rec.get("error"), str):
                                rec["error"] = redact_secrets(rec["error"])
                            _emit({"event": "tool", "tool": rec})
                        self.server.end_acting()
                    elif stage == "validate" and ev.get("ok"):
                        self.server.begin_acting(tool_name)
                    self.server.event_bus.publish(
                        "loop" if stage != "execute" else "desktop",
                        f"stage.{stage}",
                        severity="error" if ev.get("ok") is False else ("success" if stage == "execute" else "info"),
                        correlation_id=corr_id,
                        payload={k: v for k, v in ev.items() if k != "record"},
                        ttl_s=60,
                    )

                self.server.begin_thinking("agent_loop")
                try:
                    out = run_goal(
                        goal_text,
                        self.server.router,
                        reg,
                        self.server.policy,
                        req_policy,
                        enabled,
                        agent_sys,
                        lane=agent_lane,
                        event_hook=_loop_hook,
                        halt_check=self.server.is_halted,
                    )
                finally:
                    self.server.end_thinking()
                elapsed_ms = int(out.get("latency_ms") or (time.monotonic() - t0) * 1000)
                trace = out.get("trace") or []
                for tc in trace:
                    if isinstance(tc, dict) and isinstance(tc.get("error"), str):
                        tc["error"] = redact_secrets(tc["error"])
                ok = out.get("status") == "done"
                safe_text = redact_secrets(str(out.get("text") or ""))
                verdict = judge_result(message, out, trace=trace)
                self.server.event_bus.publish(
                    "loop",
                    "stage.judge",
                    severity="success" if (ok and verdict["passed"]) else "warn",
                    correlation_id=corr_id,
                    payload={"ok": ok, "passed": verdict["passed"], "score": verdict["score"], "steps": int(out.get("steps") or 0)},
                    ttl_s=60,
                )
                if not no_memory:
                    try:
                        ls = LearningStore(state_dir)
                        ls.record({
                            "id": session_id[:12],
                            "origin": f"chat:{agent_lane}",
                            "title": message[:200],
                            "status": "done" if (ok and verdict["passed"]) else "failed",
                            "error": "" if (ok and verdict["passed"]) else ("; ".join(verdict["reasons"]) or str(out.get("blocked") or "")),
                            "summary": safe_text[:200] if ok else "",
                            "attempts": int(out.get("steps") or 1),
                        })
                        ls.consolidate()
                    except Exception:
                        pass
                if ok and not no_memory:
                    self.server.sessions.record_turn(session_id, message, safe_text)
                    self.server.chat_history.record_turn(
                        session_id, message, safe_text, lane=agent_lane,
                        provider=str(out.get("provider") or "agent"),
                        model=str(out.get("model") or agent_lane),
                        latency_ms=elapsed_ms,
                    )
                _emit({
                    "event": "done",
                    "ok": ok,
                    "text": safe_text or f"Agent stopped ({out.get('status')}): {redact_secrets(str(out.get('blocked') or 'unknown'))}",
                    "provider": str(out.get("provider") or "agent"),
                    "model": str(out.get("model") or agent_lane),
                    "outcome": str(out.get("status") or ""),
                    "latency_ms": elapsed_ms,
                    "fallback_from": [redact_secrets(str(x)) for x in (out.get("fallback_from") or [])],
                    "error_code": "" if ok else redact_secrets(str(out.get("blocked") or out.get("status") or "agent_error")),
                    "session_id": session_id,
                    "agent_mode": True,
                    "steps": int(out.get("steps") or 0),
                    "tool_calls": trace,
                    "score": verdict["score"],
                    "judge": verdict,
                    "plan": plan,
                })
                return

            messages: list[dict] = []
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            if not no_memory:
                messages.extend(self.server.sessions.get_history(session_id))
            messages.append({"role": "user", "content": message})
            _emit({"event": "status", "stage": "routing", "lane": lane})
            result = self.server.router.ask(messages, lane, req_policy, preferred_target=preferred_target, pin_target=pin_target)
            safe_text = redact_secrets(result.text)
            if result.ok and not no_memory:
                self.server.sessions.record_turn(session_id, message, safe_text)
                self.server.chat_history.record_turn(
                    session_id, message, safe_text, lane=lane,
                    provider=str(result.provider), model=str(result.model), latency_ms=int(result.latency_ms),
                )
            _emit({
                "event": "done",
                "ok": bool(result.ok),
                "text": safe_text,
                "provider": str(result.provider),
                "model": str(result.model),
                "outcome": redact_secrets(result.outcome),
                "latency_ms": int(result.latency_ms),
                "fallback_from": [redact_secrets(item) for item in result.fallback_from],
                "error_code": redact_secrets(result.error_code),
                "session_id": session_id,
                "agent_mode": False,
                "tool_calls": [],
            })
        except Exception:
            _emit({"event": "error", "ok": False, "error_code": "internal_error"})

    def _handle_chat(self) -> None:
        raw, err_status = self._read_body_bounded(allow_empty=False)
        if err_status is not None or raw is None:
            code = "payload_too_large" if err_status == 413 else "bad_request"
            self._send_json(err_status or 400, {"ok": False, "error_code": code})
            return

        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"ok": False, "error_code": "invalid_json"})
            return

        if not isinstance(data, dict):
            self._send_json(400, {"ok": False, "error_code": "invalid_payload"})
            return

        message = data.get("message")
        if not isinstance(message, str) or not message.strip():
            self._send_json(400, {"ok": False, "error_code": "invalid_message"})
            return

        default_lane = "fast" if "fast" in self.server.router.lanes else next(iter(self.server.router.lanes), "fast")
        lane_raw = data.get("lane")
        if lane_raw is None or lane_raw == "":
            lane = default_lane
        elif isinstance(lane_raw, str) and lane_raw in self.server.router.lanes:
            lane = lane_raw
        else:
            self._send_json(400, {"ok": False, "error_code": "invalid_lane"})
            return

        no_memory_raw = data.get("no_memory", False)
        if not isinstance(no_memory_raw, bool):
            self._send_json(400, {"ok": False, "error_code": "invalid_no_memory"})
            return
        no_memory = no_memory_raw
        agent_mode = bool(data.get("agent_mode", False))

        sid_raw = data.get("session_id")
        if sid_raw is None or sid_raw == "":
            session_id = secrets.token_urlsafe(16)
        elif isinstance(sid_raw, str) and _SESSION_ID_RE.match(sid_raw):
            session_id = sid_raw
        else:
            self._send_json(400, {"ok": False, "error_code": "invalid_session_id"})
            return

        target_raw = data.get("target")
        preferred_target: str | None = None
        pin_target = bool(data.get("pin_target", False))
        if target_raw is not None and target_raw != "":
            if not isinstance(target_raw, str):
                self._send_json(400, {"ok": False, "error_code": "invalid_target"})
                return
            valid_ids = {t.target_id for t in self.server.router.lanes.get(lane, [])}
            if target_raw not in valid_ids:
                self._send_json(400, {"ok": False, "error_code": "unknown_target"})
                return
            preferred_target = target_raw

        try:
            system_prompt = build_system_prompt(
                self.server.persona_path,
                profile_path=self.server.profile_path,
                skill_text=skills_prompt(self.server.persona_path.parent / "skills"),
                include_memory=not no_memory,
            )
            messages: list[dict] = []
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            if not no_memory:
                hist = self.server.sessions.get_history(session_id)
                if not hist:
                    saved = self.server.chat_history.load_session(session_id)
                    if saved and isinstance(saved.get("messages"), list):
                        hist = [
                            {"role": m.get("role"), "content": m.get("content", "")}
                            for m in saved["messages"]
                            if isinstance(m, dict) and m.get("role") in ("user", "assistant")
                        ][-self.server.limits.max_history_turns * 2 :]
                messages.extend(hist)
            messages.append({"role": "user", "content": message})

            base_rp = self.server.request_policy
            # Compute per-request data categories for the selected lane so switching lanes in UI works.
            cats = set(base_rp.allowed_data_categories)
            cats.discard("code")
            cats.discard("reasoning")
            cats.discard("vision")
            if lane == "coding":
                cats.add("code")
            elif lane == "reasoning":
                cats.add("reasoning")
            elif lane == "vision":
                cats.add("vision")
            if no_memory:
                cats.discard("memory")
            elif "memory" in base_rp.allowed_data_categories:
                cats.add("memory")
            req_policy = RequestPolicy(
                approved_providers=base_rp.approved_providers,
                allowed_data_categories=frozenset(cats or {"chat"}),
            )

            if agent_mode:
                state_dir = self.server.persona_path.parent.parent / "state"
                lessons_text = LearningStore(state_dir).system_prompt_addition()
                agent_sys = system_prompt or ""
                if lessons_text:
                    agent_sys = f"{agent_sys}\n\n{lessons_text}".strip()
                reg = build_default_registry()
                reg.load_integrated(self.server.persona_path.parent.parent / "tmp" / "candidates")
                auth = load_authority(state_dir / "authority.json")
                enabled = reg.all_groups() if auth.get("granted") else ["files", "system"]
                # Use a tool-capable lane if the user picked one with no tool targets
                agent_lane = lane
                if not any(t.enabled and t.supports_tools for t in self.server.router.lanes.get(agent_lane, [])):
                    for cand in ("coding", "reasoning", "fast"):
                        if any(t.enabled and t.supports_tools for t in self.server.router.lanes.get(cand, [])):
                            agent_lane = cand
                            break
                goal_text = message
                if not no_memory and len(messages) > 2:
                    recent = messages[-6:-1]
                    hist_lines = [f"{m['role']}: {str(m.get('content', ''))[:400]}" for m in recent if m.get("role") in ("user", "assistant")]
                    if hist_lines:
                        goal_text = "Recent conversation:\n" + "\n".join(hist_lines) + "\n\nCurrent request:\n" + message
                t_start = time.monotonic()
                out = run_goal(
                    goal_text,
                    self.server.router,
                    reg,
                    self.server.policy,
                    req_policy,
                    enabled,
                    agent_sys,
                    lane=agent_lane,
                )
                elapsed_ms = int(out.get("latency_ms") or (time.monotonic() - t_start) * 1000)
                ok = out.get("status") == "done"
                safe_text = redact_secrets(str(out.get("text") or ""))
                trace = out.get("trace") or []
                for item in trace:
                    if isinstance(item.get("error"), str):
                        item["error"] = redact_secrets(item["error"])
                verdict = judge_result(message, out, trace=trace)
                plan = decompose_goal(message)
                # Record real agent chat runs into LearningStore so lessons evolve from real usage.
                if not no_memory:
                    try:
                        ls = LearningStore(state_dir)
                        ls.record({
                            "id": session_id[:12],
                            "origin": f"chat:{agent_lane}",
                            "title": message[:200],
                            "status": "done" if (ok and verdict["passed"]) else "failed",
                            "error": "" if (ok and verdict["passed"]) else ("; ".join(verdict["reasons"]) or str(out.get("blocked") or "")),
                            "summary": safe_text[:200] if ok else "",
                            "attempts": int(out.get("steps") or 1),
                        })
                        ls.consolidate()
                    except Exception:
                        pass
                if not ok and not safe_text:
                    safe_text = f"Agent stopped ({out.get('status')}): {redact_secrets(str(out.get('blocked') or 'unknown'))}"
                if ok and not no_memory:
                    self.server.sessions.record_turn(session_id, message, safe_text)
                    self.server.chat_history.record_turn(
                        session_id,
                        message,
                        safe_text,
                        lane=agent_lane,
                        provider=str(out.get("provider") or "agent"),
                        model=str(out.get("model") or agent_lane),
                        latency_ms=elapsed_ms,
                    )
                self._send_json(
                    200,
                    {
                        "ok": ok,
                        "text": safe_text,
                        "provider": str(out.get("provider") or "agent"),
                        "model": str(out.get("model") or agent_lane),
                        "outcome": str(out.get("status") or ""),
                        "latency_ms": elapsed_ms,
                        "fallback_from": [redact_secrets(str(x)) for x in (out.get("fallback_from") or [])],
                        "error_code": "" if ok else redact_secrets(str(out.get("blocked") or out.get("status") or "agent_error")),
                        "session_id": session_id,
                        "agent_mode": True,
                        "steps": int(out.get("steps") or 0),
                        "tool_calls": trace,
                        "score": verdict["score"],
                        "judge": verdict,
                        "plan": plan,
                    },
                )
                return

            result = self.server.router.ask(
                messages,
                lane,
                req_policy,
                preferred_target=preferred_target,
                pin_target=pin_target,
            )
            safe_text = redact_secrets(result.text)
            if result.ok and not no_memory:
                self.server.sessions.record_turn(session_id, message, safe_text)
                self.server.chat_history.record_turn(
                    session_id,
                    message,
                    safe_text,
                    lane=lane,
                    provider=str(result.provider),
                    model=str(result.model),
                    latency_ms=int(result.latency_ms),
                )

            self._send_json(
                200,
                {
                    "ok": bool(result.ok),
                    "text": safe_text,
                    "provider": str(result.provider),
                    "model": str(result.model),
                    "outcome": redact_secrets(result.outcome),
                    "latency_ms": int(result.latency_ms),
                    "fallback_from": [redact_secrets(item) for item in result.fallback_from],
                    "error_code": redact_secrets(result.error_code),
                    "session_id": session_id,
                },
            )
        except Exception:
            self._send_json(500, {"ok": False, "error_code": "internal_error"})

    def _handle_observatory(self) -> None:
        try:
            snap = collect_observatory(self.server.policy, self.server.persona_path.parent)
            self._send_json(200, snap)
        except Exception:
            self._send_json(500, {"ok": False, "error_code": "observatory_error"})

    def _handle_windows(self) -> None:
        try:
            self._send_json(200, {"ok": True, "windows": desktop_api.list_windows()})
        except Exception:
            self._send_json(500, {"ok": False, "error_code": "windows_error"})

    def _handle_screen_capture(self) -> None:
        _, err_status = self._read_body_bounded(allow_empty=True)
        if err_status is not None:
            self._send_json(err_status, {"ok": False, "error_code": "bad_request"})
            return
        capture_path = self.server.persona_path.parent.parent / "tmp" / "capture.png"
        res = desktop_api.capture_screen(capture_path)
        self._send_json(200 if res.get("ok") else 500, res)

    def _handle_screen_latest(self) -> None:
        capture_path = self.server.persona_path.parent.parent / "tmp" / "capture.png"
        if not capture_path.is_file():
            self._send_json(404, {"ok": False, "error_code": "no_capture"})
            return
        try:
            data = capture_path.read_bytes()
        except OSError:
            self._send_json(500, {"ok": False, "error_code": "read_error"})
            return
        self._send_bytes(200, data, "image/png")

    def _handle_action(self) -> None:
        raw, err_status = self._read_body_bounded(allow_empty=False)
        if err_status is not None or raw is None:
            code = "payload_too_large" if err_status == 413 else "bad_request"
            self._send_json(err_status or 400, {"ok": False, "error_code": code})
            return
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"ok": False, "error_code": "invalid_json"})
            return
        if not isinstance(data, dict):
            self._send_json(400, {"ok": False, "error_code": "invalid_payload"})
            return
        kind = str(data.get("kind") or "").strip()
        args = data.get("args") if isinstance(data.get("args"), dict) else {}
        policy = self.server.policy

        # Passive read-only UI tree inspection does not actuate the desktop.
        if kind == "desktop.ui_tree":
            res = desktop_hands.ui_tree(args, policy)
            self._send_json(200 if res.get("ok") else 400, {"kind": kind, **res})
            return

        if self.server.is_halted():
            self._send_json(403, {"ok": False, "error_code": "halted"})
            return

        if data.get("armed") is not True:
            self._send_json(403, {"ok": False, "error_code": "hands_disarmed"})
            return

        if kind == "apps.open":
            res = desktop_hands.open_app(args, policy)
        elif kind == "apps.focus":
            res = desktop_hands.focus_window(args, policy)
        elif kind == "desktop.click":
            res = desktop_hands.click(args, policy)
        elif kind == "desktop.type":
            res = desktop_hands.type_text(args, policy, ui_initiated=True)
        elif kind == "desktop.key":
            res = desktop_hands.press_key(args, policy, ui_initiated=True)
        elif kind == "desktop.click_element":
            res = desktop_hands.click_element(args, policy)
        elif kind == "desktop.move_window":
            res = desktop_hands.move_window(args, policy)
        elif kind == "desktop.snap_window":
            res = desktop_hands.snap_window(args, policy)
        elif kind == "desktop.close_window":
            res = desktop_hands.close_window(args, policy)
        else:
            self._send_json(400, {"ok": False, "error_code": "unknown_action"})
            return

        self._send_json(200 if res.get("ok") else 400, {"kind": kind, **res})

    def _handle_defense(self) -> None:
        try:
            root = self.server.persona_path.parent.parent
            memory_dir = self.server.persona_path.parent
            policy = self.server.policy
            audit = DefenseAudit(
                root,
                root / "state",
                policy,
                memory_dir=memory_dir,
                observatory_fn=lambda: collect_observatory(policy, memory_dir),
            )
            report = audit.audit()
            self._send_json(200, {"ok": True, **report})
        except Exception:
            self._send_json(500, {"ok": False, "error_code": "defense_error"})

    def _handle_voice_status(self) -> None:
        try:
            st = voice_mod.status()
            self._send_json(200, {"ok": True, **st})
        except Exception:
            self._send_json(500, {"ok": False, "error_code": "voice_error"})

    def _handle_voice_speak(self) -> None:
        raw, err_status = self._read_body_bounded(allow_empty=False)
        if err_status is not None or raw is None:
            code = "payload_too_large" if err_status == 413 else "bad_request"
            self._send_json(err_status or 400, {"ok": False, "error_code": code})
            return
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"ok": False, "error_code": "invalid_json"})
            return
        if not isinstance(data, dict):
            self._send_json(400, {"ok": False, "error_code": "invalid_payload"})
            return
        text = data.get("text")
        if not isinstance(text, str) or not text.strip():
            self._send_json(400, {"ok": False, "error_code": "invalid_text"})
            return
        text = text.strip()
        if len(text) > 2000:
            self._send_json(400, {"ok": False, "error_code": "text_too_long"})
            return
        voice_name = data.get("voice")
        if voice_name is not None and not isinstance(voice_name, str):
            self._send_json(400, {"ok": False, "error_code": "invalid_voice"})
            return
        rate_raw = data.get("rate", 0)
        if isinstance(rate_raw, bool) or not isinstance(rate_raw, int):
            self._send_json(400, {"ok": False, "error_code": "invalid_rate"})
            return
        try:
            if data.get("use_profile") is True:
                res = voice_studio.speak_with_profile(text, slug=voice_name or None, play=True)
            else:
                res = voice_mod.speak(
                    text,
                    voice_name=(voice_name or None),
                    rate=max(-10, min(10, rate_raw)),
                    wait=True,
                )
        except Exception:
            self._send_json(500, {"ok": False, "error_code": "voice_error"})
            return
        ok = bool(res.get("ok"))
        payload: dict = {
            "ok": ok,
            "spoken": redact_secrets(str(res.get("spoken") or "")),
            "voice": str(res.get("voice") or ""),
            "error_code": "" if ok else "tts_unavailable",
        }
        if not ok:
            payload["error"] = redact_secrets(str(res.get("error") or "tts failed"))
        self._send_json(200 if ok else 400, payload)

    def _handle_voice_listen(self) -> None:
        raw, err_status = self._read_body_bounded(allow_empty=True)
        if err_status is not None or raw is None:
            code = "payload_too_large" if err_status == 413 else "bad_request"
            self._send_json(err_status or 400, {"ok": False, "error_code": code})
            return
        data: dict = {}
        if raw:
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error_code": "invalid_json"})
                return
            if not isinstance(data, dict):
                self._send_json(400, {"ok": False, "error_code": "invalid_payload"})
                return
        timeout_raw = data.get("timeout", 6.0)
        if isinstance(timeout_raw, bool) or not isinstance(timeout_raw, (int, float)):
            self._send_json(400, {"ok": False, "error_code": "invalid_timeout"})
            return
        timeout_s = max(0.5, min(voice_mod.MAX_LISTEN_TIMEOUT_S, float(timeout_raw)))
        device = data.get("device")
        if device is not None and not isinstance(device, str):
            self._send_json(400, {"ok": False, "error_code": "invalid_device"})
            return
        try:
            self.server.begin_listening()
            try:
                res = voice_mod.listen(timeout_s=timeout_s, device=(device or None))
            finally:
                self.server.end_listening()
        except Exception:
            self._send_json(500, {"ok": False, "error_code": "voice_error"})
            return
        ok = bool(res.get("ok"))
        payload = {
            "ok": ok,
            "heard": redact_secrets(str(res.get("heard") or "")),
            "device": str(res.get("device") or ""),
            "error_code": "" if ok else str(res.get("error_code") or "stt_error"),
        }
        if not ok:
            payload["error"] = redact_secrets(str(res.get("error") or "listen failed"))
        # Silent room (no_speech) is a normal outcome, not an HTTP 400 error.
        http_status = 200 if (ok or payload["error_code"] == "no_speech") else 400
        self._send_json(http_status, payload)

    def _handle_voice_device(self) -> None:
        raw, err_status = self._read_body_bounded(allow_empty=False)
        if err_status is not None or raw is None:
            code = "payload_too_large" if err_status == 413 else "bad_request"
            self._send_json(err_status or 400, {"ok": False, "error_code": code})
            return
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"ok": False, "error_code": "invalid_json"})
            return
        if not isinstance(data, dict):
            self._send_json(400, {"ok": False, "error_code": "invalid_payload"})
            return
        device = data.get("device")
        if not isinstance(device, str) or len(device) > 200:
            self._send_json(400, {"ok": False, "error_code": "invalid_device"})
            return
        try:
            res = voice_mod.set_preferred_input_device(device)
        except Exception:
            self._send_json(500, {"ok": False, "error_code": "voice_error"})
            return
        if not res.get("ok"):
            self._send_json(
                400,
                {
                    "ok": False,
                    "error_code": "invalid_device",
                    "error": redact_secrets(str(res.get("error") or "invalid device")),
                    "input_devices": res.get("available") or [],
                },
            )
            return
        self._send_json(
            200,
            {
                "ok": True,
                "preferred_input_device": str(res.get("input_device") or ""),
                "input_devices": res.get("available") or [],
            },
        )

    def _handle_sessions_list(self) -> None:
        self._send_json(200, {"ok": True, "sessions": self.server.chat_history.list_sessions()})

    def _handle_session_get(self, session_id: str) -> None:
        if not _SESSION_ID_RE.match(session_id):
            self._send_json(400, {"ok": False, "error_code": "invalid_session_id"})
            return
        data = self.server.chat_history.load_session(session_id)
        if data is None:
            self._send_json(404, {"ok": False, "error_code": "not_found"})
            return
        self._send_json(200, {"ok": True, "session": data})

    def _handle_session_archive(self) -> None:
        raw, err_status = self._read_body_bounded(allow_empty=False)
        if err_status is not None or raw is None:
            self._send_json(err_status or 400, {"ok": False, "error_code": "bad_request"})
            return
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"ok": False, "error_code": "invalid_json"})
            return
        sid = data.get("session_id") if isinstance(data, dict) else None
        if not isinstance(sid, str) or not _SESSION_ID_RE.match(sid):
            self._send_json(400, {"ok": False, "error_code": "invalid_session_id"})
            return
        archived = self.server.chat_history.archive_session(sid)
        self._send_json(200 if archived else 404, {"ok": archived, "session_id": sid})

    def _handle_shutdown(self) -> None:
        _, err_status = self._read_body_bounded(allow_empty=True)
        if err_status is not None:
            code = "payload_too_large" if err_status == 413 else "bad_request"
            self._send_json(err_status, {"ok": False, "error_code": code})
            return
        self._send_json(200, {"ok": True, "outcome": "shutting_down"})
        threading.Thread(target=self.server.shutdown, daemon=True).start()


class EloraHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        router: Router,
        policy: Policy,
        request_policy: RequestPolicy,
        persona_path: Path,
        profile_path: Path | None,
        static_assets: dict[str, bytes],
        token: str,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.router = router
        self.policy = policy
        self.limits: ServerLimits = policy.server_limits
        self.request_policy = request_policy
        self.persona_path = Path(persona_path)
        self.profile_path = Path(profile_path) if profile_path is not None else None
        self.static_assets = static_assets
        self.token = token
        self.presence = PresenceMachine()
        self.desktop_gate = DesktopGate()
        self.event_bus = EventBus(max_events=256)
        self._reflex_engines: dict[str, ReflexEngine] = {}
        self._state_lock = threading.Lock()
        self._halted = False
        self._halted_ts = 0.0
        self._halted_reason = ""
        self._thinking_count = 0
        self._thinking_stage = ""
        self._acting_count = 0
        self._acting_tool = ""
        self._listening_count = 0
        self._stream_sem = threading.BoundedSemaphore(12)
        self._pulse_lock = threading.Lock()
        self._pulse_cache: dict[str, Any] | None = None
        self._thread_sem = threading.BoundedSemaphore(max(1, int(self.limits.max_threads)))
        self.sessions = SessionStore(
            max_sessions=self.limits.max_sessions,
            idle_ttl_s=self.limits.session_idle_ttl_s,
            max_history_turns=self.limits.max_history_turns,
            max_history_bytes=self.limits.max_history_bytes,
            clock=clock,
        )
        self.chat_history = ChatHistoryStore(
            self.persona_path.parent / "chats",
            archive_dir=self.policy.archive_root / "chats",
        )
        super().__init__(server_address, _EloraRequestHandler)

    @property
    def active_port(self) -> int:
        return int(self.server_address[1])

    @property
    def expected_host(self) -> str:
        return f"127.0.0.1:{self.active_port}"

    @property
    def expected_origin(self) -> str:
        return f"http://127.0.0.1:{self.active_port}"

    def is_halted(self) -> bool:
        with self._state_lock:
            return self._halted

    def get_reflex_engine(self, state_dir: Path, repo_root: Path) -> ReflexEngine:
        key = str(Path(state_dir).resolve())
        with self._state_lock:
            eng = self._reflex_engines.get(key)
            if eng is None:
                root = Path(state_dir).parent if str(state_dir) != str(Path(repo_root) / "state") else Path(repo_root)
                eng = ReflexEngine(
                    root,
                    state_dir=Path(state_dir),
                    event_emit=lambda organ, etype, severity="info", payload=None, ttl_s=60: self.event_bus.publish(
                        organ, etype, severity=severity, payload=payload or {}, ttl_s=ttl_s
                    ),
                )
                self._reflex_engines[key] = eng
            return eng

    def halt_state(self) -> tuple[bool, str, float | None]:
        with self._state_lock:
            return self._halted, self._halted_reason, (round(self._halted_ts, 3) if self._halted else None)

    def trigger_halt(self, *, reason: str = "owner_halt", now_ts: float | None = None) -> bool:
        """Mark server halted. Returns True if it was already halted (idempotent)."""
        now = time.time() if now_ts is None else float(now_ts)
        with self._state_lock:
            already = self._halted
            self._halted = True
            if not already:
                self._halted_ts = now
                self._halted_reason = str(reason or "owner_halt")[:120]
            return already

    def begin_thinking(self, stage: str = "routing") -> None:
        with self._state_lock:
            self._thinking_count += 1
            self._thinking_stage = str(stage or "routing")[:64]

    def end_thinking(self) -> None:
        with self._state_lock:
            self._thinking_count = max(0, self._thinking_count - 1)
            if self._thinking_count == 0:
                self._thinking_stage = ""

    def begin_acting(self, tool: str = "") -> None:
        with self._state_lock:
            self._acting_count += 1
            self._acting_tool = str(tool or "tool")[:80]

    def end_acting(self) -> None:
        with self._state_lock:
            self._acting_count = max(0, self._acting_count - 1)
            if self._acting_count == 0:
                self._acting_tool = ""

    def begin_listening(self) -> None:
        with self._state_lock:
            self._listening_count += 1

    def end_listening(self) -> None:
        with self._state_lock:
            self._listening_count = max(0, self._listening_count - 1)

    def is_listening(self) -> bool:
        with self._state_lock:
            return self._listening_count > 0

    def activity_snapshot(self) -> dict[str, Any]:
        with self._state_lock:
            return {
                "thinking_count": self._thinking_count,
                "thinking_stage": self._thinking_stage,
                "acting_count": self._acting_count,
                "acting_tool": self._acting_tool,
            }

    def _send_busy_503(self, request) -> None:
        payload = b'{"ok":false,"error_code":"server_busy"}'
        raw = (
            b"HTTP/1.1 503 Service Unavailable\r\n"
            b"Content-Type: application/json; charset=utf-8\r\n"
            + f"Content-Length: {len(payload)}\r\n".encode("ascii")
            + f"Content-Security-Policy: {CSP_HEADER}\r\n".encode("ascii")
            + b"X-Content-Type-Options: nosniff\r\n"
            + b"Cache-Control: no-store\r\n"
            + b"Referrer-Policy: no-referrer\r\n"
            + b"Connection: close\r\n\r\n"
            + payload
        )
        try:
            request.settimeout(1.0)
            request.sendall(raw)
            request.shutdown(socket.SHUT_WR)
            # Briefly drain request bytes / wait for peer FIN so Windows does not emit TCP RST.
            deadline = time.monotonic() + 0.15
            drained = 0
            while drained < 16384:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                ready, _, _ = select.select([request], [], [], remaining)
                if not ready:
                    break
                chunk = request.recv(4096)
                if not chunk:
                    break
                drained += len(chunk)
        except OSError:
            pass
        finally:
            self.close_request(request)

    def _run_guarded(self, request, client_address) -> None:
        try:
            self.process_request_thread(request, client_address)
        finally:
            self._thread_sem.release()

    def process_request(self, request, client_address) -> None:
        if not self._thread_sem.acquire(blocking=False):
            self._send_busy_503(request)
            return
        t = threading.Thread(
            target=self._run_guarded,
            args=(request, client_address),
            daemon=self.daemon_threads,
        )
        try:
            t.start()
        except Exception:
            self._thread_sem.release()
            self.shutdown_request(request)


def _load_static_assets(ui_dir: Path, token: str) -> dict[str, bytes]:
    assets: dict[str, bytes] = {}
    escaped_token = html.escape(token, quote=True)
    for route, (filename, _) in _STATIC_ALLOWLIST.items():
        path = ui_dir / filename
        if route in ("/v2", "/v2.css", "/v2.js") and not path.is_file():
            continue
        raw = path.read_bytes()
        if route in ("/", "/v2"):
            text = raw.decode("utf-8")
            if TOKEN_PLACEHOLDER not in text:
                raise ValueError(f"{filename} missing {TOKEN_PLACEHOLDER} placeholder")
            raw = text.replace(TOKEN_PLACEHOLDER, escaped_token, 1).encode("utf-8")
        assets[route] = raw
    return assets


def create_server(
    router: Router,
    policy: Policy,
    request_policy: RequestPolicy,
    persona_path: Path,
    profile_path: Path | None = None,
    ui_dir: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[EloraHTTPServer, str]:
    """Create a hardened loopback-only ELORA web chat server and its per-launch token."""
    if host != "127.0.0.1":
        raise ValueError(f"Refusing non-loopback bind host {host!r}; only '127.0.0.1' is allowed")
    target_ui_dir = _DEFAULT_UI_DIR if ui_dir is None else Path(ui_dir)
    token = secrets.token_urlsafe(32)
    assets = _load_static_assets(target_ui_dir, token)
    server = EloraHTTPServer(
        ("127.0.0.1", int(port)),
        router=router,
        policy=policy,
        request_policy=request_policy,
        persona_path=persona_path,
        profile_path=profile_path,
        static_assets=assets,
        token=token,
        clock=clock,
    )
    return server, token
