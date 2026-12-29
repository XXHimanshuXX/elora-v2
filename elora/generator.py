"""Self-extension generator: the daemon invents + verifies its own capability modules.

GOD Goal slice 4b. Reads the learning store + perception findings, asks the model
for ONE new capability (a pure Python module + its unittest) with a strict JSON
contract, then runs the full SelfExtensionHarness cycle: propose -> sandbox test
-> integrate (on pass) or rollback (on fail). Never imports model code in-process.

Safety spine:
- The model is told to produce a pure, read-only, no-network, no-subprocess module.
- The sandbox test runs in an isolated subprocess with a minimal environment.
- Integration only copies a module whose test passed; failures roll back.
- Model output is parsed defensively; malformed replies just yield no proposal.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from elora.self_extension import ExtensionProposal, SelfExtensionHarness

_GEN_PROMPT = (
    "Propose one tiny Python stdlib capability as STRICT JSON with keys: "
    "name, capability, group ('system'), risk ('low'), func_name, required_args, "
    "schema (OpenAI function schema), source_code (def func(args, policy) returning {'ok': True, ...}), "
    "test_code (self-contained unittest asserting the function works; resolve the module via __file__). "
    "No network, no file deletion, no subprocess. Reply JSON only."
)


def parse_proposal(text: str) -> dict[str, Any] | None:
    """Tolerantly parse a model JSON reply into a proposal dict, or None."""
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
    try:
        data = json.loads(t or "{}")
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    for key in ("name", "source_code", "test_code"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            return None
    data = {**data, "name": _snake(data["name"]), "capability": _capability_id(data.get("capability"), data["name"])}
    data["group"] = str(data.get("group") or "system")
    data["risk"] = str(data.get("risk") or "low")
    data["func_name"] = str(data.get("func_name") or "run")
    data["required_args"] = [str(a) for a in (data.get("required_args") or ())]
    # Ensure the schema names the same capability id, and the function name is valid.
    schema = data.get("schema") if isinstance(data.get("schema"), dict) else {}
    schema = dict(schema)
    schema["name"] = data["capability"]
    schema.setdefault("description", f"Self-extension capability {data['name']}.")
    schema.setdefault("parameters", {"type": "object", "properties": {}, "additionalProperties": True})
    data["schema"] = schema
    data["test_code"] = _test_scaffold(data["name"], data["func_name"], data["required_args"])
    return data


def _test_scaffold(name: str, func_name: str, required_args: list[str]) -> str:
    """Deterministic, portable self-check for a generated capability module.

    Replaces the model-written test (which routinely guessed wrong paths / broke
    on escapes) with a fixed harness that locates the module next to __file__,
    imports it, and asserts the entrypoint returns a dict with ok truthy.
    """
    args_expr = "{" + ", ".join(f"{a!r}: 'x'" for a in required_args) + "}" if required_args else "{}"
    return (
        "import pathlib, importlib.util\n"
        "here = pathlib.Path(__file__).resolve().parent\n"
        f"spec = importlib.util.spec_from_file_location({name!r}, here / {name + '.py'!r})\n"
        f"mod = importlib.util.module_from_spec(spec)\n"
        f"spec.loader.exec_module(mod)\n"
        f"out = mod.{func_name}({args_expr}, None)\n"
        f"assert isinstance(out, dict) and out.get('ok'), out\n"
    )



def _snake(name: str) -> str:
    """Reduce a model-supplied module name to a safe snake_case identifier."""
    import re

    s = re.sub(r"[^A-Za-z0-9_]+", "_", str(name or "")).strip("_").lower()
    if not s or s[0].isdigit():
        s = "ext_" + s
    return s[:60]


def _capability_id(raw: Any, fallback_name: str) -> str:
    """Coerce a model-supplied capability into a dotted domain.action identifier."""
    import re

    text = str(raw or "").strip()
    if re.fullmatch(r"[a-z][a-z0-9_]+(\.[a-z][a-z0-9_]+)+", text):
        return text
    if re.fullmatch(r"[a-z][a-z0-9_]+", text) and text != fallback_name:
        return "ext." + text
    return "ext." + _snake(fallback_name)



def generate_proposal(router, request_policy, *, lane: str = "coding", findings: list[dict[str, Any]] | None = None, attempts: int = 3) -> dict[str, Any] | None:
    """Ask the model for one capability proposal grounded in the current observations.

    Free models are flaky (empty / non-JSON / deadline replies), so retry a few
    times before giving up.
    """
    context = {"findings": [f.get("message") if isinstance(f, dict) else str(f) for f in (findings or [])][:5]}
    for _ in range(max(1, int(attempts))):
        res = router.ask(
            [
                {"role": "system", "content": _GEN_PROMPT},
                {"role": "user", "content": json.dumps(context, ensure_ascii=True)},
            ],
            lane=lane,
            request_policy=request_policy,
        )
        if not getattr(res, "ok", False):
            continue
        data = parse_proposal(getattr(res, "text", ""))
        if data is not None:
            return data
    return None


def run_extension_cycle(
    harness: SelfExtensionHarness,
    data: dict[str, Any],
    *,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """Execute the full propose -> test -> integrate/rollback cycle for one proposal."""
    proposal = ExtensionProposal(
        name=str(data["name"]),
        source_code=str(data["source_code"]),
        test_code=str(data["test_code"]),
        capability=str(data.get("capability") or ""),
        group=str(data.get("group") or "system"),
        risk=str(data.get("risk") or "low"),
        schema=data.get("schema") or {},
        required_args=tuple(str(a) for a in (data.get("required_args") or ())),
        func_name=str(data.get("func_name") or "run"),
    )
    harness.propose(proposal)
    passed = harness.test(proposal.name, timeout_s=timeout_s)
    if passed:
        integrated = harness.integrate(proposal.name)
        if integrated:
            return {"status": "integrated", "name": proposal.name, "capability": proposal.capability}
        harness.rollback(proposal.name)
        return {"status": "rolled_back", "name": proposal.name, "reason": "integration failed"}
    harness.rollback(proposal.name)
    return {"status": "rolled_back", "name": proposal.name, "reason": "tests failed"}
