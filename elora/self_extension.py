"""Self-extension harness: generate -> sandbox -> test -> integrate -> rollback (GOD Goal slice 4).

The daemon proposes new capability modules as Python files in a sandbox directory
(``tmp/candidates/``). Each proposal is tested in an isolated subprocess before
integration. On pass, the module is copied into ``elora/hands/`` and registered;
on fail, it is rolled back (deleted). Every step is auditable.

Safety spine: proposals are never executed in-process. Tests run in a fresh
subprocess with a minimal environment. Integration only happens after tests pass.
Rollback is automatic on any failure.

Stdlib only. Atomic writes. No network.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from elora.daemon import _atomic_write, _now


class ExtensionProposal:
    """One proposed capability module with its test suite and metadata."""

    def __init__(
        self,
        name: str,
        source_code: str,
        test_code: str,
        *,
        capability: str = "",
        group: str = "system",
        risk: str = "low",
        schema: dict[str, Any] | None = None,
        required_args: tuple[str, ...] = (),
        func_name: str = "run",
    ):
        self.name = name
        self.source_code = source_code
        self.test_code = test_code
        self.capability = capability or name
        self.group = group
        self.risk = risk
        self.schema = schema or {}
        self.required_args = required_args
        self.func_name = func_name
        self.created_ts = _now()
        self.status = "proposed"  # proposed -> testing -> passed -> integrated | failed -> rolled_back
        self.test_output = ""
        self.error = ""


class SelfExtensionHarness:
    """Manages the lifecycle of self-generated capability modules."""

    def __init__(self, root: Path, *, candidates_dir: Path | None = None, hands_dir: Path | None = None):
        self.root = Path(root)
        self.candidates_dir = Path(candidates_dir) if candidates_dir else self.root / "tmp" / "candidates"
        self.hands_dir = Path(hands_dir) if hands_dir else self.root / "elora" / "hands"
        self.candidates_dir.mkdir(parents=True, exist_ok=True)
        self.proposals: dict[str, ExtensionProposal] = {}
        self._lock = threading.RLock()  # propose() holds the lock while _audit() re-enters it
        self.audit_path = self.candidates_dir / "audit.jsonl"
        self._load_state()

    def _state_path(self, name: str) -> Path:
        return self.candidates_dir / f"{name}.state.json"

    def _save_state(self, proposal: ExtensionProposal) -> None:
        payload = {
            "name": proposal.name,
            "capability": proposal.capability,
            "group": proposal.group,
            "risk": proposal.risk,
            "func_name": proposal.func_name,
            "required_args": list(proposal.required_args),
            "schema": proposal.schema,
            "status": proposal.status,
            "created_ts": proposal.created_ts,
            "error": proposal.error[:2000],
            "test_output": proposal.test_output[:4000],
        }
        _atomic_write(self._state_path(proposal.name), payload)

    def _load_state(self) -> None:
        """Reload proposal metadata persisted by earlier CLI processes (source stays on disk)."""
        for state_path in sorted(self.candidates_dir.glob("*.state.json")):
            try:
                data = json.loads(state_path.read_text(encoding="utf-8"))
                name = str(data.get("name") or state_path.stem.replace(".state", ""))
                src_path = self.candidates_dir / f"{name}.py"
                test_path = self.candidates_dir / f"{name}_test.py"
                source_code = src_path.read_text(encoding="utf-8") if src_path.is_file() else ""
                test_code = test_path.read_text(encoding="utf-8") if test_path.is_file() else ""
                proposal = ExtensionProposal(
                    name=name,
                    source_code=source_code,
                    test_code=test_code,
                    capability=str(data.get("capability") or ""),
                    group=str(data.get("group") or "system"),
                    risk=str(data.get("risk") or "low"),
                    schema=data.get("schema") or {},
                    required_args=tuple(data.get("required_args") or ()),
                    func_name=str(data.get("func_name") or "run"),
                )
                proposal.created_ts = int(data.get("created_ts") or proposal.created_ts)
                proposal.status = str(data.get("status") or "proposed")
                proposal.error = str(data.get("error") or "")
                proposal.test_output = str(data.get("test_output") or "")
                self.proposals[name] = proposal
            except (OSError, json.JSONDecodeError, ValueError):
                continue

    def _audit(self, action: str, name: str, detail: str = "") -> None:
        record = {"ts": _now(), "action": action, "name": name, "detail": detail[:500]}
        line = json.dumps(record, ensure_ascii=False)
        with self._lock:
            with self.audit_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    def propose(self, proposal: ExtensionProposal) -> None:
        """Register a proposal and write its source + test to the sandbox."""
        with self._lock:
            self.proposals[proposal.name] = proposal
            src_path = self.candidates_dir / f"{proposal.name}.py"
            test_path = self.candidates_dir / f"{proposal.name}_test.py"
            src_path.write_text(proposal.source_code, encoding="utf-8")
            test_path.write_text(proposal.test_code, encoding="utf-8")
            self._save_state(proposal)
            self._audit("propose", proposal.name, f"capability={proposal.capability} group={proposal.group}")

    def test(self, name: str, *, timeout_s: float = 30.0) -> bool:
        """Run the proposal's test suite in an isolated subprocess. Returns True on pass."""
        proposal = self.proposals.get(name)
        if not proposal:
            raise ValueError(f"Unknown proposal: {name}")
        proposal.status = "testing"
        self._save_state(proposal)
        self._audit("test_start", name)

        test_path = self.candidates_dir / f"{name}_test.py"
        src_path = self.candidates_dir / f"{name}.py"
        if not test_path.is_file() or not src_path.is_file():
            proposal.status = "failed"
            proposal.error = "Missing source or test file"
            self._audit("test_fail", name, proposal.error)
            return False

        # Minimal environment: no inherited secrets. Windows needs SystemRoot/TEMP for
        # the child interpreter to start at all, so those OS basics are carried over.
        env = {"PYTHONPATH": str(self.root), "PYTHONDONTWRITEBYTECODE": "1"}
        for key in ("PATH", "SystemRoot", "TEMP", "TMP", "windir", "COMSPEC"):
            if key in os.environ:
                env[key] = os.environ[key]
        creationflags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        out_path = self.candidates_dir / f".{name}_out.tmp"
        err_path = self.candidates_dir / f".{name}_err.tmp"
        try:
            with out_path.open("w", encoding="utf-8") as fout, err_path.open("w", encoding="utf-8") as ferr:
                proc = subprocess.run(
                    [sys.executable, "-B", str(test_path)],
                    stdout=fout,
                    stderr=ferr,
                    timeout=timeout_s,
                    env=env,
                    cwd=str(self.root),
                    creationflags=creationflags,
                )
            stdout = out_path.read_text(encoding="utf-8", errors="replace")[:2000]
            stderr = err_path.read_text(encoding="utf-8", errors="replace")[:2000]
            proposal.test_output = (stdout + stderr)[:2000]
            if proc.returncode == 0:
                proposal.status = "passed"
                self._save_state(proposal)
                self._audit("test_pass", name)
                return True
            else:
                proposal.status = "failed"
                proposal.error = f"exit {proc.returncode}: {stderr[:500]}"
                self._save_state(proposal)
                self._audit("test_fail", name, proposal.error)
                return False
        except subprocess.TimeoutExpired:
            proposal.status = "failed"
            proposal.error = f"timeout after {timeout_s}s"
            self._save_state(proposal)
            self._audit("test_timeout", name, proposal.error)
            return False
        except Exception as exc:  # noqa: BLE001
            proposal.status = "failed"
            proposal.error = f"{type(exc).__name__}: {exc}"
            self._save_state(proposal)
            self._audit("test_error", name, proposal.error)
            return False
        finally:
            for p in (out_path, err_path):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass

    def integrate(self, name: str) -> bool:
        """Copy a passed proposal into elora/hands/ and register it. Returns True on success."""
        proposal = self.proposals.get(name)
        if not proposal:
            raise ValueError(f"Unknown proposal: {name}")
        if proposal.status != "passed":
            self._audit("integrate_reject", name, f"status={proposal.status}")
            return False

        src_path = self.candidates_dir / f"{name}.py"
        dest_path = self.hands_dir / f"{name}.py"
        if not src_path.is_file():
            proposal.status = "failed"
            proposal.error = "Source file missing at integration time"
            self._save_state(proposal)
            self._audit("integrate_fail", name, proposal.error)
            return False

        try:
            self.hands_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_path, dest_path)
            proposal.status = "integrated"
            self._save_state(proposal)
            self._audit("integrate", name, f"dest={dest_path}")
            return True
        except OSError as exc:
            proposal.status = "failed"
            proposal.error = f"copy failed: {exc}"
            self._save_state(proposal)
            self._audit("integrate_fail", name, proposal.error)
            return False

    def rollback(self, name: str) -> bool:
        """Delete the candidate files for a proposal. Returns True on success."""
        proposal = self.proposals.get(name)
        if not proposal:
            raise ValueError(f"Unknown proposal: {name}")
        src_path = self.candidates_dir / f"{name}.py"
        test_path = self.candidates_dir / f"{name}_test.py"
        dest_path = self.hands_dir / f"{name}.py"
        removed = []
        for p in (src_path, test_path, dest_path):
            if p.is_file():
                try:
                    p.unlink()
                    removed.append(str(p))
                except OSError:
                    pass
        proposal.status = "rolled_back"
        self._save_state(proposal)
        self._audit("rollback", name, f"removed={','.join(removed)}")
        return True

    def list_proposals(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "name": p.name,
                    "capability": p.capability,
                    "group": p.group,
                    "status": p.status,
                    "created_ts": p.created_ts,
                    "error": p.error[:200] if p.error else "",
                }
                for p in self.proposals.values()
            ]

    def get_proposal(self, name: str) -> ExtensionProposal | None:
        with self._lock:
            return self.proposals.get(name)
