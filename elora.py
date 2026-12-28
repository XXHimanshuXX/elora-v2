#!/usr/bin/env python3
"""ELORA v2 — single stdlib CLI entry point."""

from __future__ import annotations

import argparse
import ctypes
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG_DIR = ROOT / "config"
MEMORY_DIR = ROOT / "memory"
LANES_PATH = CONFIG_DIR / "lanes.json"
POLICY_PATH = CONFIG_DIR / "policy.json"
PERSONA_PATH = MEMORY_DIR / "persona.md"
PROFILE_PATH = MEMORY_DIR / "profile.md"
LEDGER_PATH = MEMORY_DIR / "ledger.jsonl"
COOLDOWNS_PATH = MEMORY_DIR / ".cooldowns.json"

os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass


def _free_ram_mb() -> tuple[float | None, float | None]:
    if sys.platform != "win32":
        return None, None
    class _MemStatus(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]
    st = _MemStatus()
    st.dwLength = ctypes.sizeof(st)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
        return round(st.ullAvailPhys / (1024 * 1024), 1), round(st.ullTotalPhys / (1024 * 1024), 1)
    return None, None


def _build_router():
    from elora.config import load_lanes, load_policy
    from elora.router import CircuitBreaker, MetadataLedger, Router

    lanes = load_lanes(LANES_PATH)
    policy = load_policy(POLICY_PATH)
    breaker = CircuitBreaker(policy.cooldown_s, policy.max_cooldown_s, state_path=COOLDOWNS_PATH)
    ledger = MetadataLedger(LEDGER_PATH, policy.ledger_max_bytes, policy.ledger_max_backups)
    return Router(lanes, policy, ledger=ledger, breaker=breaker), lanes, policy, breaker


def _cmd_lanes(_args) -> int:
    from elora.config import load_lanes, resolve_key

    lanes = load_lanes(LANES_PATH)
    for lane_name, targets in lanes.items():
        print(f"\n[{lane_name}]")
        for t in targets:
            key_ok = "YES" if resolve_key(t.key_env) else "NO"
            print(
                f"  - {t.target_id} | enabled={t.enabled} | billing={t.billing_verified_at or 'unverified'} "
                f"| reviewed={t.data_policy_reviewed} | tools={t.supports_tools} | key={key_ok}"
            )
    return 0


def _cmd_doctor(_args) -> int:
    from elora.config import resolve_key

    router, lanes, policy, breaker = _build_router()
    print(f"Python: {sys.version.split()[0]} ({sys.executable})")
    git_bin = shutil.which("git")
    if git_bin:
        ver = subprocess.run([git_bin, "--version"], capture_output=True, text=True, timeout=5)
        print(f"Git: {ver.stdout.strip() or 'error'}")
    else:
        print("Git: not found")
    print(f"Optional rg: {shutil.which('rg') or 'not installed (stdlib recall active)'}")
    for drv in ("D:\\",):
        if Path(drv).exists():
            u = shutil.disk_usage(drv)
            print(f"Disk {drv}: {u.free / (1024**3):.2f} GB free / {u.total / (1024**3):.2f} GB total")
    avail, total = _free_ram_mb()
    if avail is not None:
        print(f"RAM: {avail:.1f} MB free / {total:.1f} MB total")
    print(f"Active cooldowns: {breaker.active_count()}")
    seen_envs = sorted({t.key_env for ts in lanes.values() for t in ts})
    print("Keys (presence only):")
    for env_name in seen_envs:
        print(f"  {env_name}: {'YES' if resolve_key(env_name) else 'NO'}")
    print(f"Note: doctor inspects ELORA config and app-controlled paths only (does not audit OS writes to C:).")
    return 0


def _request_policy(lanes, lane: str, approved_providers: set[str] | None, include_memory: bool):
    from elora.router import RequestPolicy

    targets = lanes.get(lane, [])
    eligible_providers = {t.provider for t in targets if t.enabled and t.billing_verified_at and t.data_policy_reviewed}
    if approved_providers is not None:
        eligible_providers &= approved_providers
    cats = {"chat"}
    if lane == "coding":
        cats.add("code")
    elif lane == "reasoning":
        cats.add("reasoning")
    elif lane == "vision":
        cats.add("vision")
    if include_memory:
        cats.add("memory")
    return RequestPolicy(frozenset(eligible_providers), frozenset(cats))


