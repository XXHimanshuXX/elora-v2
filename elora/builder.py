"""End-to-end build pipeline: goal -> working files + verified tests (GOD Goal slice 6 / BUILD).

A build is a small project scaffold under an allowed root: one or more source
files, a test module, and a recorded result (tests passed or not). Nothing here
runs a shell; the test subprocess is a fixed ``python -m unittest`` command over
a validated directory. Generated-but-failing projects are kept so the failure is
auditable rather than erased.

Stdlib only. No network.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from elora.daemon import _atomic_write, _now

ALLOWED_SUFFIXES = (".py", ".md", ".txt", ".json", ".toml", ".cfg", ".ini")


class BuildError(ValueError):
    """A build request that is malformed or outside the allowed workspace."""


def _validate_name(name: str) -> str:
    clean = str(name or "").strip().lower()
    if not clean or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789_-" for c in clean):
        raise BuildError(f"invalid build name: {name!r}")
    return clean[:60]


class BuildResult(dict):
    """dict with attribute access for convenience."""

    def __getattr__(self, item: str) -> Any:
        try:
            return self[item]
        except KeyError as exc:
            raise AttributeError(item) from exc


class Builder:
    """Builds small projects and verifies them by running their tests."""

    def __init__(self, workspace: Path, *, name: str | None = None):
        self.workspace = Path(workspace)
        self.name = _validate_name(name) if name else None
        self.project_dir = self.workspace / (self.name or "build")

    def scaffold(self, name: str | None = None) -> Path:
        """Create the project directory (and packages) if needed."""
        if name is not None:
            self.name = _validate_name(name)
        if not self.name:
            raise BuildError("build name is required")
        self.project_dir = self.workspace / self.name
        self.project_dir.mkdir(parents=True, exist_ok=True)
        return self.project_dir

    def write_files(self, files: dict[str, str]) -> list[Path]:
        """Write project files (relative paths only, inside the project dir)."""
        if not files or not isinstance(files, dict):
            raise BuildError("write_files requires a non-empty mapping")
        written: list[Path] = []
        for rel, content in files.items():
            rel_text = str(rel)
            rel_path = Path(rel_text)
            # Windows treats "/x.py" as rooted (drive-relative), so check the raw text too.
            rooted = rel_path.is_absolute() or rel_text.startswith(("/", "\\")) or ":" in rel_text or rel_text.startswith("~")
            if not rel_text.strip() or rooted or ".." in rel_path.parts:
                raise BuildError(f"file path must be relative and inside the project: {rel!r}")
            if rel_path.suffix not in ALLOWED_SUFFIXES:
                raise BuildError(f"file type not allowed: {rel!r}")
            if not isinstance(content, str):
                raise BuildError(f"file content must be text: {rel!r}")
            target = (self.project_dir / rel_path).resolve()
            if not str(target).lower().startswith(str(self.project_dir.resolve()).lower()):
                raise BuildError(f"file path escapes the project: {rel!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            written.append(target)
        return written

    def run_tests(self, *, timeout_s: float = 30.0) -> dict[str, Any]:
        """Run the project's unittest suite in a subprocess. Returns ok + output."""
        import unittest

        if not self.project_dir.is_dir():
            raise BuildError("nothing has been built yet — call scaffold first")
        env = {"PYTHONPATH": str(self.project_dir), "PYTHONDONTWRITEBYTECODE": "1"}
        for key in ("PATH", "SystemRoot", "TEMP", "TMP", "windir", "COMSPEC"):
            if key in os.environ:
                env[key] = os.environ[key]
        creationflags = 0x08000000 if sys.platform == "win32" else 0
        out_path = self.project_dir / ".elora_test_out.tmp"
        err_path = self.project_dir / ".elora_test_err.tmp"
        try:
            with out_path.open("w", encoding="utf-8") as fout, err_path.open("w", encoding="utf-8") as ferr:
                proc = subprocess.run(
                    [sys.executable, "-B", "-m", "unittest", "discover", "-s", str(self.project_dir), "-p", "test_*.py", "-v"],
                    stdout=fout,
                    stderr=ferr,
                    timeout=timeout_s,
                    env=env,
                    cwd=str(self.project_dir),
                    creationflags=creationflags,
                )
            stdout = out_path.read_text(encoding="utf-8", errors="replace")
            stderr = err_path.read_text(encoding="utf-8", errors="replace")
            return {"ok": proc.returncode == 0, "returncode": proc.returncode, "output": (stdout + stderr)[:4000]}
        except subprocess.TimeoutExpired:
            return {"ok": False, "returncode": -1, "output": f"timeout after {timeout_s}s"}
        finally:
            for p in (out_path, err_path):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass

    def build(self, files: dict[str, str] | None = None, *, name: str | None = None, timeout_s: float = 30.0) -> BuildResult:
        """Scaffold, write files, run tests, and record the result in the project."""
        if name is not None:
            self.scaffold(name)
        elif not self.project_dir.is_dir():
            self.scaffold()
        if files:
            self.write_files(files)
        result = self.run_tests(timeout_s=timeout_s)
        record = {
            "name": self.name,
            "ts": _now(),
            "ok": result["ok"],
            "returncode": result["returncode"],
            "files": sorted(str(p.relative_to(self.project_dir)) for p in self.project_dir.rglob("*") if p.is_file()),
            "output": result["output"][:2000],
        }
        _atomic_write(self.project_dir / "build_result.json", record)
        return BuildResult(record)

    def read_files(self) -> dict[str, str]:
        """Return the project's current text files keyed by relative path."""
        out: dict[str, str] = {}
        for p in sorted(self.project_dir.rglob("*")):
            if p.is_file() and p.suffix in ALLOWED_SUFFIXES and p.name != "build_result.json":
                try:
                    out[str(p.relative_to(self.project_dir))] = p.read_text(encoding="utf-8")
                except OSError:
                    continue
        return out

    def build_with_debug(
        self,
        files: dict[str, str],
        *,
        revise_fn: Any,
        name: str | None = None,
        max_rounds: int = 3,
        timeout_s: float = 30.0,
    ) -> BuildResult:
        """Build, and when tests fail ask ``revise_fn(files, output, attempt)`` for a fix.

        ``revise_fn`` receives the current files and the failure output and
        returns a new ``{path: content}`` mapping (or None/{} to stop). Bounded by
        ``max_rounds``; every attempt is recorded in ``attempts``.
        """
        result = self.build(files, name=name, timeout_s=timeout_s)
        attempts = [{"round": 0, "ok": result["ok"], "returncode": result["returncode"], "output": result["output"][:1500]}]
        rounds = 0
        while not result["ok"] and rounds < max(0, int(max_rounds)):
            rounds += 1
            current = self.read_files()
            try:
                revised = revise_fn(current, result["output"], rounds)
            except Exception as exc:  # noqa: BLE001 - a failed revision must not lose the build
                attempts.append({"round": rounds, "ok": False, "error": f"{type(exc).__name__}: {exc}"})
                break
            if not revised or not isinstance(revised, dict):
                break
            try:
                self.write_files({str(k): str(v) for k, v in revised.items()})
            except BuildError as exc:
                attempts.append({"round": rounds, "ok": False, "error": f"invalid revision: {exc}"})
                continue
            result = self.build(timeout_s=timeout_s)
            attempts.append({"round": rounds, "ok": result["ok"], "returncode": result["returncode"], "output": result["output"][:1500]})
        record = dict(result)
        record["attempts"] = attempts
        record["rounds"] = rounds
        _atomic_write(self.project_dir / "build_result.json", record)
        return BuildResult(record)
