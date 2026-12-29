"""End-to-end build pipeline: goal -> working files + verified tests (GOD Goal slice 6 / BUILD).

A build is a small project scaffold under an allowed root: one or more source
files, a test module, and a recorded result (tests passed or not). Nothing here
runs a shell; the test subprocess is a fixed ``python -m unittest`` command over
a validated directory. Generated-but-failing projects are kept so the failure is
auditable rather than erased.

Stdlib only. No network.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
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


def _validate_version(version: str) -> str:
    clean = str(version or "").strip()
    if not clean or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-" for c in clean):
        raise BuildError(f"invalid version: {version!r}")
    return clean[:40]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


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

    def _collect_package_files(self) -> list[Path]:
        if not self.project_dir.is_dir():
            raise BuildError("nothing has been built yet — call scaffold/build first")
        out: list[Path] = []
        for p in sorted(self.project_dir.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(self.project_dir)
            if any(part in ("dist", "__pycache__", ".backups") for part in rel.parts):
                continue
            if p.name == "build_result.json" or p.suffix in (".pyc", ".tmp"):
                continue
            if p.suffix in ALLOWED_SUFFIXES:
                out.append(p)
        return out

    def _latest_build_record(self) -> dict[str, Any]:
        meta = self.project_dir / "build_result.json"
        if not meta.is_file():
            raise BuildError("no build_result.json — run build() and pass tests before packaging")
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise BuildError(f"corrupt build_result.json: {exc}") from exc
        if not isinstance(data, dict):
            raise BuildError("corrupt build_result.json: expected object")
        return data

    def package(self, *, out_dir: Path | None = None, version: str = "0.1.0", require_passing: bool = True) -> BuildResult:
        """Package a passing build into a deterministic zip archive + SHA-256 manifest."""
        ver = _validate_version(version)
        if not self.name:
            self.name = _validate_name(self.project_dir.name)
        record = self._latest_build_record()
        if require_passing and not record.get("ok"):
            raise BuildError("refusing to package a failing build")
        files = self._collect_package_files()
        if not files:
            raise BuildError("no packageable files found in project")
        dist = Path(out_dir) if out_dir is not None else self.project_dir / "dist"
        dist.mkdir(parents=True, exist_ok=True)
        archive_path = dist / f"{self.name}-{ver}.zip"
        manifest_path = dist / f"{self.name}-{ver}.manifest.json"
        file_hashes: dict[str, str] = {}
        tmp_zip = archive_path.with_suffix(".zip.tmp")
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for p in files:
                rel = p.relative_to(self.project_dir).as_posix()
                data = p.read_bytes()
                file_hashes[rel] = _sha256_bytes(data)
                zi = zipfile.ZipInfo(rel, date_time=(2026, 1, 1, 0, 0, 0))
                zi.compress_type = zipfile.ZIP_DEFLATED
                zf.writestr(zi, data)
            manifest_inner = {
                "name": self.name,
                "version": ver,
                "files": file_hashes,
            }
            zi = zipfile.ZipInfo("manifest.json", date_time=(2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(zi, json.dumps(manifest_inner, indent=2, sort_keys=True))
        os.replace(tmp_zip, archive_path)
        archive_sha = _sha256_file(archive_path)
        manifest = {
            "ok": True,
            "name": self.name,
            "version": ver,
            "ts": _now(),
            "archive": str(archive_path),
            "manifest": str(manifest_path),
            "sha256": archive_sha,
            "size_bytes": archive_path.stat().st_size,
            "files": file_hashes,
        }
        _atomic_write(manifest_path, manifest)
        record["package"] = {
            "version": ver,
            "archive": str(archive_path),
            "manifest": str(manifest_path),
            "sha256": archive_sha,
            "size_bytes": manifest["size_bytes"],
            "file_count": len(file_hashes),
            "ts": manifest["ts"],
        }
        _atomic_write(self.project_dir / "build_result.json", record)
        return BuildResult(manifest)

    def _verify_and_extract(self, archive_path: Path, manifest: dict[str, Any], dest_dir: Path) -> None:
        expected = str(manifest.get("sha256") or "")
        actual = _sha256_file(archive_path)
        if not expected or actual != expected:
            raise BuildError(f"archive checksum mismatch: expected {expected[:12]}, got {actual[:12]}")
        dest_root = dest_dir.resolve()
        dest_root.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive_path, "r") as zf:
            for member in zf.infolist():
                rel_text = member.filename
                rel_path = Path(rel_text)
                if (
                    not rel_text
                    or rel_path.is_absolute()
                    or rel_text.startswith(("/", "\\"))
                    or ":" in rel_text
                    or ".." in rel_path.parts
                ):
                    raise BuildError(f"unsafe path in archive: {rel_text!r}")
                target = (dest_root / rel_path).resolve()
                if not str(target).lower().startswith(str(dest_root).lower()):
                    raise BuildError(f"archive entry escapes target: {rel_text!r}")
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(member))

    def _run_tests_in(self, target_dir: Path, *, timeout_s: float = 30.0) -> dict[str, Any]:
        prev = self.project_dir
        try:
            self.project_dir = target_dir
            return self.run_tests(timeout_s=timeout_s)
        finally:
            self.project_dir = prev

    def _append_deploy_log(self, target_root: Path, entry: dict[str, Any]) -> None:
        log = target_root / "deployments.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=True) + "\n")

    def deploy(
        self,
        target_dir: Path,
        *,
        version: str = "0.1.0",
        out_dir: Path | None = None,
        verify_tests: bool = True,
        timeout_s: float = 30.0,
    ) -> BuildResult:
        """Verify, extract to staging, swap into ``target_dir/<name>`` with backup, and smoke-test.

        Automatically rolls back to the previous deployment if post-deploy tests fail.
        """
        ver = _validate_version(version)
        if not self.name:
            self.name = _validate_name(self.project_dir.name)
        dist = Path(out_dir) if out_dir is not None else self.project_dir / "dist"
        archive_path = dist / f"{self.name}-{ver}.zip"
        manifest_path = dist / f"{self.name}-{ver}.manifest.json"
        if archive_path.is_file() and manifest_path.is_file():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        else:
            manifest = dict(self.package(out_dir=dist, version=ver))
        target_root = Path(target_dir).resolve()
        target_root.mkdir(parents=True, exist_ok=True)
        live_dir = target_root / self.name
        backups_dir = target_root / ".backups"
        stamp = str(int(time.time() * 1000))
        staging_dir = target_root / f".staging-{self.name}-{stamp}"
        backup_path: Path | None = None
        try:
            self._verify_and_extract(archive_path, manifest, staging_dir)
            if live_dir.exists():
                backups_dir.mkdir(parents=True, exist_ok=True)
                backup_path = backups_dir / f"{self.name}-{stamp}"
                os.replace(live_dir, backup_path)
            os.replace(staging_dir, live_dir)
        except Exception:
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)
            raise

        test_ok = True
        test_output = ""
        rolled_back = False
        if verify_tests and any(live_dir.rglob("test_*.py")):
            res = self._run_tests_in(live_dir, timeout_s=timeout_s)
            test_ok = bool(res["ok"])
            test_output = str(res["output"])[:1500]
            if not test_ok:
                rolled_back = True
                failed_dir = backups_dir / f"{self.name}-failed-{stamp}"
                backups_dir.mkdir(parents=True, exist_ok=True)
                os.replace(live_dir, failed_dir)
                if backup_path is not None and backup_path.exists():
                    os.replace(backup_path, live_dir)

        record = {
            "ok": test_ok,
            "name": self.name,
            "version": ver,
            "ts": _now(),
            "deployed_to": str(live_dir),
            "archive": str(archive_path),
            "sha256": str(manifest.get("sha256") or ""),
            "backup": str(backup_path) if backup_path else "",
            "rolled_back": rolled_back,
            "verify_tests": verify_tests,
            "test_output": test_output,
        }
        if test_ok:
            _atomic_write(live_dir / "deployment.json", record)
        self._append_deploy_log(target_root, {"event": "deploy", **record})
        return BuildResult(record)

    @classmethod
    def rollback_deploy(cls, target_dir: Path, name: str) -> BuildResult:
        """Restore the newest backup for ``name`` inside ``target_dir``."""
        clean = _validate_name(name)
        target_root = Path(target_dir).resolve()
        live_dir = target_root / clean
        backups_dir = target_root / ".backups"
        if not backups_dir.is_dir():
            return BuildResult({"ok": False, "name": clean, "error": "no backups directory"})
        candidates = sorted(
            (p for p in backups_dir.iterdir() if p.is_dir() and p.name.startswith(f"{clean}-") and "-failed-" not in p.name),
            key=lambda p: p.name,
        )
        if not candidates:
            return BuildResult({"ok": False, "name": clean, "error": f"no backup found for {clean}"})
        chosen = candidates[-1]
        if live_dir.exists():
            shutil.rmtree(live_dir, ignore_errors=True)
        os.replace(chosen, live_dir)
        entry = {
            "event": "rollback",
            "ok": True,
            "name": clean,
            "ts": _now(),
            "restored_from": str(chosen),
            "deployed_to": str(live_dir),
        }
        log = target_root / "deployments.jsonl"
        with log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=True) + "\n")
        return BuildResult(entry)
