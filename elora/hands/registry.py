"""Lazy capability registry with trusted action_id deduplication (run-scoped only)."""

from __future__ import annotations

import hashlib
import importlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from elora.config import Policy
from elora.policy import GateDecision, authorize_capability

AuthFn = Callable[[str, dict, Policy], GateDecision]


@dataclass(frozen=True)
class ToolSpec:
    capability: str
    group: str
    risk: str
    module_path: str
    func_name: str
    schema: dict[str, Any]
    required_args: tuple[str, ...] = ()


def _canonical_args_hash(args: dict) -> str:
    canonical = json.dumps(args, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def make_action_id(capability: str, args: dict) -> str:
    """Trusted app-generated action_id bound to capability + canonical args hash."""
    digest = _canonical_args_hash(args)
    return f"{capability}:{digest}"


class HandRegistry:
    """Lazy-loading allowlist registry. Zero optional imports occur until execute()."""

    def __init__(self, specs: list[ToolSpec] | None = None):
        self._specs: dict[str, ToolSpec] = {}
        for spec in specs or []:
            self._specs[spec.capability] = spec

    def register(self, spec: ToolSpec) -> None:
        self._specs[spec.capability] = spec

    def load_integrated(self, candidates_dir: Path | None = None) -> list[str]:
        """Register capabilities of self-extension modules that were integrated.

        Reads the persisted proposal metadata written by ``SelfExtensionHarness``
        (``*.state.json`` with status ``integrated``) and registers a ToolSpec
        pointing at the module copied into ``elora/hands/``. Returns the names
        of the capabilities added. Never imports the module until execute().
        """
        added: list[str] = []
        if candidates_dir is None:
            candidates_dir = Path(__file__).resolve().parent.parent.parent / "tmp" / "candidates"
        if not candidates_dir.is_dir():
            return added
        for state_path in sorted(candidates_dir.glob("*.state.json")):
            try:
                data = json.loads(state_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if str(data.get("status") or "") != "integrated":
                continue
            name = str(data.get("name") or state_path.stem.replace(".state", ""))
            module_path = f"elora.hands.{name}"
            capability = str(data.get("capability") or name)
            group = str(data.get("group") or "system")
            func_name = str(data.get("func_name") or "run")
            risk = str(data.get("risk") or "low")
            schema = data.get("schema") or {
                "name": capability,
                "description": f"Self-extension capability {name}.",
                "parameters": {"type": "object", "properties": {}, "additionalProperties": True},
            }
            required_args = tuple(str(a) for a in (data.get("required_args") or ()))
            self.register(
                ToolSpec(
                    capability=capability,
                    group=group,
                    risk=risk,
                    module_path=module_path,
                    func_name=func_name,
                    schema=schema,
                    required_args=required_args,
                )
            )
            if capability not in added:
                added.append(capability)
        return added

    def all_groups(self) -> list[str]:
        """Every hand group currently registered, in registration order."""
        groups: list[str] = []
        for spec in self._specs.values():
            if spec.group not in groups:
                groups.append(spec.group)
        return groups

    def schemas_for(self, groups: list[str] | tuple[str, ...]) -> list[dict[str, Any]]:
        if not groups:
            return []
        wanted = set(groups)
        return [
            {"type": "function", "function": s.schema}
            for s in self._specs.values()
            if s.group in wanted
        ]

    def capabilities_for(self, groups: list[str] | tuple[str, ...]) -> set[str]:
        wanted = set(groups)
        return {s.capability for s in self._specs.values() if s.group in wanted}

    def execute(
        self,
        capability: str,
        args: dict,
        policy: Policy,
        *,
        auth_fn: AuthFn = authorize_capability,
        enabled_groups: list[str] | tuple[str, ...] | None = None,
        run_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        spec = self._specs.get(capability)
        if spec is None:
            return {"ok": False, "status": "deny", "error": "unknown_capability"}
        if enabled_groups is not None and spec.group not in set(enabled_groups):
            return {"ok": False, "status": "deny", "error": "hand_not_enabled"}
        if not isinstance(args, dict):
            return {"ok": False, "status": "deny", "error": "invalid_args"}
        for req in spec.required_args:
            if req not in args:
                return {"ok": False, "status": "deny", "error": f"missing_arg:{req}"}

        action_id = make_action_id(capability, args)
        decision = auth_fn(capability, args, policy)
        if decision.status != "allow":
            return {
                "ok": False,
                "status": decision.status,
                "action_id": action_id,
                "error": decision.reason,
            }

        # Run-scoped deduplication only (NOT crash-safe across restarts).
        if run_state is not None:
            seen: dict[str, str] = run_state.setdefault("executed", {})
            args_hash = _canonical_args_hash(args)
            if action_id in seen:
                if seen[action_id] != args_hash:
                    return {"ok": False, "status": "deny", "action_id": action_id, "error": "action_id_arg_mismatch"}
                return {"ok": False, "status": "deny", "action_id": action_id, "error": "duplicate_action_blocked"}
            seen[action_id] = args_hash

        mod = importlib.import_module(spec.module_path)
        fn = getattr(mod, spec.func_name)
        try:
            result = fn(args, policy)
        except (OSError, ValueError) as exc:
            return {"ok": False, "status": "error", "action_id": action_id, "error": type(exc).__name__}
        out = dict(result)
        out["action_id"] = action_id
        out.setdefault("status", "ok" if out.get("ok") else "error")
        return out


def build_default_registry() -> HandRegistry:
    return HandRegistry(
        [
            ToolSpec(
                capability="files.read",
                group="files",
                risk="low",
                module_path="elora.hands.files",
                func_name="read_file",
                required_args=("path",),
                schema={
                    "name": "files.read",
                    "description": "Read a UTF-8 text file inside allowed D: roots.",
                    "parameters": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                        "required": ["path"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="files.list",
                group="files",
                risk="low",
                module_path="elora.hands.files",
                func_name="list_dir",
                required_args=("path",),
                schema={
                    "name": "files.list",
                    "description": "List files and folders in a directory (name, type, size).",
                    "parameters": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                        "required": ["path"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="files.search",
                group="files",
                risk="low",
                module_path="elora.hands.files",
                func_name="search_files",
                required_args=("path", "pattern"),
                schema={
                    "name": "files.search",
                    "description": "Find files by name substring or text content under a directory.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "pattern": {"type": "string"},
                            "mode": {"type": "string", "enum": ["name", "content"]},
                            "max_results": {"type": "integer"},
                        },
                        "required": ["path", "pattern"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="files.write",
                group="files",
                risk="low",
                module_path="elora.hands.files",
                func_name="write_file",
                required_args=("path", "content"),
                schema={
                    "name": "files.write",
                    "description": "Write a UTF-8 text file inside writable D: roots.",
                    "parameters": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                        "required": ["path", "content"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="files.archive",
                group="files",
                risk="approval_required",
                module_path="elora.hands.files",
                func_name="archive_file",
                required_args=("path",),
                schema={
                    "name": "files.archive",
                    "description": "Move a file to the D: archive root (approval required; denied in v1).",
                    "parameters": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                        "required": ["path"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="system.observe",
                group="system",
                risk="low",
                module_path="elora.hands.system",
                func_name="observe_system",
                required_args=("name",),
                schema={
                    "name": "system.observe",
                    "description": "Read-only snapshot: ram (free/total MB) or disks (C:/D: free GB). No mutation.",
                    "parameters": {
                        "type": "object",
                        "properties": {"name": {"type": "string", "enum": ["ram", "disks"]}},
                        "required": ["name"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="tests.run",
                group="tests",
                risk="approval_required",
                module_path="elora.hands.tests_runner",
                func_name="run_unittest",
                required_args=("start_dir",),
                schema={
                    "name": "tests.run",
                    "description": "Run unittest discovery inside allowed roots (approval required; denied in v1).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "start_dir": {"type": "string"},
                            "pattern": {"type": "string"},
                        },
                        "required": ["start_dir"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="shell.run",
                group="shell",
                risk="high",
                module_path="elora.hands.shell",
                func_name="run_shell",
                required_args=("command",),
                schema={
                    "name": "shell.run",
                    "description": "Run a shell command on this PC and return its output (requires owner full authority; audited).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "command": {"type": "string"},
                            "cwd": {"type": "string"},
                            "timeout_s": {"type": "number"},
                        },
                        "required": ["command"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="python.exec",
                group="shell",
                risk="high",
                module_path="elora.hands.python_exec",
                func_name="run_python",
                required_args=("code",),
                schema={
                    "name": "python.exec",
                    "description": "Run a Python code snippet in a child interpreter and return its output (audited).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "code": {"type": "string"},
                            "cwd": {"type": "string"},
                            "timeout_s": {"type": "number"},
                        },
                        "required": ["code"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="web.request",
                group="web",
                risk="medium",
                module_path="elora.hands.web",
                func_name="request_url",
                required_args=("url",),
                schema={
                    "name": "web.request",
                    "description": "HTTP(S) request (GET/POST/PUT/PATCH/DELETE/HEAD) with optional headers and body; returns bounded text.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "url": {"type": "string"},
                            "method": {"type": "string"},
                            "headers": {"type": "object"},
                            "body": {"type": "string"},
                            "timeout_s": {"type": "number"},
                            "max_chars": {"type": "integer"},
                        },
                        "required": ["url"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="desktop.open_url",
                group="desktop",
                risk="medium",
                module_path="elora.hands.desktop_hands",
                func_name="open_url",
                required_args=("url",),
                schema={
                    "name": "desktop.open_url",
                    "description": "Open an http/https URL in the default browser.",
                    "parameters": {
                        "type": "object",
                        "properties": {"url": {"type": "string"}},
                        "required": ["url"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="voice.speak",
                group="voice",
                risk="low",
                module_path="elora.hands.voice_hand",
                func_name="speak_text",
                required_args=("text",),
                schema={
                    "name": "voice.speak",
                    "description": "Speak text aloud on the local speakers (Windows SAPI).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string"},
                            "voice": {"type": "string"},
                            "rate": {"type": "integer"},
                        },
                        "required": ["text"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="web.fetch",
                group="web",
                risk="medium",
                module_path="elora.hands.web",
                func_name="fetch_url",
                required_args=("url",),
                schema={
                    "name": "web.fetch",
                    "description": "Fetch one https:// URL (GET) and return bounded text (requires owner full authority).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "url": {"type": "string"},
                            "max_chars": {"type": "integer"},
                        },
                        "required": ["url"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="desktop.windows",
                group="desktop",
                risk="medium",
                module_path="elora.hands.desktop_hands",
                func_name="windows_list",
                schema={
                    "name": "desktop.windows",
                    "description": "List visible desktop windows (pid, process, title).",
                    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
                },
            ),
            ToolSpec(
                capability="desktop.open_app",
                group="desktop",
                risk="medium",
                module_path="elora.hands.desktop_hands",
                func_name="open_app",
                required_args=("target",),
                schema={
                    "name": "desktop.open_app",
                    "description": "Open a desktop app by shortcut name (notepad, calc, chrome...) or .exe/.lnk path.",
                    "parameters": {
                        "type": "object",
                        "properties": {"target": {"type": "string"}},
                        "required": ["target"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="desktop.focus",
                group="desktop",
                risk="medium",
                module_path="elora.hands.desktop_hands",
                func_name="focus_window",
                schema={
                    "name": "desktop.focus",
                    "description": "Bring a window to the foreground by pid or title substring.",
                    "parameters": {
                        "type": "object",
                        "properties": {"pid": {"type": "integer"}, "title": {"type": "string"}},
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="desktop.click",
                group="desktop",
                risk="medium",
                module_path="elora.hands.desktop_hands",
                func_name="click",
                required_args=("x", "y"),
                schema={
                    "name": "desktop.click",
                    "description": "Click at screen coordinates x, y (button left/right, optional double).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "x": {"type": "integer"},
                            "y": {"type": "integer"},
                            "button": {"type": "string", "enum": ["left", "right"]},
                            "double": {"type": "boolean"},
                        },
                        "required": ["x", "y"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="desktop.type",
                group="desktop",
                risk="medium",
                module_path="elora.hands.desktop_hands",
                func_name="type_text",
                required_args=("text",),
                schema={
                    "name": "desktop.type",
                    "description": "Type literal text into the focused window (optional enter).",
                    "parameters": {
                        "type": "object",
                        "properties": {"text": {"type": "string"}, "enter": {"type": "boolean"}},
                        "required": ["text"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="desktop.key",
                group="desktop",
                risk="medium",
                module_path="elora.hands.desktop_hands",
                func_name="press_key",
                required_args=("key",),
                schema={
                    "name": "desktop.key",
                    "description": "Send one allowlisted key or hotkey (enter, esc, tab, alt+tab, ctrl+c, ctrl+v, ctrl+s...).",
                    "parameters": {
                        "type": "object",
                        "properties": {"key": {"type": "string"}},
                        "required": ["key"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="desktop.capture",
                group="desktop",
                risk="medium",
                module_path="elora.hands.desktop_hands",
                func_name="capture",
                schema={
                    "name": "desktop.capture",
                    "description": "Capture the primary screen to a PNG file and return its path and size.",
                    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
                },
            ),
            ToolSpec(
                capability="desktop.ui_tree",
                group="desktop",
                risk="medium",
                module_path="elora.hands.desktop_hands",
                func_name="ui_tree",
                schema={
                    "name": "desktop.ui_tree",
                    "description": "Read the Windows UI Automation accessibility tree for the foreground or target window (named buttons, inputs, tabs, menus, bounding boxes).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "pid": {"type": "integer"},
                            "title": {"type": "string"},
                            "control_type": {"type": "string"},
                            "max_elements": {"type": "integer"},
                        },
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="desktop.click_element",
                group="desktop",
                risk="medium",
                module_path="elora.hands.desktop_hands",
                func_name="click_element",
                required_args=("name",),
                schema={
                    "name": "desktop.click_element",
                    "description": "Find a named UI Automation element, prefer direct UIA Invoke/Toggle/SelectionItem, or focus and verify ownership before clicking its center. User-move override is always enforced.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "control_type": {"type": "string"},
                            "pid": {"type": "integer"},
                            "title": {"type": "string"},
                            "exact": {"type": "boolean"},
                            "button": {"type": "string", "enum": ["left", "right"]},
                            "double": {"type": "boolean"},
                            "prefer_invoke": {"type": "boolean"},
                            "auto_focus": {"type": "boolean"},
                        },
                        "required": ["name"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="desktop.move_window",
                group="desktop",
                risk="medium",
                module_path="elora.hands.desktop_hands",
                func_name="move_window",
                schema={
                    "name": "desktop.move_window",
                    "description": "Move and resize an open desktop window via Win32 SetWindowPos (gated by owner authority + Armed + mouse-move override).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "hwnd": {"type": "string"},
                            "pid": {"type": "integer"},
                            "title": {"type": "string"},
                            "x": {"type": "integer"},
                            "y": {"type": "integer"},
                            "w": {"type": "integer"},
                            "h": {"type": "integer"},
                        },
                        "required": ["x", "y", "w", "h"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="desktop.snap_window",
                group="desktop",
                risk="medium",
                module_path="elora.hands.desktop_hands",
                func_name="snap_window",
                schema={
                    "name": "desktop.snap_window",
                    "description": "Snap an open window to left, right, top, bottom, max, min, or restore.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "hwnd": {"type": "string"},
                            "pid": {"type": "integer"},
                            "title": {"type": "string"},
                            "slot": {"type": "string", "enum": ["left", "right", "top", "bottom", "max", "min", "restore"]},
                        },
                        "required": ["slot"],
                        "additionalProperties": False,
                    },
                },
            ),
            ToolSpec(
                capability="desktop.close_window",
                group="desktop",
                risk="high",
                module_path="elora.hands.desktop_hands",
                func_name="close_window",
                schema={
                    "name": "desktop.close_window",
                    "description": "Gracefully close an open window using WM_CLOSE only (never force-kills).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "hwnd": {"type": "string"},
                            "pid": {"type": "integer"},
                            "title": {"type": "string"},
                        },
                        "additionalProperties": False,
                    },
                },
            ),
        ]
    )
