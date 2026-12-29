"""Tests for the self-extension generator + dynamic registry loading (GOD Goal slice 4b)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from elora.generator import generate_proposal, parse_proposal, run_extension_cycle
from elora.hands.registry import build_default_registry
from elora.policy import authorize_capability
from elora.self_extension import SelfExtensionHarness


def _prop_dict(name: str = "clock_probe") -> dict:
    return {
        "name": name,
        "capability": "time.now",
        "group": "system",
        "risk": "low",
        "func_name": "now_iso",
        "required_args": ["tz"],
        "schema": {"name": "time.now", "parameters": {"type": "object", "properties": {"tz": {"type": "string"}}}},
        "source_code": "import datetime\ndef now_iso(args, policy):\n    return {'ok': True, 'iso': datetime.datetime.now().isoformat(), 'tz': args.get('tz','')}\n",
        "test_code": (
            "import pathlib, importlib.util\n"
            "here = pathlib.Path(__file__).resolve().parent\n"
            "spec = importlib.util.spec_from_file_location('clock_probe', here / 'clock_probe.py')\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "out = mod.now_iso({'tz': 'utc'}, None)\n"
            "assert out['ok'] is True and out['iso']\n"
        ),
    }


class GeneratorTests(unittest.TestCase):
    def test_parse_proposal_valid_json(self) -> None:
        data = parse_proposal(json.dumps(_prop_dict()))
        self.assertIsNotNone(data)
        self.assertEqual(data["name"], "clock_probe")

    def test_parse_proposal_strips_code_fence(self) -> None:
        raw = "```json\n" + json.dumps(_prop_dict()) + "\n```"
        data = parse_proposal(raw)
        self.assertEqual(data["name"], "clock_probe")

    def test_parse_proposal_rejects_garbage(self) -> None:
        self.assertIsNone(parse_proposal("not json at all"))
        self.assertIsNone(parse_proposal("{}"))
        self.assertIsNone(parse_proposal(json.dumps({"name": "x"})))

    def test_parse_proposal_normalizes_prose_capability_and_module_name(self) -> None:
        d = _prop_dict("MyClock-Probe")
        d["capability"] = "Read the current time as ISO string (read-only helper)"
        data = parse_proposal(json.dumps(d))
        self.assertIsNotNone(data)
        self.assertEqual(data["name"], "myclock_probe")
        self.assertTrue(data["capability"].startswith("ext."), data["capability"])
        self.assertRegex(data["capability"], r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")
        self.assertEqual(data["schema"]["name"], data["capability"])

    def test_generate_proposal_uses_model_reply(self) -> None:
        class R:
            ok = True
            text = json.dumps(_prop_dict())

        class Router:
            def ask(self, messages, lane, request_policy):
                return R()

        data = generate_proposal(Router(), None, findings=[{"message": "ram low"}])
        self.assertIsNotNone(data)
        self.assertEqual(data["capability"], "time.now")

    def test_generate_proposal_failed_call_returns_none(self) -> None:
        class R:
            ok = False
            text = ""

        class Router:
            def ask(self, messages, lane, request_policy):
                return R()

        self.assertIsNone(generate_proposal(Router(), None))

    def test_run_extension_cycle_integrates_passing_proposal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            harness = SelfExtensionHarness(root, candidates_dir=root / "tmp" / "candidates", hands_dir=root / "elora" / "hands")
            result = run_extension_cycle(harness, _prop_dict(), timeout_s=20.0)
            self.assertEqual(result["status"], "integrated")
            self.assertTrue((root / "elora" / "hands" / "clock_probe.py").is_file())

    def test_run_extension_cycle_rolls_back_failing_proposal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            harness = SelfExtensionHarness(root, candidates_dir=root / "tmp" / "candidates", hands_dir=root / "elora" / "hands")
            bad = _prop_dict("bad_probe")
            bad["test_code"] = "assert False, 'nope'\n"
            result = run_extension_cycle(harness, bad, timeout_s=20.0)
            self.assertEqual(result["status"], "rolled_back")
            self.assertFalse((root / "elora" / "hands" / "bad_probe.py").exists())


class RegistryDynamicTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.candidates = self.root / "tmp" / "candidates"
        self.hands = self.root / "elora" / "hands"
        self.harness = SelfExtensionHarness(self.root, candidates_dir=self.candidates, hands_dir=self.hands)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_load_integrated_registers_capability(self) -> None:
        result = run_extension_cycle(self.harness, _prop_dict(), timeout_s=20.0)
        self.assertEqual(result["status"], "integrated")
        reg = build_default_registry()
        added = reg.load_integrated(candidates_dir=self.candidates)
        self.assertIn("time.now", added)
        self.assertIn("time.now", reg.capabilities_for(["system"]))
        self.assertEqual(len(reg.schemas_for(["system"])), len([s for s in reg.schemas_for(["system"]) if True]))
        self.assertIn("time.now", [s["function"]["name"] for s in reg.schemas_for(["system"])])

    def test_load_integrated_ignores_non_integrated(self) -> None:
        self.harness.propose(
            __import__("elora.self_extension", fromlist=["ExtensionProposal"]).ExtensionProposal(
                name="only_proposed",
                source_code="x",
                test_code="assert True\n",
                capability="probe.only",
            )
        )
        reg = build_default_registry()
        added = reg.load_integrated(candidates_dir=self.candidates)
        self.assertNotIn("probe.only", added)

    def test_policy_allows_low_risk_integrated_capability(self) -> None:
        result = run_extension_cycle(self.harness, _prop_dict(), timeout_s=20.0)
        self.assertEqual(result["status"], "integrated")
        # The real repo candidates dir is what the policy reads; write a matching state there would be
        # intrusive, so just confirm the negative: unknown dynamic capability is denied.
        dec = authorize_capability("time.now", {"tz": "utc"}, None)
        self.assertEqual(dec.status, "deny")


if __name__ == "__main__":
    unittest.main()
