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
        ]
    )
