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
MAX_TOOL_CALLS_PER_STEP = 8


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


_LEAKED_TOOL_MARKERS = (
    "<|tool_call",
    "</|tool_call",
    "<|tool_call_end",
    "<｜dsml｜",
    "</｜dsml｜",
    "<|dsml|",
    "</|dsml|",
)


def _looks_like_leaked_tool_syntax(text: Any) -> bool:
    """True when a model emitted raw tool-call markup instead of a real answer.

    Some free models hallucinate ``<|tool_call>`` blocks when no tools are bound.
    Treating that as a completed answer would record a false success.
    """
    low = str(text or "").lower()
    return any(marker in low for marker in _LEAKED_TOOL_MARKERS)


def _trim_messages(messages: list[dict[str, Any]], max_chars: int = MAX_CONTEXT_CHARS) -> list[dict[str, Any]]:
    """Trim oldest conversation groups without orphaning role='tool' messages."""
    if not messages:
        return messages
    total = sum(len(str(m.get("content", ""))) for m in messages)
    if total <= max_chars or len(messages) <= 2:
        return messages
    head = messages[:2]  # system + original goal
    tail = list(messages[2:])
    while tail and sum(len(str(m.get("content", ""))) for m in head + tail) > max_chars:
        tail.pop(0)
        while tail and tail[0].get("role") == "tool":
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
    trace: list[dict[str, Any]] = []
    start = clock()
    steps = 0

    while steps < policy.max_loop_steps:
        remaining = policy.request_deadline_s - (clock() - start)
        if remaining <= 0:
            return {"status": "budget_exceeded", "steps": steps, "text": "", "blocked": "deadline_exceeded", "trace": trace}

        steps += 1
        messages = _trim_messages(messages)
        res = router.ask(
            messages,
            lane=lane,
            request_policy=request_policy,
            tools=tools_arg,
            deadline_s=remaining,
        )
        if not res.ok:
            return {"status": "error", "steps": steps, "text": "", "blocked": res.error_code or res.outcome, "trace": trace}

        if not res.tool_calls:
            if _looks_like_leaked_tool_syntax(res.text):
                return {"status": "error", "steps": steps, "text": "", "blocked": "leaked_tool_syntax", "trace": trace}
            return {
                "status": "done",
                "steps": steps,
                "text": res.text,
                "blocked": None,
                "trace": trace,
                "provider": str(res.provider),
                "model": str(res.model),
                "latency_ms": int(res.latency_ms),
                "fallback_from": list(res.fallback_from),
            }

        if len(res.tool_calls) > MAX_TOOL_CALLS_PER_STEP:
            return {"status": "blocked", "steps": steps, "text": "", "blocked": "too_many_tool_calls", "trace": trace}

        # OpenAI-compatible protocol requires assistant tool_calls message BEFORE role='tool' messages.
        messages.append(
            {
                "role": "assistant",
                "content": res.text or None,
                "tool_calls": res.tool_calls,
            }
        )

        for tc in res.tool_calls:
            if (clock() - start) >= policy.request_deadline_s:
                return {"status": "budget_exceeded", "steps": steps, "text": "", "blocked": "deadline_exceeded", "trace": trace}
            fn_info = tc.get("function") if isinstance(tc, dict) else None
            if not isinstance(fn_info, dict):
                return {"status": "blocked", "steps": steps, "text": "", "blocked": "invalid_tool_call", "trace": trace}
            cap = fn_info.get("name", "")
            raw_args = fn_info.get("arguments", "{}")
            if not isinstance(cap, str) or not cap:
                return {"status": "blocked", "steps": steps, "text": "", "blocked": "invalid_tool_name", "trace": trace}
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            except json.JSONDecodeError:
                return {"status": "blocked", "steps": steps, "text": "", "blocked": "malformed_tool_args", "trace": trace}
            if not isinstance(args, dict):
                return {"status": "blocked", "steps": steps, "text": "", "blocked": "invalid_tool_args", "trace": trace}

            t0 = clock()
            tool_res = registry.execute(
                cap,
                args,
                policy,
                auth_fn=auth_fn,
                enabled_groups=enabled_groups,
                run_state=run_state,
            )
            elapsed_ms = max(0, int((clock() - t0) * 1000))
            trace.append({
                "capability": cap,
                "args": args,
                "ok": bool(tool_res.get("ok")),
                "status": str(tool_res.get("status") or ""),
                "elapsed_ms": elapsed_ms,
                "error": str(tool_res.get("error") or "")[:200],
            })
            if not tool_res.get("ok"):
                return {
                    "status": "blocked",
                    "steps": steps,
                    "text": "",
                    "blocked": f"{cap}:{tool_res.get('status')}:{tool_res.get('error')}",
                    "trace": trace,
                }

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": str(tc.get("id") or tool_res.get("action_id", "")),
                    "content": _wrap_untrusted_tool_output(cap, tool_res, policy.max_tool_output_chars),
                }
            )

    return {"status": "budget_exceeded", "steps": steps, "text": "", "blocked": "max_loop_steps", "trace": trace}
