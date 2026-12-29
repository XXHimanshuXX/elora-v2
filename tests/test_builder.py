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

    def test_package_creates_deterministic_zip_and_manifest(self) -> None:
        b = Builder(self.workspace)
        files = {
            "app.py": "def mul(a, b):\n    return a * b\n",
            "test_app.py": "import unittest\nfrom app import mul\n\nclass T(unittest.TestCase):\n    def test_mul(self):\n        self.assertEqual(mul(3, 4), 12)\n",
        }
        res = b.build(files, name="mult", timeout_s=20.0)
        self.assertTrue(res["ok"], res["output"])
        pkg1 = b.package(version="1.0.0")
        pkg2 = b.package(version="1.0.0")
        self.assertTrue(pkg1["ok"])
        self.assertEqual(pkg1["sha256"], pkg2["sha256"])  # deterministic archive
        self.assertTrue(Path(pkg1["archive"]).is_file())
        self.assertTrue(Path(pkg1["manifest"]).is_file())
        self.assertIn("app.py", pkg1["files"])
        self.assertNotIn("build_result.json", pkg1["files"])
        record = json.loads((b.project_dir / "build_result.json").read_text(encoding="utf-8"))
        self.assertEqual(record["package"]["version"], "1.0.0")

    def test_package_refuses_failing_build(self) -> None:
        b = Builder(self.workspace)
        bad = {
            "app.py": "def mul(a, b):\n    return a + b\n",
            "test_app.py": "import unittest\nfrom app import mul\n\nclass T(unittest.TestCase):\n    def test_mul(self):\n        self.assertEqual(mul(3, 4), 12)\n",
        }
        b.build(bad, name="badpkg", timeout_s=20.0)
        with self.assertRaises(BuildError):
            b.package(version="0.1.0")

    def test_deploy_smoke_tests_and_rollback(self) -> None:
        deploy_root = self.workspace / "deployed"
        b = Builder(self.workspace)
        v1 = {
            "app.py": "VERSION = 1\n",
            "test_app.py": "import unittest\nfrom app import VERSION\n\nclass T(unittest.TestCase):\n    def test_v(self):\n        self.assertEqual(VERSION, 1)\n",
        }
        self.assertTrue(b.build(v1, name="svc", timeout_s=20.0)["ok"])
        dep1 = b.deploy(deploy_root, version="1.0.0", timeout_s=20.0)
        self.assertTrue(dep1["ok"], dep1["test_output"])
        live = deploy_root / "svc"
        self.assertTrue((live / "deployment.json").is_file())
        self.assertIn("VERSION = 1", (live / "app.py").read_text(encoding="utf-8"))

        # Deploy v2
        v2 = {
            "app.py": "VERSION = 2\n",
            "test_app.py": "import unittest\nfrom app import VERSION\n\nclass T(unittest.TestCase):\n    def test_v(self):\n        self.assertEqual(VERSION, 2)\n",
        }
        self.assertTrue(b.build(v2, name="svc", timeout_s=20.0)["ok"])
        dep2 = b.deploy(deploy_root, version="2.0.0", timeout_s=20.0)
        self.assertTrue(dep2["ok"], dep2["test_output"])
        self.assertIn("VERSION = 2", (live / "app.py").read_text(encoding="utf-8"))
        self.assertTrue(bool(dep2["backup"]))

        # Manual rollback restores v1
        rb = Builder.rollback_deploy(deploy_root, "svc")
        self.assertTrue(rb["ok"])
        self.assertIn("VERSION = 1", (live / "app.py").read_text(encoding="utf-8"))

        # Tampered archive fails checksum verification
        pkg = b.package(version="2.0.1")
        Path(pkg["archive"]).write_bytes(b"corrupted")
        with self.assertRaises(BuildError):
            b.deploy(deploy_root, version="2.0.1", timeout_s=20.0)

        # Auto-rollback when post-deploy smoke test fails
        bad_v3 = {
            "app.py": "VERSION = 3\n",
            "test_app.py": "import unittest\nfrom app import VERSION\n\nclass T(unittest.TestCase):\n    def test_v(self):\n        self.assertEqual(VERSION, 999)\n",
        }
        b.write_files(bad_v3)
        # Pretend passing build metadata to force a failing post-deploy smoke test
        rec = json.loads((b.project_dir / "build_result.json").read_text(encoding="utf-8"))
        rec["ok"] = True
        (b.project_dir / "build_result.json").write_text(json.dumps(rec), encoding="utf-8")
        dep3 = b.deploy(deploy_root, version="3.0.0", timeout_s=20.0)
        self.assertFalse(dep3["ok"])
        self.assertTrue(dep3["rolled_back"])
        self.assertIn("VERSION = 1", (live / "app.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
