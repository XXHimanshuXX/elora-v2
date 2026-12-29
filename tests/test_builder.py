"""Tests for the build pipeline: scaffold -> write -> test -> record (GOD Goal slice 6)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from elora.builder import BuildError, Builder


class BuilderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_build_passing_project(self) -> None:
        b = Builder(self.workspace)
        files = {
            "app.py": "def add(a, b):\n    return a + b\n",
            "test_app.py": "import unittest\nfrom app import add\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n\nif __name__ == '__main__':\n    unittest.main()\n",
        }
        result = b.build(files, name="adder", timeout_s=20.0)
        self.assertTrue(result["ok"], result["output"])
        self.assertTrue((b.project_dir / "app.py").is_file())
        self.assertTrue((b.project_dir / "build_result.json").is_file())
        record = json.loads((b.project_dir / "build_result.json").read_text(encoding="utf-8"))
        self.assertTrue(record["ok"])
        self.assertIn("app.py", record["files"])

    def test_build_failing_project_is_recorded_not_hidden(self) -> None:
        b = Builder(self.workspace)
        files = {
            "app.py": "def add(a, b):\n    return a - b\n",
            "test_app.py": "import unittest\nfrom app import add\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n",
        }
        result = b.build(files, name="broken", timeout_s=20.0)
        self.assertFalse(result["ok"])
        self.assertTrue((b.project_dir / "build_result.json").is_file())
        self.assertTrue((b.project_dir / "app.py").is_file())  # kept for audit

    def test_rejects_path_traversal_and_bad_types(self) -> None:
        b = Builder(self.workspace)
        with self.assertRaises(BuildError):
            b.write_files({"../evil.py": "x"})
        with self.assertRaises(BuildError):
            b.write_files({"/abs.py": "x"})
        with self.assertRaises(BuildError):
            b.write_files({"run.exe": "x"})
        with self.assertRaises(BuildError):
            b.write_files({"app.py": 123})

    def test_rejects_invalid_project_name(self) -> None:
        with self.assertRaises(BuildError):
            Builder(self.workspace).build({"app.py": "x"}, name="Bad Name!")
        with self.assertRaises(BuildError):
            Builder(self.workspace).scaffold("")

    def test_run_tests_without_project_raises(self) -> None:
        with self.assertRaises(BuildError):
            Builder(self.workspace).run_tests()

    def test_build_rejects_empty_files(self) -> None:
        with self.assertRaises(BuildError):
            Builder(self.workspace).write_files({})

    def test_subpackage_files_allowed(self) -> None:
        b = Builder(self.workspace)
        files = {
            "pkg/__init__.py": "",
            "pkg/mod.py": "def one():\n    return 1\n",
            "test_pkg.py": "import unittest\nfrom pkg.mod import one\n\nclass T(unittest.TestCase):\n    def test_one(self):\n        self.assertEqual(one(), 1)\n",
        }
        result = b.build(files, name="subpkg", timeout_s=20.0)
        self.assertTrue(result["ok"], result["output"])

    def test_build_with_debug_fixes_failing_project(self) -> None:
        b = Builder(self.workspace)
        bad = {
            "app.py": "def add(a, b):\n    return a - b\n",
            "test_app.py": "import unittest\nfrom app import add\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n",
        }
        calls = []

        def revise(files, output, attempt):
            calls.append(attempt)
            return {"app.py": "def add(a, b):\n    return a + b\n"}

        result = b.build_with_debug(bad, revise_fn=revise, name="fixme", max_rounds=3, timeout_s=20.0)
        self.assertTrue(result["ok"], result["output"])
        self.assertEqual(calls, [1])
        self.assertEqual(result["rounds"], 1)
        self.assertEqual(len(result["attempts"]), 2)
        self.assertTrue(result["attempts"][0]["ok"] is False)
        self.assertTrue(result["attempts"][1]["ok"] is True)

    def test_build_with_debug_gives_up_after_max_rounds(self) -> None:
        b = Builder(self.workspace)
        bad = {"app.py": "x", "test_app.py": "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.fail('always')\n"}
        result = b.build_with_debug(bad, revise_fn=lambda f, o, a: None, name="stubborn", max_rounds=3, timeout_s=20.0)
        self.assertFalse(result["ok"])
        self.assertEqual(result["rounds"], 1)  # revise returned None -> loop stops
        self.assertFalse(result["attempts"][-1]["ok"])

    def test_build_with_debug_revise_exception_is_captured(self) -> None:
        b = Builder(self.workspace)
        bad = {"app.py": "x", "test_app.py": "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.fail('always')\n"}

        def boom(files, output, attempt):
            raise RuntimeError("model down")

        result = b.build_with_debug(bad, revise_fn=boom, name="explode", max_rounds=3, timeout_s=20.0)
        self.assertFalse(result["ok"])
        self.assertIn("model down", result["attempts"][-1]["error"])


if __name__ == "__main__":
    unittest.main()
