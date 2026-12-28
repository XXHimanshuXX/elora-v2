"""Persistent JSON chat history store on D: (atomic writes, archive-only removal)."""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MAX_MESSAGES_PER_CHAT = 60
_MAX_FILE_BYTES = 262144


def _safe_title(text: str) -> str:
    clean = " ".join(str(text or "").split())
    if not clean:
        return "Untitled chat"
    return clean if len(clean) <= 52 else clean[:51].rstrip() + "…"


class ChatHistoryStore:
    """Thread-safe local JSON chat store with archive-only delete."""

    def __init__(self, chats_dir: Path, archive_dir: Path | None = None):
        self.chats_dir = Path(chats_dir)
        self.archive_dir = Path(archive_dir) if archive_dir is not None else None
        self._lock = threading.Lock()
        self.chats_dir.mkdir(parents=True, exist_ok=True)

    def _path_for(self, session_id: str) -> Path:
        if not isinstance(session_id, str) or not _SESSION_ID_RE.match(session_id):
            raise ValueError("Invalid session_id")
        return self.chats_dir / f"{session_id}.json"

    def record_turn(
        self,
        session_id: str,
        user_text: str,
        assistant_text: str,
        *,
        lane: str = "fast",
        provider: str = "",
        model: str = "",
        latency_ms: int = 0,
    ) -> dict[str, Any]:
        path = self._path_for(session_id)
        now = int(time.time())
        with self._lock:
            existing: dict[str, Any] = {}
            if path.is_file():
                try:
                    raw = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        existing = raw
                except (OSError, json.JSONDecodeError):
                    existing = {}

            messages = existing.get("messages")
            if not isinstance(messages, list):
                messages = []
            messages.append({"role": "user", "content": user_text, "ts": now})
            messages.append(
                {
                    "role": "assistant",
                    "content": assistant_text,
                    "provider": provider,
                    "model": model,
                    "latency_ms": int(latency_ms),
                    "lane": lane,
                    "ts": now,
                }
            )
            if len(messages) > _MAX_MESSAGES_PER_CHAT:
                messages = messages[-_MAX_MESSAGES_PER_CHAT:]

            title = existing.get("title") or _safe_title(user_text)
            record = {
                "id": session_id,
                "title": str(title),
                "lane": lane,
                "last_provider": provider,
                "last_model": model,
                "created_ts": int(existing.get("created_ts", now)),
                "updated_ts": now,
                "messages": messages,
            }
            payload = json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(payload) > _MAX_FILE_BYTES:
                while len(messages) > 2 and len(payload) > _MAX_FILE_BYTES:
                    messages = messages[2:]
                    record["messages"] = messages
                    payload = json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

            tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
            tmp.write_bytes(payload)
            os.replace(tmp, path)
            return record

    def list_sessions(self, limit: int = 50) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        with self._lock:
            if not self.chats_dir.is_dir():
                return []
            for p in self.chats_dir.glob("*.json"):
                if p.name.startswith("."):
                    continue
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if not isinstance(data, dict):
                    continue
                sid = str(data.get("id") or p.stem)
                if not _SESSION_ID_RE.match(sid):
                    continue
                msgs = data.get("messages") if isinstance(data.get("messages"), list) else []
                out.append(
                    {
                        "id": sid,
                        "title": str(data.get("title") or "Untitled chat"),
                        "lane": str(data.get("lane") or "fast"),
                        "last_provider": str(data.get("last_provider") or ""),
                        "last_model": str(data.get("last_model") or ""),
                        "turns": len(msgs) // 2,
                        "updated_ts": int(data.get("updated_ts") or 0),
                    }
                )
        out.sort(key=lambda item: item["updated_ts"], reverse=True)
        return out[: max(1, int(limit))]

    def load_session(self, session_id: str) -> dict[str, Any] | None:
        path = self._path_for(session_id)
        with self._lock:
            if not path.is_file():
                return None
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return None
            if not isinstance(data, dict):
                return None
            return data

    def archive_session(self, session_id: str) -> bool:
        path = self._path_for(session_id)
        with self._lock:
            if not path.is_file():
                return False
            if self.archive_dir is not None:
                self.archive_dir.mkdir(parents=True, exist_ok=True)
                dest = self.archive_dir / f"{session_id}-{int(time.time())}.json"
                shutil.move(str(path), str(dest))
                return True
            path.unlink()
            return True