def _print_eligible(router, lane: str, rp) -> list:
    targets = router.eligible_targets(lane, rp)
    if targets:
        names = ", ".join(t.target_id for t in targets)
        print(f"Eligible failover targets ({lane}): {names}")
    else:
        print(f"No enabled/reviewed/approved targets for lane={lane!r}.")
    return targets


def _cmd_ask(args) -> int:
    from elora.persona import build_system_prompt

    router, lanes, _policy, _breaker = _build_router()
    include_mem = not args.no_memory
    approved = {p.strip() for p in args.providers.split(",") if p.strip()} if args.providers else None
    rp = _request_policy(lanes, args.lane, approved, include_mem)
    if not _print_eligible(router, args.lane, rp):
        return 2
    sys_prompt = build_system_prompt(PERSONA_PATH, PROFILE_PATH if include_mem else None, include_memory=include_mem)
    messages = [{"role": "system", "content": sys_prompt}, {"role": "user", "content": args.prompt}]
    res = router.ask(messages, lane=args.lane, request_policy=rp)
    if not res.ok:
        print(f"[FAILED: {res.error_code} | attempts={res.attempts} | {res.latency_ms} ms]", file=sys.stderr)
        return 1
    print(res.text)
    fb = f" | fallback_from={','.join(res.fallback_from)}" if res.fallback_from else ""
    print(f"[{res.provider}:{res.model} | {res.latency_ms} ms{fb}]")
    return 0


def _cmd_chat(args) -> int:
    from elora.persona import build_system_prompt

    router, lanes, policy, _breaker = _build_router()
    lane = args.lane
    include_mem = not args.no_memory
    history: list[dict] = []
    max_turns = policy.server_limits.max_history_turns
    print(f"ELORA v2 chat (lane={lane}, memory={'on' if include_mem else 'off'}). Commands: /lane <name>, /clear, /quit")
    while True:
        try:
            user_text = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nbye.")
            return 0
        if not user_text:
            continue
        if user_text in ("/quit", "/exit"):
            return 0
        if user_text == "/clear":
            history.clear()
            print("History cleared.")
            continue
        if user_text.startswith("/lane "):
            new_lane = user_text.split(None, 1)[1].strip()
            if new_lane in lanes:
                lane = new_lane
                print(f"Switched lane -> {lane}")
            else:
                print(f"Unknown lane {new_lane!r}. Options: {', '.join(lanes)}")
            continue

        rp = _request_policy(lanes, lane, None, include_mem)
        if not _print_eligible(router, lane, rp):
            continue
        sys_prompt = build_system_prompt(PERSONA_PATH, PROFILE_PATH if include_mem else None, include_memory=include_mem)
        messages = [{"role": "system", "content": sys_prompt}, *history, {"role": "user", "content": user_text}]
        res = router.ask(messages, lane=lane, request_policy=rp)
        if not res.ok:
            print(f"[FAILED: {res.error_code} | {res.latency_ms} ms]")
            continue
        print(f"\nelora> {res.text}\n[{res.provider}:{res.model} | {res.latency_ms} ms]")
        history.append({"role": "user", "content": user_text})
        history.append({"role": "assistant", "content": res.text})
        if len(history) > max_turns * 2:
            history = history[-(max_turns * 2) :]


def _cmd_recall(args) -> int:
    from elora.memory import recall

    _r, _l, policy, _b = _build_router()
    hits = recall(MEMORY_DIR, args.query, limit=args.limit, policy=policy)
    if not hits:
        print("No matches.")
        return 0
    for h in hits:
        print(f"{h['path']}:{h['line']}: {h['text']}")
    return 0


def _cmd_memory(args) -> int:
    notes_dir = MEMORY_DIR / "notes"
    if args.action == "list":
        files = sorted(p for p in [MEMORY_DIR / "persona.md", MEMORY_DIR / "profile.md", MEMORY_DIR / "decisions.md"] if p.is_file())
        if notes_dir.is_dir():
            files.extend(sorted(notes_dir.glob("*.md")))
        for f in files:
            print(f"{f.relative_to(MEMORY_DIR).as_posix()} ({f.stat().st_size} B)")
        return 0
    print("Use 'memory list' (archive/delete requires explicit review).")
    return 2


