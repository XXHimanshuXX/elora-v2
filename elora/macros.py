"""Declarative, zero-token local task macros for ELORA (stdlib only, no eval/exec).

Macros live as plain JSON files under ``config/macros/<name>.json``.
- Exact normalized trigger matching only (ambiguous or missing matches fall through to the LLM).
- Strict schema & registry validation (unknown tools and shell metacharacters rejected).
- Mutating desktop/shell steps enforce ``owner_granted`` + ``desktop_armed`` + ``halt_check()``.
- ``export_last`` drafts macros with ``approved: false`` until explicitly reviewed and enabled.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

MUTATING_TOOLS: frozenset[str] = frozenset({
    "desktop.click",
    "desktop.click_element",
    "desktop.close_window",
    "desktop.focus",
    "desktop.key",
    "desktop.move_window",
    "desktop.open_app",
    "desktop.open_url",
    "desktop.snap_window",
    "desktop.type",
    "shell.run",
    "python.exec",
    "files.write",
    "files.archive",
})

_VALID_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_PLACEHOLDER = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")
_SHELL_META = re.compile(r"[;|&`><\r\n]|\$\(")
_VALID_PARAM_TYPES = frozenset({"str", "int", "float", "bool"})
_VALID_ON_ERROR = frozenset({"abort", "continue"})


def normalize_trigger(text: str) -> str:
    """Normalize a phrase for exact deterministic trigger matching."""
    cleaned = re.sub(r"[^\w\s]", " ", str(text or "").lower())
    return " ".join(cleaned.split())


def _safe_name(name: str) -> str:
    slug = str(name or "").strip().lower()
    if not _VALID_NAME.match(slug):
        raise ValueError(f"Invalid macro name {name!r}; use lowercase [a-z0-9_-].")
    return slug


def _has_shell_meta(value: Any) -> bool:
    if isinstance(value, str):
        return bool(_SHELL_META.search(value))
    if isinstance(value, list):
        return any(_has_shell_meta(x) for x in value)
    if isinstance(value, dict):
        return any(_has_shell_meta(v) for v in value.values())
    return False


def _coerce_param(key: str, raw: Any, spec: dict[str, Any]) -> Any:
    ptype = str(spec.get("type") or "str")
    if ptype == "bool":
        if isinstance(raw, bool):
            return raw
        low = str(raw).strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off"):
            return False
        raise ValueError(f"Param {key!r} must be bool, got {raw!r}")
    if ptype == "int":
        if isinstance(raw, bool):
            raise ValueError(f"Param {key!r} must be int, got bool")
        return int(raw)
    if ptype == "float":
        if isinstance(raw, bool):
            raise ValueError(f"Param {key!r} must be float, got bool")
        return float(raw)
    return str(raw)


def _substitute(obj: Any, values: dict[str, Any]) -> Any:
    if isinstance(obj, str):
        m = _PLACEHOLDER.fullmatch(obj.strip())
        if m:
            key = m.group(1)
            if key not in values:
                raise ValueError(f"Missing macro parameter: {key!r}")
            val = values[key]
            if isinstance(val, str) and _SHELL_META.search(val):
                raise ValueError(f"Unsafe shell metacharacters in param {key!r}")
            return val

        def _repl(match: re.Match[str]) -> str:
            key = match.group(1)
            if key not in values:
                raise ValueError(f"Missing macro parameter: {key!r}")
            sval = str(values[key])
            if _SHELL_META.search(sval):
                raise ValueError(f"Unsafe shell metacharacters in param {key!r}")
            return sval

        out = _PLACEHOLDER.sub(_repl, obj)
        if _SHELL_META.search(out):
            raise ValueError("Unsafe shell metacharacters in substituted macro argument")
        return out
    if isinstance(obj, list):
        return [_substitute(x, values) for x in obj]
    if isinstance(obj, dict):
        return {str(k): _substitute(v, values) for k, v in obj.items()}
    return obj


def _append_audit(state_dir: Path, entry: dict[str, Any]) -> None:
    try:
        p = state_dir / "actions.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        row = {"ts": int(time.time()), **entry}
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def validate_macro(data: dict[str, Any], *, known_tools: frozenset[str] | set[str]) -> dict[str, Any]:
    """Validate a declarative macro dict against schema, safety rules, and registered tools."""
    if not isinstance(data, dict):
        raise ValueError("Macro must be a JSON object")
    name = _safe_name(str(data.get("name") or ""))
    desc = str(data.get("description") or "").strip()[:240]
    approved = bool(data.get("approved", True))

    triggers_raw = data.get("triggers")
    if not isinstance(triggers_raw, list):
        raise ValueError("Macro 'triggers' must be a list of strings")
    triggers = [normalize_trigger(t) for t in triggers_raw if normalize_trigger(t)]

    params_raw = data.get("params") if isinstance(data.get("params"), dict) else {}
    params: dict[str, dict[str, Any]] = {}
    for pk, ps in params_raw.items():
        if not isinstance(ps, dict):
            raise ValueError(f"Param spec for {pk!r} must be an object")
        ptype = str(ps.get("type") or "str")
        if ptype not in _VALID_PARAM_TYPES:
            raise ValueError(f"Unsupported param type {ptype!r} for {pk!r}")
        params[str(pk)] = {"type": ptype, **({"default": ps["default"]} if "default" in ps else {})}

    steps_raw = data.get("steps")
    if not isinstance(steps_raw, list) or not steps_raw:
        raise ValueError("Macro 'steps' must be a non-empty list")

    steps: list[dict[str, Any]] = []
    needs_armed = bool(data.get("requires_armed", False))
    for i, st in enumerate(steps_raw):
        if not isinstance(st, dict):
            raise ValueError(f"Step {i} must be an object")
        tool = str(st.get("tool") or "").strip()
        if tool not in known_tools:
            raise ValueError(f"Unknown tool {tool!r} in step {i}")
        args = st.get("args") if isinstance(st.get("args"), dict) else {}
        if _has_shell_meta(args):
            raise ValueError(f"Unsafe shell metacharacters in static args of step {i}")
        on_error = str(st.get("on_error") or "abort").strip().lower()
        if on_error not in _VALID_ON_ERROR:
            raise ValueError(f"Invalid on_error {on_error!r} in step {i}")
        try:
            timeout_s = max(0.1, min(60.0, float(st.get("timeout_s", 10.0))))
        except (TypeError, ValueError):
            raise ValueError(f"Invalid timeout_s in step {i}")
        if tool in MUTATING_TOOLS:
            needs_armed = True
        steps.append({"tool": tool, "args": args, "timeout_s": timeout_s, "on_error": on_error})

    return {
        "name": name,
        "description": desc,
        "approved": approved,
        "triggers": triggers,
        "params": params,
        "requires_armed": needs_armed,
        "steps": steps,
    }


def _known_tools(registry: Any) -> set[str]:
    if hasattr(registry, "_specs") and isinstance(registry._specs, dict):
        return set(registry._specs.keys())
    return set()


class MacroEngine:
    """Zero-token deterministic local macro loader, matcher, previewer, and runner."""

    def __init__(
        self,
        repo_root: Path,
        *,
        registry: Any = None,
        macros_dir: Path | None = None,
        state_dir: Path | None = None,
        event_emit: Callable[..., Any] | None = None,
    ):
        self.repo_root = Path(repo_root)
        self.macros_dir = Path(macros_dir) if macros_dir else self.repo_root / "config" / "macros"
        self.state_dir = Path(state_dir) if state_dir else self.repo_root / "state"
        self._emit = event_emit
        if registry is None:
            from elora.hands.registry import build_default_registry

            registry = build_default_registry()
        self.registry = registry
        self._tools = _known_tools(registry)

    def _publish(self, stage: str, severity: str, payload: dict[str, Any]) -> None:
        if self._emit is None:
            return
        try:
            self._emit("macro", f"stage.{stage}", severity=severity, payload=payload, ttl_s=60)
        except Exception:
            pass

    def list_macros(self) -> list[dict[str, Any]]:
        if not self.macros_dir.is_dir():
            return []
        out: list[dict[str, Any]] = []
        for path in sorted(self.macros_dir.glob("*.json")):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                out.append(validate_macro(raw, known_tools=self._tools))
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                out.append({"name": path.stem, "invalid": True, "error": str(exc), "approved": False, "triggers": [], "steps": []})
        return out

    def load(self, name: str) -> dict[str, Any]:
        slug = _safe_name(name)
        path = self.macros_dir / f"{slug}.json"
        if not path.is_file():
            raise FileNotFoundError(f"Macro not found: {slug}")
        raw = json.loads(path.read_text(encoding="utf-8"))
        return validate_macro(raw, known_tools=self._tools)

    def match_exact_trigger(self, phrase: str) -> dict[str, Any] | None:
        """Return macro iff exactly ONE approved macro matches the normalized phrase."""
        norm = normalize_trigger(phrase)
        if not norm:
            return None
        matches = [
            m for m in self.list_macros()
            if not m.get("invalid") and m.get("approved") and norm in (m.get("triggers") or [])
        ]
        if len(matches) != 1:
            return None
        return matches[0]

    def _resolve_steps(self, macro: dict[str, Any], params: dict[str, Any] | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        given = dict(params or {})
        resolved_params: dict[str, Any] = {}
        for k, spec in (macro.get("params") or {}).items():
            if k in given:
                resolved_params[k] = _coerce_param(k, given[k], spec)
            elif "default" in spec:
                resolved_params[k] = _coerce_param(k, spec["default"], spec)
            else:
                raise ValueError(f"Missing required macro parameter: {k!r}")
        for k, v in given.items():
            if k not in resolved_params:
                resolved_params[k] = v
        resolved_steps = [
            {
                "tool": s["tool"],
                "args": _substitute(s["args"], resolved_params),
                "timeout_s": s["timeout_s"],
                "on_error": s["on_error"],
            }
            for s in macro["steps"]
        ]
        return resolved_params, resolved_steps

    def preview(self, name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        macro = self.load(name)
        resolved_params, resolved_steps = self._resolve_steps(macro, params)
        return {
            "ok": True,
            "dry_run": True,
            "name": macro["name"],
            "description": macro["description"],
            "approved": macro["approved"],
            "requires_armed": macro["requires_armed"],
            "params": resolved_params,
            "steps": resolved_steps,
        }

    def run(
        self,
        name: str,
        params: dict[str, Any] | None = None,
        *,
        policy: Any,
        owner_granted: bool = False,
        desktop_armed: bool = False,
        halted: bool = False,
        halt_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        t0 = time.monotonic()
        macro = self.load(name)
        self._publish("intent", "info", {"macro": macro["name"], "zero_token": True})

        if not macro["approved"]:
            self._publish("validate", "error", {"macro": macro["name"], "error": "macro_not_approved"})
            return {"ok": False, "error_code": "macro_not_approved", "name": macro["name"]}

        if halted or (halt_check is not None and halt_check()):
            self._publish("validate", "error", {"macro": macro["name"], "error": "halted"})
            return {"ok": False, "error_code": "halted", "name": macro["name"], "completed_steps": []}

        if macro["requires_armed"] and not (owner_granted and desktop_armed):
            code = "authority_required" if not owner_granted else "hands_disarmed"
            self._publish("validate", "error", {"macro": macro["name"], "error": code})
            return {"ok": False, "error_code": code, "name": macro["name"], "completed_steps": []}

        resolved_params, resolved_steps = self._resolve_steps(macro, params)
        self._publish("validate", "info", {"macro": macro["name"], "steps": len(resolved_steps), "ok": True})

        completed: list[dict[str, Any]] = []
        aborted = False
        abort_reason = ""
        for idx, step in enumerate(resolved_steps):
            if halted or (halt_check is not None and halt_check()):
                aborted = True
                abort_reason = "halted"
                break
            st_t0 = time.monotonic()
            res = self.registry.execute(step["tool"], step["args"], policy) or {}
            st_ms = max(0, int((time.monotonic() - st_t0) * 1000))
            ok = bool(res.get("ok", False))
            err = ""
            if not ok:
                err = (
                    str(
                        res.get("error_code")
                        or res.get("error")
                        or res.get("reason")
                        or res.get("status")
                        or "step_failed"
                    ).strip()
                    or "step_failed"
                )
            rec = {"index": idx, "tool": step["tool"], "ok": ok, "duration_ms": st_ms, "error": err}
            completed.append(rec)
            self._publish("execute", "success" if ok else "error", {"macro": macro["name"], **rec})
            if not ok and step["on_error"] == "abort":
                aborted = True
                abort_reason = rec["error"] or "step_failed"
                break

        total_ms = max(0, int((time.monotonic() - t0) * 1000))
        all_ok = (not aborted) and all(c["ok"] for c in completed)
        self._publish(
            "verify",
            "success" if all_ok else "error",
            {"macro": macro["name"], "ok": all_ok, "aborted": aborted, "duration_ms": total_ms, "completed": len(completed)},
        )
        _append_audit(
            self.state_dir,
            {
                "capability": "macro.run",
                "macro": macro["name"],
                "ok": all_ok,
                "aborted": aborted,
                "abort_reason": abort_reason,
                "completed_steps": [c["tool"] for c in completed],
                "duration_ms": total_ms,
                "zero_token": True,
            },
        )
        return {
            "ok": all_ok,
            "name": macro["name"],
            "zero_token": True,
            "aborted": aborted,
            "abort_reason": abort_reason,
            "duration_ms": total_ms,
            "params": resolved_params,
            "completed_steps": completed,
        }

    def export_last(self, name: str, *, limit: int = 8) -> dict[str, Any]:
        """Draft an unapproved (``approved: false``) JSON macro from recent ``state/actions.jsonl`` rows."""
        slug = _safe_name(name)
        audit_path = self.state_dir / "actions.jsonl"
        if not audit_path.is_file():
            return {"ok": False, "error_code": "no_action_history"}
        steps: list[dict[str, Any]] = []
        lines = audit_path.read_text(encoding="utf-8").splitlines()[-max(1, limit * 3) :]
        for ln in lines:
            try:
                row = json.loads(ln)
            except json.JSONDecodeError:
                continue
            cap = str(row.get("capability") or "").strip()
            if cap not in self._tools:
                continue
            args = row.get("args") if isinstance(row.get("args"), dict) else {}
            if _has_shell_meta(args):
                continue
            steps.append({"tool": cap, "args": args, "timeout_s": 10.0, "on_error": "abort"})
        steps = steps[-limit:]
        if not steps:
            return {"ok": False, "error_code": "no_exportable_steps"}
        draft = {
            "name": slug,
            "description": "Draft exported from state/actions.jsonl (review before approving).",
            "approved": False,
            "triggers": [],
            "params": {},
            "requires_armed": any(s["tool"] in MUTATING_TOOLS for s in steps),
            "steps": steps,
        }
        out_path = self.macros_dir / f"{slug}.json"
        _atomic_write(out_path, draft)
        return {"ok": True, "path": str(out_path), "approved": False, "steps": len(steps), "macro": draft}
