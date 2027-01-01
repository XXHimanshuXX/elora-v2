"""Hysteresis-safe, rule-based local OS reflexes for ELORA (zero PowerShell, stdlib + ctypes).

Supports:
- Declarative JSON rules in ``config/reflexes.json`` (auto-created with safe defaults).
- Separate trigger/re-arm hysteresis thresholds, cooldowns, quiet hours, dry-run, and armed gates.
- Per-rule fault isolation: a failing rule marks itself ``degraded`` and never crashes the daemon.
- Built-in rules: ``low_ram_guard``, ``workspace_preset``, and ``process_watchdog``.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

DEFAULT_REFLEX_CONFIG: dict[str, Any] = {
    "version": 1,
    "rules": [
        {
            "id": "low_ram_guard",
            "type": "low_ram_guard",
            "enabled": True,
            "dry_run": False,
            "cooldown_s": 300,
            "requires_armed": False,
            "quiet_hours": None,
            "hysteresis": {"trigger": 512.0, "rearm": 640.0},
            "params": {"top_n": 3},
        },
        {
            "id": "workspace_preset",
            "type": "workspace_preset",
            "enabled": False,
            "dry_run": True,
            "cooldown_s": 5,
            "requires_armed": True,
            "quiet_hours": None,
            "hysteresis": {},
            "params": {
                "active_preset": "coding",
                "presets": {
                    "study": [
                        {"match": "notepad", "action": "snap", "slot": "right"},
                        {"match": "brave", "action": "snap", "slot": "left"},
                    ],
                    "coding": [
                        {"match": "code", "action": "snap", "slot": "left"},
                        {"match": "brave", "action": "snap", "slot": "right"},
                    ],
                    "reset": [
                        {"match": "notepad", "action": "snap", "slot": "restore"},
                        {"match": "brave", "action": "snap", "slot": "max"},
                    ],
                },
            },
        },
        {
            "id": "process_watchdog",
            "type": "process_watchdog",
            "enabled": False,
            "dry_run": False,
            "cooldown_s": 60,
            "requires_armed": False,
            "quiet_hours": None,
            "hysteresis": {},
            "params": {"targets": []},
        },
    ],
}

VALID_RULE_TYPES = frozenset({"low_ram_guard", "workspace_preset", "process_watchdog"})
VALID_PRESETS = frozenset({"study", "coding", "reset"})
EventEmitter = Callable[..., Any]


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _append_audit(state_dir: Path, entry: dict[str, Any]) -> None:
    try:
        p = state_dir / "actions.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        row = {"ts": int(time.time()), **entry}
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def in_quiet_hours(spec: str | None, now_ts: float) -> bool:
    """Return True when local clock time at ``now_ts`` falls inside ``HH:MM-HH:MM``."""
    if not spec or not isinstance(spec, str) or "-" not in spec:
        return False
    try:
        start_s, end_s = spec.strip().split("-", 1)
        sh, sm = (int(x) for x in start_s.strip().split(":", 1))
        eh, em = (int(x) for x in end_s.strip().split(":", 1))
        if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
            return False
    except ValueError:
        return False
    dt = datetime.fromtimestamp(now_ts)
    cur = dt.hour * 60 + dt.minute
    start_m = sh * 60 + sm
    end_m = eh * 60 + em
    if start_m == end_m:
        return False
    if start_m < end_m:
        return start_m <= cur < end_m
    return cur >= start_m or cur < end_m


def read_ram_mb() -> tuple[float | None, float | None]:
    """Read ``(free_mb, total_mb)`` via Win32 ``GlobalMemoryStatusEx`` (zero PowerShell)."""
    if sys.platform != "win32":
        return None, None
    try:
        import ctypes

        class _MEMORYSTATUSEX(ctypes.Structure):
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

        st = _MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return None, None
        return round(st.ullAvailPhys / (1024 * 1024), 1), round(st.ullTotalPhys / (1024 * 1024), 1)
    except Exception:
        return None, None


def running_processes() -> list[dict[str, Any]]:
    """Enumerate running processes ``[{pid, name}]`` via Win32 Toolhelp (zero PowerShell)."""
    if sys.platform != "win32":
        return []
    try:
        import ctypes
        import ctypes.wintypes as wt

        TH32CS_SNAPPROCESS = 0x00000002

        class _PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wt.DWORD),
                ("cntUsage", wt.DWORD),
                ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wt.DWORD),
                ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wt.DWORD),
                ("szExeFile", wt.WCHAR * 260),
            ]

        k32 = ctypes.windll.kernel32
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap in (-1, 0):
            return []
        out: list[dict[str, Any]] = []
        try:
            entry = _PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
            ok = k32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                out.append({"pid": int(entry.th32ProcessID), "name": str(entry.szExeFile)})
                ok = k32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            k32.CloseHandle(snap)
        return out
    except Exception:
        return []


def top_memory_processes(limit: int = 3) -> list[dict[str, Any]]:
    """Return top ``limit`` memory-consuming processes via Win32 ctypes (read-only, zero PowerShell)."""
    if sys.platform != "win32":
        return []
    try:
        import ctypes
        import ctypes.wintypes as wt

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        PROCESS_VM_READ = 0x0010

        class _PMC(ctypes.Structure):
            _fields_ = [
                ("cb", wt.DWORD),
                ("PageFaultCount", wt.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        k32 = ctypes.windll.kernel32
        get_pmc = getattr(k32, "K32GetProcessMemoryInfo", None)
        if get_pmc is None:
            get_pmc = ctypes.windll.psapi.GetProcessMemoryInfo

        rows: list[dict[str, Any]] = []
        for proc in running_processes():
            pid = int(proc["pid"])
            if pid <= 4:
                continue
            h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid)
            if not h:
                h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not h:
                continue
            try:
                pmc = _PMC()
                pmc.cb = ctypes.sizeof(_PMC)
                if get_pmc(h, ctypes.byref(pmc), pmc.cb):
                    ws_mb = round(pmc.WorkingSetSize / (1024 * 1024), 1)
                    rows.append({"pid": pid, "name": proc["name"], "ws_mb": ws_mb})
            finally:
                k32.CloseHandle(h)
        rows.sort(key=lambda r: r["ws_mb"], reverse=True)
        return rows[: max(1, int(limit))]
    except Exception:
        return []


def _validate_rule(raw: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    rid = str(raw.get("id") or "").strip()
    rtype = str(raw.get("type") or rid).strip()
    if not rid or rtype not in VALID_RULE_TYPES:
        return None
    hyst_raw = raw.get("hysteresis") if isinstance(raw.get("hysteresis"), dict) else {}
    hyst: dict[str, float] = {}
    if "trigger" in hyst_raw and "rearm" in hyst_raw:
        try:
            hyst = {"trigger": float(hyst_raw["trigger"]), "rearm": float(hyst_raw["rearm"])}
        except (TypeError, ValueError):
            hyst = {}
    try:
        cooldown_s = max(0.0, float(raw.get("cooldown_s", 0.0)))
    except (TypeError, ValueError):
        cooldown_s = 0.0
    qh = raw.get("quiet_hours")
    quiet_hours = str(qh).strip() if isinstance(qh, str) and qh.strip() else None
    return {
        "id": rid[:64],
        "type": rtype,
        "enabled": bool(raw.get("enabled", False)),
        "dry_run": bool(raw.get("dry_run", False)),
        "cooldown_s": cooldown_s,
        "requires_armed": bool(raw.get("requires_armed", False)),
        "quiet_hours": quiet_hours,
        "hysteresis": hyst,
        "params": dict(raw.get("params")) if isinstance(raw.get("params"), dict) else {},
    }


def load_reflexes_config(path: Path) -> dict[str, Any]:
    """Load validated rules from ``path``, creating safe defaults when absent."""
    p = Path(path)
    if not p.is_file():
        _atomic_write(p, DEFAULT_REFLEX_CONFIG)
        return json.loads(json.dumps(DEFAULT_REFLEX_CONFIG))
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return json.loads(json.dumps(DEFAULT_REFLEX_CONFIG))
    rules_raw = raw.get("rules") if isinstance(raw, dict) else None
    if not isinstance(rules_raw, list):
        return json.loads(json.dumps(DEFAULT_REFLEX_CONFIG))
    valid = [r for r in (_validate_rule(item) for item in rules_raw) if r is not None]
    if not valid:
        return json.loads(json.dumps(DEFAULT_REFLEX_CONFIG))
    return {"version": int(raw.get("version") or 1), "rules": valid}


def _fresh_rule_state() -> dict[str, Any]:
    return {
        "last_evaluated_ts": 0.0,
        "last_fired_ts": 0.0,
        "fire_count": 0,
        "last_outcome": "never",
        "suppressed_reason": "",
        "degraded": False,
        "last_error": "",
        "armed_latch": False,
        "watched_alive": {},
    }


class ReflexEngine:
    """Thread-safe, fault-isolated local reflex evaluator."""

    def __init__(
        self,
        repo_root: Path,
        *,
        state_dir: Path | None = None,
        config_path: Path | None = None,
        clock: Callable[[], float] = time.time,
        event_emit: EventEmitter | None = None,
        ram_reader: Callable[[], tuple[float | None, float | None]] = read_ram_mb,
        top_procs_reader: Callable[[int], list[dict[str, Any]]] = top_memory_processes,
        procs_reader: Callable[[], list[dict[str, Any]]] = running_processes,
        window_lister: Callable[[], list[dict[str, Any]]] | None = None,
        window_snapper: Callable[..., dict[str, Any]] | None = None,
        window_mover: Callable[..., dict[str, Any]] | None = None,
    ):
        self.repo_root = Path(repo_root)
        self.state_dir = Path(state_dir) if state_dir else self.repo_root / "state"
        self.config_path = Path(config_path) if config_path else self.repo_root / "config" / "reflexes.json"
        self.state_path = self.state_dir / "reflexes_state.json"
        self._clock = clock
        self._emit = event_emit
        self._ram_reader = ram_reader
        self._top_procs_reader = top_procs_reader
        self._procs_reader = procs_reader
        self._window_lister = window_lister
        self._window_snapper = window_snapper
        self._window_mover = window_mover
        self._lock = threading.RLock()
        self._custom_handlers: dict[str, Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]] = {}
        self._config = load_reflexes_config(self.config_path)
        self._runtime: dict[str, dict[str, Any]] = {}
        self._load_state()
        for rule in self._config["rules"]:
            self._runtime.setdefault(rule["id"], _fresh_rule_state())

    def _load_state(self) -> None:
        if not self.state_path.is_file():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        rules = raw.get("rules")
        if isinstance(rules, dict):
            for rid, st in rules.items():
                if isinstance(st, dict):
                    base = _fresh_rule_state()
                    base.update({k: st[k] for k in base if k in st})
                    self._runtime[str(rid)] = base

    def _save_state(self) -> None:
        try:
            _atomic_write(self.state_path, {"version": 1, "updated_ts": round(self._clock(), 3), "rules": self._runtime})
        except OSError:
            pass

    def _publish(self, rtype: str, severity: str, payload: dict[str, Any]) -> None:
        if self._emit is None:
            return
        try:
            self._emit("reflex", rtype, severity=severity, payload=payload, ttl_s=60)
        except Exception:
            pass

    def _find_rule(self, rule_id: str) -> dict[str, Any] | None:
        for r in self._config["rules"]:
            if r["id"] == rule_id:
                return r
        return None

    def register_handler(
        self,
        rule_id: str,
        fn: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]],
    ) -> None:
        """Register an optional test/extension handler for ``rule_id``."""
        with self._lock:
            self._custom_handlers[rule_id] = fn

    def _apply_preset(self, preset_name: str, rule: dict[str, Any], *, dry_run: bool) -> dict[str, Any]:
        presets = rule.get("params", {}).get("presets") or {}
        actions = presets.get(preset_name)
        if not isinstance(actions, list):
            return {"ok": False, "error_code": "unknown_preset", "preset": preset_name}
        from elora.hands import desktop as desktop_mod

        lister = self._window_lister or desktop_mod.list_windows_fast
        snapper = self._window_snapper or desktop_mod.snap_window
        mover = self._window_mover or desktop_mod.move_window
        wins = lister()
        applied: list[dict[str, Any]] = []
        for item in actions:
            if not isinstance(item, dict):
                continue
            needle = str(item.get("match") or "").strip().lower()
            target = next(
                (w for w in wins if needle and (needle in str(w.get("process") or "").lower() or needle in str(w.get("title") or "").lower())),
                None,
            )
            if not target:
                applied.append({"match": needle, "ok": False, "error_code": "window_not_found"})
                continue
            act = str(item.get("action") or "snap")
            hwnd = target.get("hwnd")
            if dry_run:
                applied.append({"match": needle, "hwnd": hwnd, "action": act, "slot": item.get("slot"), "dry_run": True, "ok": True})
                continue
            if act == "move":
                res = mover(hwnd=hwnd, x=int(item.get("x", 0)), y=int(item.get("y", 0)), w=int(item.get("w", 800)), h=int(item.get("h", 600)))
            else:
                res = snapper(str(item.get("slot") or "left"), hwnd=hwnd)
            applied.append({"match": needle, "hwnd": hwnd, "action": act, **res})
        ok = any(a.get("ok") for a in applied) if applied else True
        _append_audit(self.state_dir, {"capability": "reflex.workspace_preset", "preset": preset_name, "dry_run": dry_run, "ok": ok, "count": len(applied)})
        return {"ok": ok, "preset": preset_name, "dry_run": dry_run, "applied": applied}

    def evaluate_all(
        self,
        *,
        halted: bool = False,
        owner_granted: bool = False,
        desktop_armed: bool = False,
    ) -> list[dict[str, Any]]:
        """Evaluate every configured rule once with hysteresis, cooldown, quiet hours, and fault isolation."""
        now = self._clock()
        results: list[dict[str, Any]] = []
        with self._lock:
            for rule in self._config["rules"]:
                rid = rule["id"]
                st = self._runtime.setdefault(rid, _fresh_rule_state())
                st["last_evaluated_ts"] = round(now, 3)

                if halted:
                    st["suppressed_reason"] = "halted"
                    st["last_outcome"] = "suppressed"
                    results.append({"id": rid, "fired": False, "suppressed_reason": "halted"})
                    continue
                if not rule["enabled"]:
                    st["suppressed_reason"] = "disabled"
                    st["last_outcome"] = "suppressed"
                    results.append({"id": rid, "fired": False, "suppressed_reason": "disabled"})
                    continue
                if in_quiet_hours(rule.get("quiet_hours"), now):
                    st["suppressed_reason"] = "quiet_hours"
                    st["last_outcome"] = "suppressed"
                    results.append({"id": rid, "fired": False, "suppressed_reason": "quiet_hours"})
                    continue
                if rule["requires_armed"] and not (owner_granted and desktop_armed):
                    st["suppressed_reason"] = "disarmed"
                    st["last_outcome"] = "suppressed"
                    results.append({"id": rid, "fired": False, "suppressed_reason": "disarmed"})
                    continue

                cd = float(rule.get("cooldown_s") or 0.0)
                if st["last_fired_ts"] > 0 and (now - float(st["last_fired_ts"])) < cd:
                    st["suppressed_reason"] = "cooldown"
                    st["last_outcome"] = "suppressed"
                    results.append({"id": rid, "fired": False, "suppressed_reason": "cooldown"})
                    continue

                try:
                    custom = self._custom_handlers.get(rid)
                    if custom is not None:
                        out = custom(rule, st)
                    elif rule["type"] == "low_ram_guard":
                        out = self._eval_low_ram(rule, st)
                    elif rule["type"] == "process_watchdog":
                        out = self._eval_watchdog(rule, st)
                    elif rule["type"] == "workspace_preset":
                        preset = str(rule.get("params", {}).get("active_preset") or "coding")
                        res = self._apply_preset(preset, rule, dry_run=bool(rule["dry_run"]))
                        out = {"fired": True, "severity": "info", "detail": res}
                    else:
                        out = {"fired": False, "suppressed_reason": ""}

                    st["degraded"] = False
                    st["last_error"] = ""
                    if out.get("fired"):
                        st["last_fired_ts"] = round(now, 3)
                        st["fire_count"] = int(st["fire_count"]) + 1
                        st["suppressed_reason"] = ""
                        st["last_outcome"] = "dry_run" if rule["dry_run"] else "fired"
                        payload = {
                            "rule_id": rid,
                            "dry_run": bool(rule["dry_run"]),
                            "fire_count": st["fire_count"],
                            **(out.get("detail") or {}),
                        }
                        self._publish(f"reflex.{rid}", str(out.get("severity") or "warn"), payload)
                        results.append({"id": rid, "fired": True, "dry_run": bool(rule["dry_run"]), "detail": payload})
                    else:
                        reason = str(out.get("suppressed_reason") or "")
                        st["suppressed_reason"] = reason
                        st["last_outcome"] = "suppressed" if reason else "ok"
                        results.append({"id": rid, "fired": False, "suppressed_reason": reason})
                except Exception as exc:  # noqa: BLE001 - fault isolation: never crash daemon
                    st["degraded"] = True
                    st["last_error"] = f"{type(exc).__name__}: {exc}"[:240]
                    st["last_outcome"] = "degraded"
                    st["suppressed_reason"] = ""
                    self._publish(
                        "reflex.degraded",
                        "error",
                        {"rule_id": rid, "error": st["last_error"]},
                    )
                    results.append({"id": rid, "fired": False, "degraded": True, "error": st["last_error"]})
            self._save_state()
        return results

    def _eval_low_ram(self, rule: dict[str, Any], st: dict[str, Any]) -> dict[str, Any]:
        free_mb, total_mb = self._ram_reader()
        if free_mb is None:
            return {"fired": False, "suppressed_reason": ""}
        hyst = rule.get("hysteresis") or {}
        trig = float(hyst.get("trigger", 512.0))
        rearm = float(hyst.get("rearm", 640.0))
        if st.get("armed_latch"):
            if free_mb >= rearm:
                st["armed_latch"] = False
            return {"fired": False, "suppressed_reason": "hysteresis"}
        if free_mb < trig:
            st["armed_latch"] = True
            top_n = int((rule.get("params") or {}).get("top_n", 3))
            top = self._top_procs_reader(top_n)
            return {
                "fired": True,
                "severity": "warn",
                "detail": {
                    "ram_free_mb": free_mb,
                    "ram_total_mb": total_mb,
                    "trigger_mb": trig,
                    "rearm_mb": rearm,
                    "top_processes": top,
                },
            }
        return {"fired": False, "suppressed_reason": ""}

    def _eval_watchdog(self, rule: dict[str, Any], st: dict[str, Any]) -> dict[str, Any]:
        targets = (rule.get("params") or {}).get("targets") or []
        if not isinstance(targets, list) or not targets:
            return {"fired": False, "suppressed_reason": ""}
        procs = self._procs_reader()
        alive_names = {str(p.get("name") or "").lower() for p in procs}
        alive_pids = {str(p.get("pid")) for p in procs}
        prev = st.get("watched_alive") if isinstance(st.get("watched_alive"), dict) else {}
        cur: dict[str, bool] = {}
        exited: list[str] = []
        for t in targets:
            key = str(t).strip()
            if not key:
                continue
            low = key.lower()
            is_up = (low in alive_pids) if key.isdigit() else (low in alive_names)
            cur[key] = is_up
            if prev.get(key) is True and not is_up:
                exited.append(key)
        st["watched_alive"] = cur
        if exited:
            return {"fired": True, "severity": "warn", "detail": {"exited": exited}}
        return {"fired": False, "suppressed_reason": ""}

    def toggle(
        self,
        rule_id: str,
        *,
        enabled: bool | None = None,
        dry_run: bool | None = None,
        trigger_preset: str | None = None,
        halted: bool = False,
        owner_granted: bool = False,
        desktop_armed: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            rule = self._find_rule(rule_id)
            if rule is None:
                return {"ok": False, "status_code": 404, "error_code": "unknown_rule"}
            if trigger_preset is not None:
                preset = str(trigger_preset).strip().lower()
                if preset not in VALID_PRESETS:
                    return {"ok": False, "status_code": 400, "error_code": "invalid_preset"}
                if halted:
                    return {"ok": False, "status_code": 403, "error_code": "halted"}
                effective_dry = bool(rule["dry_run"]) if dry_run is None else bool(dry_run)
                if not effective_dry and not (owner_granted and desktop_armed):
                    return {
                        "ok": False,
                        "status_code": 403,
                        "error_code": "authority_required" if not owner_granted else "hands_disarmed",
                    }
                res = self._apply_preset(preset, rule, dry_run=effective_dry)
                self._publish("reflex.workspace_preset", "info" if res.get("ok") else "error", {"rule_id": rule_id, **res})
                return {"ok": bool(res.get("ok")), "status_code": 200 if res.get("ok") else 400, **res}

            if enabled is not None:
                rule["enabled"] = bool(enabled)
            if dry_run is not None:
                rule["dry_run"] = bool(dry_run)
            _atomic_write(self.config_path, self._config)
            st = self._runtime.setdefault(rule_id, _fresh_rule_state())
            if not rule["enabled"]:
                st["suppressed_reason"] = "disabled"
            self._save_state()
            self._publish("reflex.toggled", "info", {"rule_id": rule_id, "enabled": rule["enabled"], "dry_run": rule["dry_run"]})
            return {"ok": True, "status_code": 200, "rule": self._rule_view(rule, st)}

    def _rule_view(self, rule: dict[str, Any], st: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": rule["id"],
            "type": rule["type"],
            "enabled": rule["enabled"],
            "dry_run": rule["dry_run"],
            "cooldown_s": rule["cooldown_s"],
            "requires_armed": rule["requires_armed"],
            "quiet_hours": rule["quiet_hours"],
            "hysteresis": rule["hysteresis"],
            "state": {
                "last_evaluated_ts": st["last_evaluated_ts"],
                "last_fired_ts": st["last_fired_ts"],
                "fire_count": st["fire_count"],
                "last_outcome": st["last_outcome"],
                "suppressed_reason": st["suppressed_reason"],
                "degraded": st["degraded"],
                "last_error": st["last_error"],
                "armed_latch": st["armed_latch"],
            },
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            rules = [self._rule_view(r, self._runtime.setdefault(r["id"], _fresh_rule_state())) for r in self._config["rules"]]
            degraded = sum(1 for r in rules if r["state"]["degraded"])
            return {"ok": True, "config_path": str(self.config_path), "rule_count": len(rules), "degraded_count": degraded, "rules": rules}
