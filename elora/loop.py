"""Bounded Observe -> Plan -> Validate -> Execute -> Verify agent loop."""

from __future__ import annotations

import json
import time
from typing import Any, Callable

from elora.config import Policy
from elora.hands.registry import HandRegistry
from elora.policy import GateDecision, authorize_capability
from elora.router import RequestPolicy, Router

MAX_CONTEXT_CHARS = 32000


def _wrap_untrusted_tool_output(capability: str, result: dict[str, Any], max_chars: int) -> str:
    raw = json.dumps(result, ensure_ascii=True)
    truncated = False
    if len(raw) > max_chars:
        raw = raw[:max_chars]
        truncated = True
    note = " [truncated]" if truncated else ""
    return (
        f"[untrusted_tool_output capability={capability}]{note}\n"
        f"{raw}\n"
        f"[/untrusted_tool_output]"
    )


def _trim_messages(messages: list[dict[str, Any]], max_chars: int = MAX_CONTEXT_CHARS) -> list[dict[str, Any]]:
    if not messages:
        return messages
    total = sum(len(str(m.get("content", ""))) for m in messages)
    if total <= max_chars or len(messages) <= 2:
        return messages
    head = messages[:2]  # system + original goal
    tail = messages[2:]
    while tail and sum(len(str(m.get("content", ""))) for m in head + tail) > max_chars:
        tail.pop(0)
    return head + tail


def run_goal(
    goal: str,
    router: Router,
    registry: HandRegistry,
    policy: Policy,
    request_policy: RequestPolicy,
    enabled_groups: list[str] | tuple[str, ...],
    system_prompt: str,
    *,
    lane: str = "coding",
    auth_fn: Callable[[str, dict, Policy], GateDecision] = authorize_capability,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": goal},
    ]
    schemas = registry.schemas_for(enabled_groups)
    tools_arg = schemas if schemas else None
    run_state: dict[str, Any] = {}
    start = clock()
    steps = 0

    while steps < policy.max_loop_steps:
        if (clock() - start) >= policy.request_deadline_s:
            return {"status": "budget_exceeded", "steps": steps, "text": "", "blocked": "deadline_exceeded"}

        steps += 1
        messages = _trim_messages(messages)
        res = router.ask(messages, lane=lane, request_policy=request_policy, tools=tools_arg)
        if not res.ok:
            return {"status": "error", "steps": steps, "text": "", "blocked": res.error_code or res.outcome}

        if not res.tool_calls:
            return {"status": "done", "steps": steps, "text": res.text, "blocked": None}

        for tc in res.tool_calls:
            fn_info = tc.get("function") or {}
            cap = fn_info.get("name", "")
            raw_args = fn_info.get("arguments", "{}")
            if not isinstance(cap, str) or not cap:
                return {"status": "blocked", "steps": steps, "text": "", "blocked": "invalid_tool_name"}
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            except json.JSONDecodeError:
                return {"status": "blocked", "steps": steps, "text": "", "blocked": "malformed_tool_args"}
            if not isinstance(args, dict):
                return {"status": "blocked", "steps": steps, "text": "", "blocked": "invalid_tool_args"}

            tool_res = registry.execute(
                cap,
                args,
                policy,
                auth_fn=auth_fn,
                enabled_groups=enabled_groups,
                run_state=run_state,
            )
            if not tool_res.get("ok"):
                return {
                    "status": "blocked",
                    "steps": steps,
                    "text": "",
                    "blocked": f"{cap}:{tool_res.get('status')}:{tool_res.get('error')}",
                }

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": str(tc.get("id") or tool_res.get("action_id", "")),
                    "content": _wrap_untrusted_tool_output(cap, tool_res, policy.max_tool_output_chars),
                }
            )

    return {"status": "budget_exceeded", "steps": steps, "text": "", "blocked": "max_loop_steps"}
