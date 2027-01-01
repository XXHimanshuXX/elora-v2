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
    event_hook: Callable[[dict[str, Any]], None] | None = None,
    halt_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    def _emit_stage(stage: str, **fields: Any) -> None:
        if event_hook is None:
            return
        try:
            event_hook({"stage": stage, **fields})
        except Exception:
            pass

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
    _emit_stage("intent", lane=lane, goal_preview=str(goal or "")[:160], tools_count=len(schemas))

    while steps < policy.max_loop_steps:
        if halt_check is not None and halt_check():
            _emit_stage("judge", ok=False, status="halted", steps=steps, duration_ms=max(0, int((clock() - start) * 1000)))
            return {"status": "halted", "steps": steps, "text": "", "blocked": "halted_by_owner", "trace": trace}

        remaining = policy.request_deadline_s - (clock() - start)
        if remaining <= 0:
            _emit_stage("judge", ok=False, status="budget_exceeded", steps=steps, duration_ms=max(0, int((clock() - start) * 1000)))
            return {"status": "budget_exceeded", "steps": steps, "text": "", "blocked": "deadline_exceeded", "trace": trace}

        steps += 1
        messages = _trim_messages(messages)
        _emit_stage("plan", step=steps, lane=lane)
        plan_t0 = clock()
        res = router.ask(
            messages,
            lane=lane,
            request_policy=request_policy,
            tools=tools_arg,
            deadline_s=remaining,
        )
        plan_ms = max(0, int((clock() - plan_t0) * 1000))
        if not res.ok:
            _emit_stage(
                "judge",
                ok=False,
                status="error",
                steps=steps,
                duration_ms=plan_ms,
                error=str(res.error_code or res.outcome)[:120],
            )
            return {"status": "error", "steps": steps, "text": "", "blocked": res.error_code or res.outcome, "trace": trace}

        if not res.tool_calls:
            if _looks_like_leaked_tool_syntax(res.text):
                _emit_stage("judge", ok=False, status="error", steps=steps, duration_ms=plan_ms, error="leaked_tool_syntax")
                return {"status": "error", "steps": steps, "text": "", "blocked": "leaked_tool_syntax", "trace": trace}
            _emit_stage(
                "judge",
                ok=True,
                status="done",
                steps=steps,
                duration_ms=max(0, int((clock() - start) * 1000)),
                provider=str(res.provider),
                model=str(res.model),
            )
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
            _emit_stage("judge", ok=False, status="blocked", steps=steps, error="too_many_tool_calls")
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
            if halt_check is not None and halt_check():
                _emit_stage("judge", ok=False, status="halted", steps=steps, duration_ms=max(0, int((clock() - start) * 1000)))
                return {"status": "halted", "steps": steps, "text": "", "blocked": "halted_by_owner", "trace": trace}
            if (clock() - start) >= policy.request_deadline_s:
                _emit_stage("judge", ok=False, status="budget_exceeded", steps=steps, duration_ms=max(0, int((clock() - start) * 1000)))
                return {"status": "budget_exceeded", "steps": steps, "text": "", "blocked": "deadline_exceeded", "trace": trace}
            fn_info = tc.get("function") if isinstance(tc, dict) else None
            if not isinstance(fn_info, dict):
                _emit_stage("validate", ok=False, tool="", error="invalid_tool_call")
                return {"status": "blocked", "steps": steps, "text": "", "blocked": "invalid_tool_call", "trace": trace}
            cap = fn_info.get("name", "")
            raw_args = fn_info.get("arguments", "{}")
            if not isinstance(cap, str) or not cap:
                _emit_stage("validate", ok=False, tool="", error="invalid_tool_name")
                return {"status": "blocked", "steps": steps, "text": "", "blocked": "invalid_tool_name", "trace": trace}
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            except json.JSONDecodeError:
                _emit_stage("validate", ok=False, tool=cap, error="malformed_tool_args")
                return {"status": "blocked", "steps": steps, "text": "", "blocked": "malformed_tool_args", "trace": trace}
            if not isinstance(args, dict):
                _emit_stage("validate", ok=False, tool=cap, error="invalid_tool_args")
                return {"status": "blocked", "steps": steps, "text": "", "blocked": "invalid_tool_args", "trace": trace}

            _emit_stage("validate", ok=True, step=steps, tool=cap)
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
            rec = {
                "capability": cap,
                "args": args,
                "ok": bool(tool_res.get("ok")),
                "status": str(tool_res.get("status") or ""),
                "elapsed_ms": elapsed_ms,
                "error": str(tool_res.get("error") or "")[:200],
            }
            trace.append(rec)
            _emit_stage(
                "execute",
                step=steps,
                tool=cap,
                ok=bool(rec["ok"]),
                duration_ms=elapsed_ms,
                status=rec["status"],
                error=rec["error"],
                record=rec,
            )
            if not tool_res.get("ok"):
                _emit_stage("verify", step=steps, tool=cap, ok=False, duration_ms=elapsed_ms, status=rec["status"])
                _emit_stage("judge", ok=False, status="blocked", steps=steps, tool=cap, duration_ms=elapsed_ms)
                return {
                    "status": "blocked",
                    "steps": steps,
                    "text": "",
                    "blocked": f"{cap}:{tool_res.get('status')}:{tool_res.get('error')}",
                    "trace": trace,
                }

            _emit_stage("verify", step=steps, tool=cap, ok=True, duration_ms=elapsed_ms, status=rec["status"])
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": str(tc.get("id") or tool_res.get("action_id", "")),
                    "content": _wrap_untrusted_tool_output(cap, tool_res, policy.max_tool_output_chars),
                }
            )

    _emit_stage("judge", ok=False, status="budget_exceeded", steps=steps, duration_ms=max(0, int((clock() - start) * 1000)))
    return {"status": "budget_exceeded", "steps": steps, "text": "", "blocked": "max_loop_steps", "trace": trace}