def _cmd_serve(args) -> int:
    from elora.router import RequestPolicy
    from elora.server import create_server

    router, lanes, policy, _breaker = _build_router()
    # Approve enabled+reviewed providers across all lanes so UI lane switching works safely.
    approved = {
        t.provider
        for targets in lanes.values()
        for t in targets
        if t.enabled and t.billing_verified_at and t.data_policy_reviewed
    }
    rp = RequestPolicy(frozenset(approved), frozenset({"chat", "memory"}))
    srv, _token = create_server(
        router=router,
        policy=policy,
        request_policy=rp,
        persona_path=PERSONA_PATH,
        profile_path=PROFILE_PATH,
        ui_dir=ROOT / "ui",
        host="127.0.0.1",
        port=args.port,
    )
    print(f"ELORA v2 UI serving at http://127.0.0.1:{srv.server_port}/ (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        srv.server_close()
    return 0


def _cmd_run(args) -> int:
    from elora.hands.registry import build_default_registry
    from elora.loop import run_goal
    from elora.persona import build_system_prompt

    router, lanes, policy, _breaker = _build_router()
    groups = [g.strip() for g in args.hands.split(",") if g.strip()] if args.hands else []
    rp = _request_policy(lanes, args.lane, None, include_memory=not args.no_memory)
    if not _print_eligible(router, args.lane, rp):
        return 2
    sys_prompt = build_system_prompt(
        PERSONA_PATH, PROFILE_PATH if not args.no_memory else None, include_memory=not args.no_memory
    )
    registry = build_default_registry()
    out = run_goal(
        goal=args.goal,
        router=router,
        registry=registry,
        policy=policy,
        request_policy=rp,
        enabled_groups=groups,
        system_prompt=sys_prompt,
        lane=args.lane,
    )
    print(f"Status: {out['status']} (steps={out['steps']})")
    if out.get("text"):
        print(out["text"])
    if out.get("blocked"):
        print(f"Blocked: {out['blocked']}")
    return 0 if out["status"] == "done" else 1


def _cmd_check(_args) -> int:
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), pattern="test_*.py")
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(prog="elora", description="ELORA v2 — lean stdlib AI orchestrator")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("lanes", help="List configured lanes and key presence (no values)")
    sub.add_parser("doctor", help="Read-only environment & policy health check")
    sub.add_parser("check", help="Run full offline unittest suite")

    p_ask = sub.add_parser("ask", help="One-shot chat request")
    p_ask.add_argument("prompt")
    p_ask.add_argument("--lane", default="fast")
    p_ask.add_argument("--providers", default="", help="Comma-separated approved provider IDs")
    p_ask.add_argument("--no-memory", action="store_true")

    p_chat = sub.add_parser("chat", help="Interactive multi-turn chat loop")
    p_chat.add_argument("--lane", default="fast")
    p_chat.add_argument("--no-memory", action="store_true")

    p_rec = sub.add_parser("recall", help="Deterministic search across memory/")
    p_rec.add_argument("query")
    p_rec.add_argument("--limit", type=int, default=10)

    p_mem = sub.add_parser("memory", help="Inspect memory files")
    p_mem.add_argument("action", choices=["list"])

    p_srv = sub.add_parser("serve", help="Start hardened loopback web UI")
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.add_argument("--lane", default="fast")

    p_run = sub.add_parser("run", help="Run bounded tool-calling loop with typed hands")
    p_run.add_argument("goal")
    p_run.add_argument("--hands", default="", help="Comma-separated enabled hand groups (e.g. files)")
    p_run.add_argument("--lane", default="coding")
    p_run.add_argument("--no-memory", action="store_true")

    args = parser.parse_args(argv)
    dispatch = {
        "lanes": _cmd_lanes,
        "doctor": _cmd_doctor,
        "check": _cmd_check,
        "ask": _cmd_ask,
        "chat": _cmd_chat,
        "recall": _cmd_recall,
        "memory": _cmd_memory,
        "serve": _cmd_serve,
        "run": _cmd_run,
    }
    try:
        return dispatch[args.cmd](args)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
