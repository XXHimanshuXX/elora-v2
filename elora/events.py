"""Unified event timeline, approval inbox, schedule store, and daemon pause flag.

Stdlib only. Atomic JSON writes. No network calls.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from elora.daemon import _atomic_write, _now


def _read_jsonl(path: Path, limit: int = 40) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
    except OSError:
        return []
    for ln in lines:
        if not ln.strip():
            continue
        try:
            item = json.loads(ln)
            if isinstance(item, dict):
                out.append(item)
        except json.JSONDecodeError:
            continue
    return out


# ---------------------------------------------------------------------------
# Unified Live Event Feed
# ---------------------------------------------------------------------------


def collect_events(
    state_dir: Path,
    *,
    root: Path | None = None,
    kind: str = "",
    limit: int = 80,
) -> list[dict[str, Any]]:
    """Merge chronological events across all ELORA audit and runtime logs."""
    sd = Path(state_dir)
    rt = Path(root) if root else sd.parent
    want = str(kind or "").strip().lower()
    events: list[dict[str, Any]] = []

    def _add(ev_kind: str, ts: Any, title: str, detail: str = "", level: str = "info") -> None:
        if want and want != "all" and ev_kind != want:
            return
        try:
            ts_int = int(ts or 0)
        except (TypeError, ValueError):
            ts_int = 0
        events.append({
            "kind": ev_kind,
            "ts": ts_int,
            "title": str(title)[:180],
            "detail": str(detail)[:260],
            "level": level,
        })

    for a in _read_jsonl(sd / "actions.jsonl", 40):
        rc = a.get("returncode")
        cap = a.get("capability") or "action"
        if isinstance(rc, int):
            ok = rc == 0
            title = f"{cap} (rc={rc}, {a.get('elapsed_ms', 0)}ms)"
        else:
            ok = bool(a.get("ok"))
            status_lbl = "ok" if ok else str(a.get("error_code") or "err")
            title = f"{cap} ({status_lbl})"
        detail = a.get("command") or a.get("code") or a.get("url") or ""
        if not detail:
            if cap == "desktop.ui_tree":
                cnt = a.get("count")
                cnt_txt = f" · {cnt} control" if cnt == 1 else (f" · {cnt} controls" if isinstance(cnt, int) else "")
                detail = f"{a.get('title') or 'Foreground window'}{cnt_txt}"
            elif a.get("name") or a.get("target") or a.get("key"):
                detail = str(a.get("name") or a.get("target") or a.get("key"))
            elif isinstance(a.get("chars"), int):
                detail = f"Typed {a['chars']} chars"
        _add("action", a.get("ts"), title, str(detail), "ok" if ok else "err")

    for e in _read_jsonl(sd / "episodes.jsonl", 40):
        st = e.get("status")
        if st not in ("done", "failed"):
            continue
        _add(
            "goal",
            e.get("ts"),
            f"goal {st} [{e.get('origin') or 'manual'}]",
            str(e.get("title") or e.get("summary") or e.get("error") or ""),
            "ok" if st == "done" else "err",
        )

    for d in _read_jsonl(sd / "defense.jsonl", 20):
        healthy = bool(d.get("healthy", True))
        keys = d.get("finding_keys") or []
        _add(
            "defense",
            d.get("ts"),
            "shield clear" if healthy else f"shield findings: {', '.join(keys)}",
            f"{len(d.get('checks') or [])} checks",
            "ok" if healthy else "warn",
        )

    for h in _read_jsonl(sd / "heal.jsonl", 20):
        _add("heal", h.get("ts"), f"heal: {h.get('action')} ({h.get('detail')})", str(h.get("extra") or ""), "warn")

    for s in _read_jsonl(sd / "supervisor.jsonl", 20):
        _add("supervisor", s.get("ts"), f"supervisor: {s.get('action')}", str(s.get("detail") or ""), "warn")

    for w in _read_jsonl(sd / "wake.jsonl", 20):
        _add("wake", w.get("ts"), f"wake: {w.get('event')}", str(w.get("command") or w.get("heard") or w.get("error") or ""), "ok" if w.get("event") in ("wake", "wake_followup") else "warn")

    for p in _read_jsonl(sd / "perception.jsonl", 25):
        findings = p.get("findings") or []
        if not findings:
            continue
        msg = "; ".join(str(f.get("message") or f.get("key") or "") for f in findings[:2])
        _add("perception", p.get("ts"), f"perception: {len(findings)} finding(s)", msg, "warn")

    dep_log = rt / "tmp" / "deployed" / "deployments.jsonl"
    for dep in _read_jsonl(dep_log, 20):
        ok = bool(dep.get("ok"))
        _add(
            "deploy",
            dep.get("ts"),
            f"{dep.get('event')}: {dep.get('name')} v{dep.get('version') or ''}".strip(),
            str(dep.get("deployed_to") or dep.get("restored_from") or ""),
            "ok" if ok else "err",
        )

    for ap in ApprovalQueue(sd / "approvals.json").list(limit=20):
        st = ap.get("status")
        _add(
            "approval",
            ap.get("decided_ts") or ap.get("created_ts"),
            f"approval {st}: {ap.get('kind')}",
            str(ap.get("summary") or ""),
            "warn" if st == "pending" else ("ok" if st == "approved" else "err"),
        )

    events.sort(key=lambda item: item["ts"], reverse=True)
    return events[: max(1, min(200, int(limit)))]


# ---------------------------------------------------------------------------
# Interactive Approval Queue
# ---------------------------------------------------------------------------


class ApprovalQueue:
    """Durable human-in-the-loop inbox for sensitive commands, diffs, and deploys."""

    def __init__(self, path: Path, *, max_items: int = 100):
        self.path = Path(path)
        self.max_items = max_items
        self._lock = threading.RLock()

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        items = data.get("items") if isinstance(data, dict) else None
        return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []

    def _save(self, items: list[dict[str, Any]]) -> None:
        _atomic_write(self.path, {"version": 1, "items": items[-self.max_items :]})

    def list(self, *, status: str = "", limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            items = self._load()
        want = str(status or "").strip().lower()
        if want:
            items = [i for i in items if str(i.get("status") or "").lower() == want]
        items.sort(key=lambda i: int(i.get("created_ts") or 0), reverse=True)
        return items[:limit]

    def request(
        self,
        kind: str,
        summary: str,
        *,
        detail: str = "",
        risk: str = "medium",
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        item = {
            "id": "ap-" + uuid.uuid4().hex[:8],
            "kind": str(kind or "action")[:40],
            "summary": str(summary or "")[:240],
            "detail": str(detail or "")[:2000],
            "risk": str(risk or "medium")[:20],
            "payload": payload or {},
            "status": "pending",
            "created_ts": _now(),
            "decided_ts": None,
            "note": "",
        }
        with self._lock:
            items = self._load()
            items.append(item)
            self._save(items)
        return item

    def decide(self, approval_id: str, decision: str, *, note: str = "") -> dict[str, Any] | None:
        dec = str(decision or "").strip().lower()
        if dec in ("approve", "approved", "allow"):
            new_status = "approved"
        elif dec in ("deny", "denied", "reject", "rejected"):
            new_status = "denied"
        else:
            raise ValueError(f"invalid decision: {decision!r}")
        with self._lock:
            items = self._load()
            for item in items:
                if item.get("id") == approval_id:
                    item["status"] = new_status
                    item["decided_ts"] = _now()
                    item["note"] = str(note or "")[:300]
                    self._save(items)
                    return dict(item)
        return None


# ---------------------------------------------------------------------------
# Schedules & Watchers
# ---------------------------------------------------------------------------


class ScheduleStore:
    """User-editable recurring goal triggers polled by the running daemon."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        items = data.get("schedules") if isinstance(data, dict) else None
        return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []

    def _save(self, items: list[dict[str, Any]]) -> None:
        _atomic_write(self.path, {"version": 1, "schedules": items})

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._load())

    def add(self, title: str, interval_s: int, *, lane: str = "coding", origin: str = "schedule") -> dict[str, Any]:
        clean = " ".join(str(title or "").split()).strip()
        if not clean:
            raise ValueError("schedule title must not be empty")
        interval = max(60, min(7 * 86400, int(interval_s)))
        sched = {
            "id": "sc-" + uuid.uuid4().hex[:8],
            "title": clean[:400],
            "interval_s": interval,
            "lane": str(lane or "coding"),
            "origin": str(origin or "schedule"),
            "enabled": True,
            "created_ts": _now(),
            "last_run_ts": 0,
            "runs": 0,
        }
        with self._lock:
            items = self._load()
            items.append(sched)
            self._save(items)
        return sched

    def toggle(self, sched_id: str, enabled: bool) -> dict[str, Any] | None:
        with self._lock:
            items = self._load()
            for item in items:
                if item.get("id") == sched_id:
                    item["enabled"] = bool(enabled)
                    self._save(items)
                    return dict(item)
        return None

    def delete(self, sched_id: str) -> bool:
        with self._lock:
            items = self._load()
            kept = [i for i in items if i.get("id") != sched_id]
            if len(kept) == len(items):
                return False
            self._save(kept)
            return True

    def due_and_mark(self, now: int | None = None) -> list[dict[str, Any]]:
        """Return enabled schedules whose interval elapsed, advancing ``last_run_ts``."""
        ts = _now() if now is None else int(now)
        due: list[dict[str, Any]] = []
        with self._lock:
            items = self._load()
            changed = False
            for item in items:
                if not item.get("enabled"):
                    continue
                last_run = int(item.get("last_run_ts") or 0)
                interval = max(60, int(item.get("interval_s") or 3600))
                if last_run == 0 or (ts - last_run) >= interval:
                    item["last_run_ts"] = ts
                    item["runs"] = int(item.get("runs") or 0) + 1
                    due.append(dict(item))
                    changed = True
            if changed:
                self._save(items)
        return due


# ---------------------------------------------------------------------------
# Daemon Pause / Resume Flag
# ---------------------------------------------------------------------------


def _pause_flag_path(state_dir: Path) -> Path:
    return Path(state_dir) / "daemon_pause.flag"


def is_daemon_paused(state_dir: Path) -> bool:
    return _pause_flag_path(state_dir).is_file()


def set_daemon_paused(state_dir: Path, paused: bool) -> bool:
    p = _pause_flag_path(state_dir)
    if paused:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"paused": True, "ts": _now()}), encoding="utf-8")
        os.replace(tmp, p)
        return True
    try:
        p.unlink(missing_ok=True)
    except OSError:
        pass
    return False
