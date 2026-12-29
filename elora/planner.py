"""Goal planner and deterministic rubric judge gate (GOD Goal — THINK + Eval Gate).

Provides two lightweight, stdlib-only primitives used by the daemon and agent
chat loop:
- ``decompose_goal(title)``: breaks a goal into a short, checkable step list.
- ``judge_result(title, result, trace=...)``: scores an execution 0-10 on a
  4-axis rubric (execution, cleanliness, tool evidence, completeness) so weak
  or hallucinated answers are blocked instead of rubber-stamped ``done``.
"""

from __future__ import annotations

import re
from typing import Any

from elora.loop import _looks_like_leaked_tool_syntax

_EVIDENCE_HINTS = re.compile(
    r"\b("
    r"check|observe|inspect|measure|verify|confirm|scan|audit|read|open|list|find|search|"
    r"run|execute|test|build|deploy|fetch|request|call|ram|memory|disk|drive|port|process|"
    r"cpu|file|folder|directory|command|shell|python|script|window|screen|screenshot"
    r")\b",
    re.IGNORECASE,
)

_SLOP_REFUSAL_HINTS = (
    "as an ai language model",
    "i don't have access to tools",
    "i do not have access to tools",
    "koi tool hi nahi hai",
    "i cannot access your computer",
    "i can't access your system",
    "placeholder",
    "[insert ",
)

_EXACT_REPLY_HINT = re.compile(r"\breply with exactly\b|\brespond with only\b", re.IGNORECASE)


def decompose_goal(title: str, *, max_steps: int = 5) -> list[str]:
    """Break a goal string into 2-5 concise, verifiable steps (deterministic)."""
    clean = " ".join(str(title or "").split()).strip()
    if not clean:
        return []
    # Respect explicit multi-part phrasing ("first ... then ...", semicolons, bullets)
    parts = [
        p.strip(" .;-")
        for p in re.split(r"(?:\s+\bthen\b\s+|;\s*|\n+)", clean, flags=re.IGNORECASE)
        if p.strip(" .;-")
    ]
    if len(parts) >= 2:
        steps = parts[: max(2, int(max_steps))]
        if not re.search(r"\b(report|verify|summarize|confirm)\b", steps[-1], re.IGNORECASE):
            if len(steps) < max_steps:
                steps.append("Verify the result against real tool output and summarize concisely.")
        return steps
    needs_tools = bool(_EVIDENCE_HINTS.search(clean))
    if needs_tools:
        return [
            f"Execute the required tool call(s) to gather real evidence for: {clean[:140]}",
            "Verify the returned output contains no errors or missing data.",
            "Report the concrete measured result concisely without speculation.",
        ][:max_steps]
    return [
        f"Address the request directly: {clean[:140]}",
        "Check that the answer is complete, concise, and free of filler or leaked markup.",
    ][:max_steps]


def judge_result(
    goal_title: str,
    result: dict[str, Any],
    *,
    trace: list[dict[str, Any]] | None = None,
    min_score: float = 5.0,
) -> dict[str, Any]:
    """Score a goal/agent execution 0-10 and gate fake or ungrounded completions.

    Dimensions:
      - execution (0-3): status done + non-empty reply
      - cleanliness (0-2): no leaked tool syntax or generic refusal/slop
      - tool_evidence (0-3): live/action goals must have >=1 passing tool call
      - completeness (0-2): substantive answer (or valid exact-reply match)
    """
    status = str(result.get("status") or result.get("outcome") or "").lower()
    text = str(result.get("text") or result.get("summary") or "").strip()
    low = text.lower()
    calls = list(trace if trace is not None else (result.get("tool_calls") or result.get("trace") or []))
    ok_calls = [c for c in calls if isinstance(c, dict) and c.get("ok")]
    failed_calls = [c for c in calls if isinstance(c, dict) and not c.get("ok")]
    reasons: list[str] = []

    # 1. Execution (0-3)
    if status in ("done", "ok", "success") and text:
        execution = 3.0
    elif status in ("done", "ok", "success"):
        execution = 1.0
        reasons.append("empty reply despite done status")
    else:
        execution = 0.0
        reasons.append(f"non-success status: {status or 'unknown'}")

    # 2. Cleanliness / No leaked markup or slop (0-2)
    cleanliness = 2.0
    if _looks_like_leaked_tool_syntax(text):
        cleanliness = 0.0
        reasons.append("leaked raw tool-call markup")
    elif any(marker in low for marker in _SLOP_REFUSAL_HINTS):
        cleanliness = 0.5
        reasons.append("generic AI refusal or placeholder filler")

    # 3. Tool evidence (0-3)
    needs_evidence = bool(_EVIDENCE_HINTS.search(str(goal_title or ""))) and not bool(
        _EXACT_REPLY_HINT.search(str(goal_title or ""))
    )
    if needs_evidence:
        if ok_calls:
            tool_evidence = 3.0 if not failed_calls else 2.0
            if failed_calls:
                reasons.append(f"{len(failed_calls)} tool call(s) failed")
        else:
            tool_evidence = 0.0
            reasons.append("goal requested live/tool verification but 0 tools succeeded")
    else:
        tool_evidence = 3.0 if ok_calls else 2.5

    # 4. Completeness (0-2)
    is_exact = bool(_EXACT_REPLY_HINT.search(str(goal_title or "")))
    if not text:
        completeness = 0.0
    elif is_exact:
        completeness = 2.0
    elif len(text) >= 40:
        completeness = 2.0
    elif len(text) >= 12:
        completeness = 1.5
    else:
        completeness = 0.5
        reasons.append("reply is very short / possibly incomplete")

    score = round(execution + cleanliness + tool_evidence + completeness, 1)
    # Hard fail on leaked tool syntax regardless of total
    passed = score >= float(min_score) and cleanliness > 0.0 and execution >= 3.0
    return {
        "score": score,
        "max_score": 10.0,
        "passed": passed,
        "min_score": float(min_score),
        "dimensions": {
            "execution": execution,
            "cleanliness": cleanliness,
            "tool_evidence": tool_evidence,
            "completeness": completeness,
        },
        "tool_calls_ok": len(ok_calls),
        "tool_calls_failed": len(failed_calls),
        "reasons": reasons,
    }
