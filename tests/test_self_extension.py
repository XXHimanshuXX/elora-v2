"""Tests for the self-extension harness: propose -> test -> integrate -> rollback (GOD Goal slice 4)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from elora.self_extension import ExtensionProposal, SelfExtensionHarness


class SelfExtensionHarnessTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.candidates = self.root / "tmp" / "candidates"
        self.hands = self.root / "elora" / "hands"
        self.harness = SelfExtensionHarness(self.root, candidates_dir=self.candidates, hands_dir=self.hands)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_propose_writes_files_and_registers(self) -> None:
        prop = ExtensionProposal(
            name="test_hand",
            source_code="def run(args):\n    return {'ok': True}\n",
            test_code="assert True\n",
            capability="test.run",
            group="test",
        )
        self.harness.propose(prop)
        self.assertTrue((self.candidates / "test_hand.py").is_file())
        self.assertTrue((self.candidates / "test_hand_test.py").is_file())
        listed = self.harness.list_proposals()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["name"], "test_hand")
        self.assertEqual(listed[0]["status"], "proposed")

    def test_test_passes_and_updates_status(self) -> None:
        prop = ExtensionProposal(
            name="pass_hand",
            source_code="def run(args):\n    return {'ok': True}\n",
            test_code="assert True, 'should pass'\n",
        )
        self.harness.propose(prop)
        ok = self.harness.test("pass_hand")
        self.assertTrue(ok)
        self.assertEqual(self.harness.get_proposal("pass_hand").status, "passed")

    def test_test_fails_and_updates_status(self) -> None:
        prop = ExtensionProposal(
            name="fail_hand",
            source_code="def run(args):\n    return {'ok': True}\n",
            test_code="assert False, 'intentional failure'\n",
        )
        self.harness.propose(prop)
        ok = self.harness.test("fail_hand")
        self.assertFalse(ok)
        self.assertEqual(self.harness.get_proposal("fail_hand").status, "failed")
        self.assertIn("intentional failure", self.harness.get_proposal("fail_hand").error)

    def test_integrate_copies_passed_proposal(self) -> None:
        prop = ExtensionProposal(
            name="good_hand",
            source_code="def run(args):\n    return {'ok': True}\n",
            test_code="assert True\n",
        )
        self.harness.propose(prop)
        self.harness.test("good_hand")
        ok = self.harness.integrate("good_hand")
        self.assertTrue(ok)
        self.assertTrue((self.hands / "good_hand.py").is_file())
        self.assertEqual(self.harness.get_proposal("good_hand").status, "integrated")

    def test_integrate_rejects_untested_proposal(self) -> None:
        prop = ExtensionProposal(name="untested", source_code="x", test_code="y")
        self.harness.propose(prop)
        ok = self.harness.integrate("untested")
        self.assertFalse(ok)
        self.assertFalse((self.hands / "untested.py").exists())

    def test_rollback_removes_candidate_files(self) -> None:
        prop = ExtensionProposal(
            name="bad_hand",
            source_code="def run(args):\n    return {'ok': True}\n",
            test_code="assert False\n",
        )
        self.harness.propose(prop)
        self.harness.test("bad_hand")
        ok = self.harness.rollback("bad_hand")
        self.assertTrue(ok)
        self.assertFalse((self.candidates / "bad_hand.py").exists())
        self.assertFalse((self.candidates / "bad_hand_test.py").exists())
        self.assertEqual(self.harness.get_proposal("bad_hand").status, "rolled_back")

    def test_audit_log_written(self) -> None:
        prop = ExtensionProposal(name="audit_hand", source_code="x", test_code="assert True\n")
        self.harness.propose(prop)
        self.harness.test("audit_hand")
        self.assertTrue((self.candidates / "audit.jsonl").is_file())
        lines = (self.candidates / "audit.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertGreater(len(lines), 0)
        import json

        first = json.loads(lines[0])
        self.assertEqual(first["action"], "propose")
        self.assertEqual(first["name"], "audit_hand")

    def test_timeout_kills_long_test(self) -> None:
        # Use a very short sleep to avoid hanging on Windows subprocess cleanup.
        # The timeout mechanism is tested; we just use 0.5s sleep + 0.2s timeout.
        prop = ExtensionProposal(
            name="slow_hand",
            source_code="def run(args):\n    return {}\n",
            test_code="import time; time.sleep(0.5)\n",
        )
        self.harness.propose(prop)
        ok = self.harness.test("slow_hand", timeout_s=0.2)
        self.assertFalse(ok)
        self.assertIn("timeout", self.harness.get_proposal("slow_hand").error)

    def test_unknown_proposal_raises(self) -> None:
        with self.assertRaises(ValueError):
            self.harness.test("nonexistent")
        with self.assertRaises(ValueError):
            self.harness.integrate("nonexistent")
        with self.assertRaises(ValueError):
            self.harness.rollback("nonexistent")

    def test_proposals_persist_across_harness_instances(self) -> None:
        """CLI calls are separate processes: state must survive a fresh harness."""
        prop = ExtensionProposal(
            name="persist_hand",
            source_code="def run(args):\n    return {'ok': True}\n",
            test_code="assert True\n",
        )
        self.harness.propose(prop)
        self.harness.test("persist_hand")

        # New instance simulates a separate CLI process.
        reloaded = SelfExtensionHarness(self.root, candidates_dir=self.candidates, hands_dir=self.hands)
        listed = reloaded.list_proposals()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["name"], "persist_hand")
        self.assertEqual(listed[0]["status"], "passed")
        ok = reloaded.integrate("persist_hand")
        self.assertTrue(ok)
        self.assertTrue((self.hands / "persist_hand.py").is_file())


if __name__ == "__main__":
    unittest.main()
