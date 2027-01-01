#!/usr/bin/env python3
"""ELORA v2 — single stdlib CLI entry point."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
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


def _skills_text() -> str:
    from elora.skills import skills_prompt

    try:
        return skills_prompt(MEMORY_DIR / "skills")
    except OSError:
        return ""


def _build_router():
    from elora.authority import apply_to_policy
    from elora.config import load_lanes, load_policy
    from elora.router import CircuitBreaker, MetadataLedger, Router

    lanes = load_lanes(LANES_PATH)
    # Apply the persisted owner grant (state/authority.json) to the policy.
    policy = apply_to_policy(load_policy(POLICY_PATH))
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
    sys_prompt = build_system_prompt(
        PERSONA_PATH, PROFILE_PATH if include_mem else None, skill_text=_skills_text(), include_memory=include_mem
    )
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
        sys_prompt = build_system_prompt(
            PERSONA_PATH, PROFILE_PATH if include_mem else None, skill_text=_skills_text(), include_memory=include_mem
        )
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
    rp = _request_policy(lanes, args.lane, None, include_memory=not args.no_memory)
    if not _print_eligible(router, args.lane, rp):
        return 2
    sys_prompt = build_system_prompt(
        PERSONA_PATH,
        PROFILE_PATH if not args.no_memory else None,
        skill_text=_skills_text(),
        include_memory=not args.no_memory,
    )
    registry = build_default_registry()
    registry.load_integrated()
    hand_arg = (args.hands or "").strip().lower()
    if hand_arg == "all":
        groups = registry.all_groups()
    else:
        groups = [g.strip() for g in args.hands.split(",") if g.strip()] if args.hands else []
    if not groups and policy.full_authority:
        groups = registry.all_groups()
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


def _daemon_paths() -> tuple[Path, Path]:
    state_dir = ROOT / "state"
    return state_dir / "goals.json", state_dir / "status.json"


def _build_perception(queue, *, reflex: bool = False):
    """Build the Perception object; the model reflector is opt-in so perception works offline."""
    from elora.perception import Perception, make_model_reflex, make_system_checklist

    reflex_fn = None
    if reflex:
        from elora.router import RequestPolicy

        router, lanes, _policy, _breaker = _build_router()
        approved = {
            t.provider
            for targets in lanes.values()
            for t in targets
            if t.enabled and t.billing_verified_at and t.data_policy_reviewed
        }
        rp = RequestPolicy(frozenset(approved), frozenset({"chat", "memory"}))
        reflex_fn = make_model_reflex(router, rp)
    return Perception(
        queue,
        state_dir=queue.path.parent,
        checklist=make_system_checklist(),
        reflex_fn=reflex_fn,
    )


def _cmd_daemon(args) -> int:
    from elora.daemon import Daemon, GoalQueue

    goals_path, status_path = _daemon_paths()
    queue = GoalQueue(goals_path)
    action = args.daemon_action
    if action == "add":
        hands = [g.strip() for g in (args.hands or "").split(",") if g.strip()]
        goal = queue.enqueue(args.title, lane=args.lane, hands=hands, max_attempts=args.attempts)
        print(f"Queued {goal['id']} (lane={goal['lane']}, hands={','.join(goal['hands']) or 'none'})")
        return 0
    if action == "list":
        goals = queue.list()
        if not goals:
            print("Goal queue is empty.")
            return 0
        for g in goals:
            origin = f", origin={g['origin']}" if g.get("origin") else ""
            print(f"{g['id']}  [{g['status']}]  {g['title'][:72]}  (lane={g['lane']}, attempts={g['attempts']}/{g['max_attempts']}{origin})")
        return 0
    if action == "status":
        import time as _time

        st = Daemon(queue, status_path).read_status()
        if not st:
            print("No daemon heartbeat yet — run 'daemon run' to start it.")
            return 0
        age = int(_time.time()) - int(st.get("updated_ts") or 0)
        print(f"pid={st.get('pid')} cycles={st.get('cycles')} last_outcome={st.get('last_outcome', '-')} heartbeat_age={age}s")
        print("queue: " + ", ".join(f"{k}={v}" for k, v in (st.get("queue") or {}).items()))
        perc = st.get("perception")
        if isinstance(perc, dict):
            print(f"perception: findings={len(perc.get('findings') or [])} generated={list((perc.get('generated_keys') or {}).keys())}")
        return 0
    if action == "perceive":
        import json as _json

        perception = _build_perception(queue, reflex=bool(args.reflex))
        obs = perception.perceive()
        print(f"Observed: queue={obs.get('queue')} last_outcome={obs.get('last_outcome') or '-'} failures={obs.get('consecutive_failures', 0)}")
        for f in obs.get("findings") or []:
            print(f"  noticed [{f.get('key')}]: {f.get('message')}")
        for key, ts in (obs.get("generated_keys") or {}).items():
            print(f"  generated goal for [{key}] at {ts}")
        if not obs.get("findings"):
            print("  nothing wrong — no self-generated goals.")
        if args.once:
            return 0
        every = max(5.0, float(args.interval))
        print(f"Perceiving every {every:.0f}s. Ctrl+C to stop.")
        try:
            while True:
                time.sleep(every)
                obs = perception.perceive()
                for f in obs.get("findings") or []:
                    print(f"  noticed [{f.get('key')}]: {f.get('message')}")
        except KeyboardInterrupt:
            return 0
    if action == "episodes":
        from elora.perception import Perception

        perception = Perception(queue, state_dir=goals_path.parent)
        episodes = perception.recent_episodes(limit=max(1, int(args.limit or 10)))
        if not episodes:
            print("No perception episodes recorded yet.")
            return 0
        for ep in episodes:
            ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(ep.get("ts") or 0)))
            print(f"{ts}  queue={ep.get('queue')}  findings={len(ep.get('findings') or [])}  generated={list((ep.get('generated_keys') or {}).keys())}")
        return 0
    # action == "run"
    from elora.daemon import make_goal_executor
    from elora.hands.registry import build_default_registry
    from elora.learning import LearningStore
    from elora.persona import build_system_prompt
    from elora.router import RequestPolicy

    router, lanes, policy, _breaker = _build_router()
    approved = {
        t.provider
        for targets in lanes.values()
        for t in targets
        if t.enabled and t.billing_verified_at and t.data_policy_reviewed
    }
    rp = RequestPolicy(frozenset(approved), frozenset({"chat", "memory"}))
    system_prompt = build_system_prompt(
        PERSONA_PATH, PROFILE_PATH, skill_text=_skills_text(), include_memory=True
    )
    learning = LearningStore(goals_path.parent)
    registry = build_default_registry()
    integrated = registry.load_integrated()
    if integrated:
        print(f"Loaded {len(integrated)} integrated extension capability: {', '.join(integrated)}")
    executor = make_goal_executor(router, registry, policy, rp, system_prompt, learning_store=learning)
    daemon = Daemon(queue, status_path)
    perceive = None
    if args.perceive:
        perception = _build_perception(queue, reflex=bool(args.reflex))
        perceive = perception.perceive
    wake = None
    if getattr(args, "wake", False):
        from elora.wake import WakeListener

        wake = WakeListener(
            queue,
            state_dir=goals_path.parent,
            wake_words=args.wake_word or None,
            listen_timeout_s=args.listen_timeout,
        )
    mode = "perception+goals" if perceive else "goals"
    if wake is not None:
        mode += "+wake-voice"
    print(f"ELORA daemon running (mode={mode}, goals={len(queue.list())}). Ctrl+C to stop.")
    daemon.run_forever(
        executor,
        poll_interval_s=args.poll_interval,
        max_cycles=args.max_cycles,
        perceive=perceive,
        heal_every=5,
        wake=wake,
    )
    return 0


def _cmd_heal(args) -> int:
    from elora.healer import Healer

    goals_path, _ = _daemon_paths()
    healer = Healer(goals_path.parent)
    report = healer.repair(restart_fn=None if args.diagnose else _start_daemon_restart)
    if report["healthy"]:
        print("ELORA is healthy — no healing needed.")
        return 0
    for p in report["problems"]:
        print(f"  [{p['severity']}] {p['key']}: {p['message']}")
    for a in report["actions"]:
        print(f"  action: {a}")
    return 0


def _cmd_defense(args) -> int:
    import json as _json

    from elora.defense import DefenseAudit
    from elora.observatory import collect_observatory

    _r, _l, policy, _b = _build_router()
    audit = DefenseAudit(
        ROOT,
        ROOT / "state",
        policy,
        memory_dir=MEMORY_DIR,
        observatory_fn=lambda: collect_observatory(policy, MEMORY_DIR, force=True),
    )
    report = audit.audit()
    if getattr(args, "json", False):
        print(_json.dumps(report, ensure_ascii=True))
        return 0
    if report["healthy"]:
        print(f"ELORA defense audit: clear ({len(report['checks'])} checks, no findings).")
    else:
        print(f"ELORA defense audit: {len(report['findings'])} finding(s).")
        for f in report["findings"]:
            print(f"  [{f['severity']}] {f['key']}: {f['message']}")
    for n in report.get("notes") or []:
        print(f"  note: {n}")
    return 0


def _cmd_build(args) -> int:
    import json as _json

    from elora.builder import BuildError, Builder

    workspace = ROOT / "tmp" / "builds"
    workspace.mkdir(parents=True, exist_ok=True)
    def _maybe_ship(builder_obj: Builder) -> int:
        if getattr(args, "pack", False):
            pkg = builder_obj.package(version=args.version)
            print(f"Packaged {pkg['name']} v{pkg['version']}: {pkg['archive']} (sha256={pkg['sha256'][:12]}..., {pkg['size_bytes']} bytes)")
        if getattr(args, "deploy_dir", ""):
            dep = builder_obj.deploy(Path(args.deploy_dir), version=args.version, timeout_s=args.timeout)
            status = "DEPLOYED" if dep["ok"] else ("ROLLED BACK" if dep.get("rolled_back") else "FAILED")
            print(f"Deploy {dep['name']} v{dep['version']}: {status} -> {dep['deployed_to']}")
            if not dep["ok"]:
                print(dep.get("test_output", "")[:800], file=sys.stderr)
                return 1
        return 0

    if getattr(args, "rollback_name", ""):
        if not getattr(args, "deploy_dir", ""):
            print("--rollback requires --deploy <dir>", file=sys.stderr)
            return 1
        rb = Builder.rollback_deploy(Path(args.deploy_dir), args.rollback_name)
        if not rb.get("ok"):
            print(f"Rollback failed: {rb.get('error')}", file=sys.stderr)
            return 1
        print(f"Rolled back {rb['name']} -> restored from {rb['restored_from']}")
        return 0

    if getattr(args, "build_name", "") and not args.build_source and not args.goal:
        try:
            builder = Builder(workspace, name=args.build_name)
            return _maybe_ship(builder)
        except BuildError as exc:
            print(f"Ship rejected: {exc}", file=sys.stderr)
            return 1

    if args.build_source:
        src = Path(args.build_source)
        if not src.is_file():
            print(f"Build spec not found: {src}", file=sys.stderr)
            return 1
        try:
            data = _json.loads(src.read_text(encoding="utf-8"))
        except _json.JSONDecodeError as exc:
            print(f"Invalid build spec: {exc}", file=sys.stderr)
            return 1
        name = str(data.get("name") or "app")
        try:
            builder = Builder(workspace)
            result = builder.build(data.get("files") or {}, name=name, timeout_s=args.timeout)
        except BuildError as exc:
            print(f"Build rejected: {exc}", file=sys.stderr)
            return 1
        print(f"Built {name}: ok={'True' if result['ok'] else 'False'} (tests {'passed' if result['ok'] else 'FAILED'})")
        print(f"  dir: {builder.project_dir}")
        print(f"  files: {', '.join(result['files'])}")
        if not result["ok"]:
            print(result["output"][:800], file=sys.stderr)
            return 1
        try:
            return _maybe_ship(builder)
        except BuildError as exc:
            print(f"Ship rejected: {exc}", file=sys.stderr)
            return 1
    # goal-driven build: model generates the files
    from elora.router import RequestPolicy

    router, lanes, _policy, _breaker = _build_router()
    approved = {
        t.provider
        for targets in lanes.values()
        for t in targets
        if t.enabled and t.billing_verified_at and t.data_policy_reviewed
    }
    rp = RequestPolicy(frozenset(approved), frozenset({"chat", "memory"}))
    prompt = (
        "You are ELORA's software builder. Given a goal, reply with STRICT JSON only:\n"
        '{"name":"project_name","files":{"app.py":"...","test_app.py":"..."}}\n'
        "Requirements: stdlib only, no network, no subprocess, no destructive operations. "
        "Include a unittest test file (test_*.py) that imports the module by name (PYTHONPATH "
        "is the project dir) and asserts real behaviour. Keep it small and correct.\n"
        "Goal: " + args.goal
    )
    res = router.ask([{"role": "user", "content": prompt}], lane="coding", request_policy=rp)
    if not getattr(res, "ok", False):
        print(f"Model call failed: {getattr(res, 'error_code', 'unknown')}", file=sys.stderr)
        return 1
    text = (res.text or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    try:
        data = _json.loads(text or "{}")
    except _json.JSONDecodeError:
        print("Model did not return valid JSON for the build.", file=sys.stderr)
        return 1
    name = str(data.get("name") or "app")
    try:
        builder = Builder(workspace)
    except BuildError as exc:
        print(f"Build rejected: {exc}", file=sys.stderr)
        return 1

    def _revise(current_files, output, attempt):
        # Ask the model to fix the failing build, scoped strictly to this project.
        fix_prompt = (
            "You are ELORA's software debugger. The project below failed its tests. "
            "Reply with STRICT JSON only: {\"files\": {<relative path>: <full file content>}} "
            "containing ONLY the files you are changing. Keep it stdlib-only, small, correct.\n"
            f"GOAL: {args.goal}\n"
            f"ATTEMPT: {attempt}\n"
            f"CURRENT FILES:\n{_json.dumps(current_files, ensure_ascii=True)[:6000]}\n"
            f"FAILURE OUTPUT:\n{str(output)[:2000]}"
        )
        r = router.ask([{"role": "user", "content": fix_prompt}], lane="coding", request_policy=rp)
        if not getattr(r, "ok", False):
            return None
        t = (r.text or "").strip()
        if t.startswith("```"):
            t = t.split("\n", 1)[1] if "\n" in t else ""
            if t.rstrip().endswith("```"):
                t = t.rstrip()[:-3]
        try:
            fix = _json.loads(t or "{}")
        except _json.JSONDecodeError:
            return None
        return fix.get("files") if isinstance(fix, dict) else None

    try:
        result = builder.build_with_debug(data.get("files") or {}, revise_fn=_revise, name=name, max_rounds=args.debug_rounds, timeout_s=args.timeout)
    except BuildError as exc:
        print(f"Build rejected: {exc}", file=sys.stderr)
        return 1
    print(f"Built {name}: ok={'True' if result['ok'] else 'False'} (tests {'passed' if result['ok'] else 'FAILED'}) after {result.get('rounds', 0)} debug round(s)")
    print(f"  dir: {builder.project_dir}")
    print(f"  files: {', '.join(result['files'])}")
    if not result["ok"]:
        print(result["output"][:800], file=sys.stderr)
        return 1
    try:
        return _maybe_ship(builder)
    except BuildError as exc:
        print(f"Ship rejected: {exc}", file=sys.stderr)
        return 1


def _cmd_voice(args) -> int:
    from elora.voice import list_input_devices, list_voices, listen, set_preferred_input_device, speak, status

    if args.voice_action == "device":
        want = (args.text or "").strip()
        if want:
            res = set_preferred_input_device(want)
            if not res.get("ok"):
                print(f"Input device rejected: {res.get('error')}", file=sys.stderr)
                for i, name in enumerate(res.get("available") or [], 1):
                    print(f"  {i}. {name}", file=sys.stderr)
                return 1
            chosen = res.get("input_device") or "system default"
            print(f"Preferred input device: {chosen}")
            return 0
        st = status()
        pref = st.get("preferred_input_device") or ""
        print(f"Preferred input device: {pref or '(system default)'}")
        devices = st.get("input_devices") or []
        if not devices:
            print("No audio input devices detected.")
        for i, name in enumerate(devices, 1):
            print(f"  {i}. {name}{'  [selected]' if name == pref else ''}")
        print("Change: python elora.py voice device <name-or-number>  (or 'default' to reset)")
        return 0
    if args.voice_action == "voices":
        for v in list_voices():
            print(v)
        return 0
    if args.voice_action == "devices":
        for d in list_input_devices():
            print(d)
        return 0
    if args.voice_action == "status":
        import json as _json

        print(_json.dumps(status(), ensure_ascii=True))
        return 0
    if args.voice_action == "speak":
        res = speak(args.text, voice_name=args.voice, rate=args.rate)
        if not res["ok"]:
            print(f"TTS failed: {res.get('error')}", file=sys.stderr)
            return 1
        print(f"Spoke: {res['spoken'][:120]}")
        return 0
    if args.voice_action == "listen":
        res = listen(timeout_s=args.timeout, device=args.device or None)
        if not res["ok"]:
            print(f"STT: {res.get('error')}", file=sys.stderr)
            return 1
        if res.get("device"):
            print(f"[{res['device']}] {res['heard']}", file=sys.stderr)
        print(res["heard"])
        return 0
    if args.voice_action == "wake-status":
        import json as _json

        from elora.wake import wake_status

        goals_path, _ = _daemon_paths()
        print(_json.dumps(wake_status(goals_path.parent), ensure_ascii=True))
        return 0
    if args.voice_action == "wake":
        from elora.daemon import GoalQueue
        from elora.wake import WakeListener, parse_wake_words

        goals_path, _ = _daemon_paths()
        queue = GoalQueue(goals_path)
        words = parse_wake_words(args.wake_word) if args.wake_word else None
        hands = [g.strip() for g in (args.hands or "").split(",") if g.strip()]
        listener = WakeListener(
            queue,
            state_dir=goals_path.parent,
            wake_words=words,
            device=args.device or None,
            listen_timeout_s=args.timeout,
            followup_timeout_s=args.followup_timeout,
            lane=args.lane,
            hands=hands,
            speak_fn=speak if args.speak else None,
            announce="Yes?" if args.speak else "",
        )
        print(f"ELORA wake listener: words={', '.join(listener.wake_words)} device={args.device or 'saved/default'} window={args.timeout}s. Ctrl+C to stop.")
        try:
            res = listener.run(max_cycles=args.max_cycles)
        except KeyboardInterrupt:
            return 0
        print(f"wake listener stopped: cycles={res['cycles']} detections={res['detections']}" + (f" error={res['error']}" if res.get("error") else ""))
        return 0 if not res.get("error") else 1
    return 0


def _cmd_service(args) -> int:
    import json as _json

    from elora import service

    goals_path, _ = _daemon_paths()
    state_dir = goals_path.parent
    action = args.service_action
    if action == "install":
        res = service.install(
            ROOT,
            state_dir,
            wake=bool(args.wake),
            interval=args.interval,
            scheduler=bool(args.scheduler),
        )
        print(f"Installed logon service: mode={res['mode']}")
        print(f"  launcher: {res['launcher']}")
        if res.get("scheduler_error"):
            print(f"  scheduler not used: {res['scheduler_error'].splitlines()[0] if res['scheduler_error'] else 'failed'}")
        print("ELORA now starts at logon for this user (supervisor + daemon" + (" + wake-word voice" if res.get("wake") else "") + ").")
        return 0
    if action == "status":
        res = service.status(ROOT, state_dir)
        print(f"logon service: installed={res['installed']} mode={res['mode']}")
        print(f"  launcher present: {res['launcher_present']} ({res['launcher']})")
        print(f"  scheduled task present: {res['task_present']}")
        if args.json:
            print(_json.dumps(res, ensure_ascii=True))
        return 0
    if action == "uninstall":
        res = service.uninstall(ROOT, state_dir)
        for r in res["removed"]:
            print(f"Removed {r}")
        print(f"Logon service removed (task deleted: {res['scheduler']['ok']}).")
        return 0
    return 0


def _cmd_supervisor(args) -> int:
    from elora.supervisor import Supervisor, write_startup_script

    goals_path, _ = _daemon_paths()
    if args.supervisor_action == "install-startup":
        script = write_startup_script(ROOT, state_dir=goals_path.parent, wake=bool(args.wake))
        print(f"Wrote {script}")
        print("It runs hidden at logon on this user's account. Remove it to disable (or 'service uninstall').")
        return 0
    if args.supervisor_action == "check":
        sup = Supervisor(goals_path.parent, root=ROOT, stale_heartbeat_s=args.stale, wake=bool(args.wake))
        needed, reason = sup.needs_restart()
        print(f"needs_restart={needed} reason={reason or '-'}")
        return 0
    # action == "run"
    sup = Supervisor(goals_path.parent, root=ROOT, stale_heartbeat_s=args.stale, check_interval_s=args.interval, wake=bool(args.wake))
    print(f"ELORA supervisor watching {goals_path.parent} (interval={args.interval}s). Ctrl+C to stop.")
    try:
        sup.run_forever(max_ticks=args.max_ticks)
    except KeyboardInterrupt:
        return 0
    return 0


def _start_daemon_restart() -> None:
    """Relaunch the daemon in the background as a detached process."""
    import subprocess

    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(
        [sys.executable, "-B", str(ROOT / "elora.py"), "daemon", "run", "--perceive"],
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        close_fds=True,
    )


def _cmd_learning(args) -> int:
    from elora.learning import LearningStore

    goals_path, _ = _daemon_paths()
    learning = LearningStore(goals_path.parent)
    if args.learning_action == "stats":
        stats = learning.stats()
        if not stats:
            print("No learning episodes recorded yet — run 'daemon run' first.")
            return 0
        for key, lesson in sorted(stats.items(), key=lambda kv: -kv[1].get("total", 0)):
            print(f"[{key}] {lesson.get('done', 0)}/{lesson.get('total', 0)} done, success rate {lesson.get('success_rate', 0):.0%}")
            if lesson.get("common_error"):
                print(f"  common error: {lesson['common_error'][:120]}")
            if lesson.get("latest_summary"):
                print(f"  last: {lesson['latest_summary'][:120]}")
        return 0
    if args.learning_action == "consolidate":
        lessons = learning.consolidate()
        print(f"Consolidated {len(lessons)} origin categories into memory/lessons.json.")
        for key, lesson in sorted(lessons.items(), key=lambda kv: -kv[1].get("total", 0)):
            print(f"  {key}: {lesson.get('done', 0)}/{lesson.get('total', 0)} done ({lesson.get('success_rate', 0):.0%})")
        return 0
    if args.learning_action == "prompt":
        addition = learning.system_prompt_addition()
        if addition:
            print(addition)
        else:
            print("(no lessons yet)")
        return 0
    if args.learning_action == "benchmark":
        import json as _json

        from elora.benchmark import LearningBenchmark, make_run_goal_runner
        from elora.hands.registry import build_default_registry
        from elora.persona import build_system_prompt
        from elora.router import RequestPolicy

        router, lanes, policy, _breaker = _build_router()
        approved = {
            t.provider
            for targets in lanes.values()
            for t in targets
            if t.enabled and t.billing_verified_at and t.data_policy_reviewed
        }
        rp = RequestPolicy(frozenset(approved), frozenset({"chat", "memory"}))
        base_prompt = build_system_prompt(
            PERSONA_PATH, PROFILE_PATH, skill_text=_skills_text(), include_memory=True
        )
        bench_root = goals_path.parent / "benchmark"
        store = LearningStore(bench_root / "state")
        report_path = goals_path.parent / "learning-benchmark.jsonl"
        if getattr(args, "fresh", False) and (bench_root / "state" / "episodes.jsonl").is_file():
            (bench_root / "state" / "episodes.jsonl").unlink()
        registry = build_default_registry()
        base_runner = make_run_goal_runner(router, registry, policy, rp)
        _retryable = ("no_target", "rate_limit", "deadline_exceeded", "exhausted")

        def runner(task, prompt):
            # Free lanes rate-limit often: wait for a cooled-down target, then retry once.
            out = base_runner(task, prompt)
            if str(out.get("status")) == "error" and str(out.get("blocked")) in _retryable:
                lane = str(task.get("lane") or "coding")
                tools = bool(registry.schemas_for(task.get("hands") or ()))
                deadline = time.monotonic() + min(float(policy.max_cooldown_s), 130.0)
                while time.monotonic() < deadline:
                    time.sleep(5)
                    if router.eligible_targets(lane, rp, tools=tools):
                        break
                out = base_runner(task, prompt)
            return out

        bench = LearningBenchmark(store, runner, base_prompt=base_prompt, report_path=report_path)
        report = bench.run()
        if getattr(args, "json", False):
            print(_json.dumps(report, ensure_ascii=True))
            return 0
        trained = report.get("trained") or []
        print(f"Experience phase: {sum(1 for t in trained if t.get('passed'))}/{len(trained)} probe goals passed without lessons.")
        for t in trained:
            mark = "PASS" if t.get("passed") else "FAIL"
            detail = "" if t.get("passed") else f" — {t.get('blocked') or t.get('status')}"
            print(f"  [{t['key']}] {t['status']} {mark}{detail}")
        m = report.get("measurement") or {}
        print(
            f"Learning benchmark: baseline {m.get('baseline_passed', 0)}/{m.get('total', 0)} "
            f"({float(m.get('baseline_rate', 0)):.0%}) -> with lessons {m.get('treatment_passed', 0)}/{m.get('total', 0)} "
            f"({float(m.get('treatment_rate', 0)):.0%}), delta {float(m.get('delta', 0)):+.0%}"
        )
        print(f"Lessons injected: {m.get('lesson_chars', 0)} chars from origins: {', '.join(report.get('learned_origins') or []) or 'none'}")
        for r in m.get("rows") or []:
            b = r["baseline"]
            t = r["treatment"]
            print(
                f"  [{r['key']}] baseline={b['status']} {'PASS' if b['passed'] else 'FAIL'} | "
                f"treatment={t['status']} {'PASS' if t['passed'] else 'FAIL'}"
            )
        print(f"Report appended to {report_path}")
        return 0
    if args.learning_action == "episodes":
        eps = learning.episodes(limit=max(1, int(args.limit or 20)))
        if not eps:
            print("No episodes recorded yet.")
            return 0
        for ep in eps:
            ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(ep.get("ts") or 0)))
            print(f"{ts}  [{ep.get('origin') or 'manual'}] {ep.get('status')} {ep.get('title', '')[:60]}")
        return 0
    return 0


def _cmd_extension(args) -> int:
    import json

    from elora.self_extension import ExtensionProposal, SelfExtensionHarness

    harness = SelfExtensionHarness(ROOT)
    if args.extension_action == "list":
        props = harness.list_proposals()
        if not props:
            print("No extension proposals yet.")
            return 0
        for p in props:
            print(f"{p['name']}  [{p['status']}]  capability={p['capability']} group={p['group']}")
            if p.get("error"):
                print(f"  error: {p['error'][:120]}")
        return 0
    if args.extension_action == "propose":
        # In v1, proposals come from a file (the daemon or a human writes it).
        # The file must be a JSON dict with: name, source_code, test_code, capability?, group?, risk?, schema?, required_args?, func_name?
        src = Path(args.source)
        if not src.is_file():
            print(f"Source file not found: {src}", file=sys.stderr)
            return 1
        try:
            data = json.loads(src.read_text(encoding="utf-8"))
            proposal = ExtensionProposal(
                name=data["name"],
                source_code=data["source_code"],
                test_code=data["test_code"],
                capability=data.get("capability", ""),
                group=data.get("group", "system"),
                risk=data.get("risk", "low"),
                schema=data.get("schema", {}),
                required_args=tuple(data.get("required_args", ())),
                func_name=data.get("func_name", "run"),
            )
            harness.propose(proposal)
            print(f"Proposed {proposal.name} (capability={proposal.capability} group={proposal.group})")
            return 0
        except (json.JSONDecodeError, KeyError, OSError) as exc:
            print(f"Invalid proposal file: {exc}", file=sys.stderr)
            return 1
    if args.extension_action == "generate":
        from elora.generator import generate_proposal, run_extension_cycle
        from elora.learning import LearningStore
        from elora.router import RequestPolicy

        router, lanes, _policy, _breaker = _build_router()
        approved = {
            t.provider
            for targets in lanes.values()
            for t in targets
            if t.enabled and t.billing_verified_at and t.data_policy_reviewed
        }
        rp = RequestPolicy(frozenset(approved), frozenset({"chat", "memory"}))
        goals_path, _ = _daemon_paths()
        lessons = LearningStore(goals_path.parent).load_lessons()
        findings = [
            {"message": f"{key}: {lesson.get('common_error') or lesson.get('latest_summary', '')}"}
            for key, lesson in lessons.items()
        ]
        data = generate_proposal(router, rp, lane="coding", findings=findings)
        if not data:
            print("Model did not return a valid capability proposal.", file=sys.stderr)
            return 1
        result = run_extension_cycle(harness, data, timeout_s=args.timeout)
        print(f"{result['status']}: {result['name']} (capability={data.get('capability', '')})")
        if result["status"] != "integrated":
            print(f"reason: {result.get('reason', '')}", file=sys.stderr)
            return 1
        print(f"Integrated {result['name']} — registered capability: {result['capability']}")
        return 0
    if args.extension_action == "test":
        name = args.name
        if not name:
            print("Missing --name", file=sys.stderr)
            return 1
        try:
            ok = harness.test(name, timeout_s=args.timeout)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        proposal = harness.get_proposal(name)
        if ok:
            print(f"Tests passed for {name}.")
        else:
            print(f"Tests failed for {name}: {proposal.error if proposal else 'unknown'}", file=sys.stderr)
            if proposal and proposal.test_output:
                print(proposal.test_output[:500], file=sys.stderr)
        return 0 if ok else 1
    if args.extension_action == "integrate":
        name = args.name
        if not name:
            print("Missing --name", file=sys.stderr)
            return 1
        try:
            ok = harness.integrate(name)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        if ok:
            print(f"Integrated {name} into elora/hands/.")
        else:
            print(f"Integration failed for {name}.", file=sys.stderr)
        return 0 if ok else 1
    if args.extension_action == "rollback":
        name = args.name
        if not name:
            print("Missing --name", file=sys.stderr)
            return 1
        try:
            harness.rollback(name)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(f"Rolled back {name}.")
        return 0
    return 0


def _cmd_authority(args) -> int:
    from elora.authority import grant, load_authority, revoke

    action = args.authority_action
    if action == "grant":
        info = grant(granted_by="owner", unrestricted=not bool(getattr(args, "with_guardrails", False)))
    elif action == "revoke":
        info = revoke()
    else:
        info = load_authority()
    if info.get("granted"):
        mode = "UNRESTRICTED (no guardrails)" if info.get("unrestricted") else "GUARDED (full authority, path limits kept)"
        print(f"Full authority: ON — {mode} (granted by {info.get('granted_by') or 'owner'} at ts {info.get('granted_ts')})")
        print("Scopes: " + ", ".join(info.get("scopes") or []))
        print("Hand groups enabled for goals: all registered groups (files, system, tests, shell, web, desktop, voice, plugins).")
        print("Allowed: shell.run, python.exec, web.fetch, web.request, voice.speak, tests.run, files.*, desktop.*, every integrated plugin.")
        if info.get("unrestricted"):
            print("Path gates: open on every local path and drive (secret roots, secret globs, system folders included).")
            print("Remaining controls: loopback token gate, /api/shutdown, audit logs (state/actions.jsonl), defense audit.")
        else:
            print("Path gates: secret roots, secret globs, system-folder writes and non-drive paths stay blocked.")
    else:
        print("Full authority: OFF — default-deny gated mode (run 'authority grant' to unlock).")
    return 0


def _cmd_skills(args) -> int:
    from elora.skills import list_skills

    skills = list_skills(MEMORY_DIR / "skills")
    if not skills:
        print(f"No skills in {MEMORY_DIR / 'skills'} — add <name>.md files to teach ELORA procedures.")
        return 0
    for skill in skills:
        print(f"{skill['name']} ({skill['chars']} chars): {skill['description']}")
    return 0


def _cmd_check(_args) -> int:
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), pattern="test_*.py")
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


def _parse_kv_params(items: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in items:
        if "=" not in raw:
            raise ValueError(f"Expected k=v for --param, got {raw!r}")
        k, v = raw.split("=", 1)
        out[k.strip()] = v
    return out


def _cmd_macro(args: argparse.Namespace) -> int:
    from elora.authority import load_authority
    from elora.macros import MacroEngine

    eng = MacroEngine(ROOT, state_dir=ROOT / "state")
    act = args.macro_action
    if act == "list":
        rows = eng.list_macros()
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    if not args.macro_name:
        print("macro: <name> required")
        return 2
    if act == "preview":
        res = eng.preview(args.macro_name, _parse_kv_params(args.param))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if act == "export-last":
        res = eng.export_last(args.macro_name)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1
    # run
    from elora.authority import apply_to_policy
    from elora.config import load_policy

    auth_path = ROOT / "state" / "authority.json"
    policy = apply_to_policy(load_policy(ROOT / "config" / "policy.json"), auth_path)
    owner = load_authority(auth_path)
    res = eng.run(
        args.macro_name,
        _parse_kv_params(args.param),
        policy=policy,
        owner_granted=bool(owner.get("granted")),
        desktop_armed=bool(args.armed),
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def _cmd_hotkey(args: argparse.Namespace) -> int:
    from elora.hotkey import HotkeyListener

    state_dir = ROOT / "state"
    listener = HotkeyListener(
        state_dir=state_dir,
        primary_chord=args.chord,
        dry_run=bool(args.dry_run),
        event_emit=lambda organ, etype, severity="info", payload=None, ttl_s=30: print(
            json.dumps({"organ": organ, "type": etype, "severity": severity, "payload": payload or {}}, ensure_ascii=False),
            flush=True,
        ),
    )
    if not listener.start():
        print(f"hotkey: failed to start ({listener.last_error})")
        return 1
    print(f"hotkey: active chord={listener.active_chord} dry_run={bool(args.dry_run)} (Ctrl+C to quit)")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        return 0
    finally:
        listener.stop()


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

    p_dmn = sub.add_parser("daemon", help="Persistent autonomous goal daemon (GOD Goal slice 1)")
    p_dmn.add_argument("daemon_action", choices=["add", "list", "run", "status", "perceive", "episodes"])
    p_dmn.add_argument("title", nargs="?", default="", help="Goal text for 'daemon add'")
    p_dmn.add_argument("--lane", default="coding")
    p_dmn.add_argument("--hands", default="", help="Comma-separated enabled hand groups")
    p_dmn.add_argument("--attempts", type=int, default=3, help="Max attempts per goal")
    p_dmn.add_argument("--poll-interval", type=float, default=2.0)
    p_dmn.add_argument("--max-cycles", type=int, default=None, help="Stop after N cycles (testing)")
    p_dmn.add_argument("--perceive", action="store_true", help="Observe and self-generate goals every cycle")
    p_dmn.add_argument("--reflex", action="store_true", help="Let a model reflex add goal ideas (needs --perceive)")
    p_dmn.add_argument("--once", action="store_true", help="Perceive a single time (daemon perceive)")
    p_dmn.add_argument("--wake", action="store_true", help="Listen for the wake word and queue spoken goals")
    p_dmn.add_argument("--wake-word", default="", help="Comma-separated wake phrases (default 'elora')")
    p_dmn.add_argument("--listen-timeout", type=float, default=4.0, help="Seconds per wake listen window")
    p_dmn.add_argument("--interval", type=float, default=30.0, help="Seconds between perceptions")
    p_dmn.add_argument("--limit", type=int, default=10, help="Episodes to show (daemon episodes)")

    p_learn = sub.add_parser("learning", help="Inspect daemon learning: episodes, lessons, stats (GOD Goal slice 3)")
    p_learn.add_argument("learning_action", choices=["episodes", "stats", "consolidate", "prompt", "benchmark"])
    p_learn.add_argument("--limit", type=int, default=20, help="Episodes to show")
    p_learn.add_argument("--json", action="store_true", help="Print the benchmark report as JSON")
    p_learn.add_argument("--fresh", action="store_true", help="Reset the benchmark's training episodes before running");

    p_ext = sub.add_parser("extension", help="Self-extension harness: propose, test, integrate, rollback (GOD Goal slice 4)")
    p_ext.add_argument("extension_action", choices=["propose", "test", "integrate", "rollback", "list", "generate"])
    p_ext.add_argument("--source", default="", help="JSON proposal file for 'propose'")
    p_ext.add_argument("--name", default="", help="Proposal name for test/integrate/rollback")
    p_ext.add_argument("--timeout", type=float, default=30.0, help="Test timeout in seconds")

    p_heal = sub.add_parser("heal", help="Diagnose and repair daemon state (GOD Goal slice 8 / HEAL)")
    p_heal.add_argument("--diagnose", action="store_true", help="Report problems without repairing")

    p_sup = sub.add_parser("supervisor", help="Watchdog that relaunches a dead daemon (GOD Goal slice 8b)")
    p_sup.add_argument("supervisor_action", choices=["run", "check", "install-startup"])
    p_sup.add_argument("--interval", type=float, default=15.0, help="Seconds between watchdog ticks")
    p_sup.add_argument("--stale", type=int, default=120, help="Heartbeat age (s) considered stale")
    p_sup.add_argument("--max-ticks", type=int, default=None, help="Stop after N ticks (testing)")
    p_sup.add_argument("--wake", action=argparse.BooleanOptionalAction, default=True, help="Start the daemon with wake-word voice listening (default on)")

    p_svc = sub.add_parser("service", help="Always-on logon service: supervisor + daemon + wake-word voice (GOD Goal THINK/LISTEN)")
    p_svc.add_argument("service_action", choices=["install", "status", "uninstall"])
    p_svc.add_argument("--scheduler", action="store_true", help="Also register a Task Scheduler ONLOGON task (needs admin rights)")
    p_svc.add_argument("--wake", action=argparse.BooleanOptionalAction, default=True, help="Include wake-word voice listening (default on)")
    p_svc.add_argument("--interval", type=float, default=15.0, help="Supervisor tick interval in seconds")
    p_svc.add_argument("--json", action="store_true", help="Print service status as JSON")

    p_voice = sub.add_parser("voice", help="Speak and listen through Windows SAPI (GOD Goal slice 9 / LISTEN & TALK)")
    p_voice.add_argument("voice_action", choices=["speak", "listen", "voices", "devices", "device", "status", "wake", "wake-status"])
    p_voice.add_argument("text", nargs="?", default="", help="Text to speak ('speak') or device name/index to save ('device')")
    p_voice.add_argument("--wake-word", default="", help="Comma-separated wake phrases for 'wake' (default 'elora')")
    p_voice.add_argument("--followup-timeout", type=float, default=6.0, help="Seconds to wait for the command after the wake word")
    p_voice.add_argument("--lane", default="coding", help="Model lane for goals queued from voice")
    p_voice.add_argument("--hands", default="", help="Comma-separated hand groups for voice goals (empty = default/all)")
    p_voice.add_argument("--max-cycles", type=int, default=None, help="Stop after N listen windows (testing)")
    p_voice.add_argument("--speak", action="store_true", help="Say 'Yes?' when the wake word is heard")
    p_voice.add_argument("--voice", default="", help="Voice name substring (e.g. Zira)")
    p_voice.add_argument("--device", default="", help="Input device name substring (e.g. Headset)")
    p_voice.add_argument("--rate", type=int, default=0, help="Speech rate -10..10")
    p_voice.add_argument("--timeout", type=float, default=6.0, help="Listen timeout in seconds")

    p_auth = sub.add_parser("authority", help="Owner full-authority grant: unlock every ELORA hand and plugin")
    p_auth.add_argument("authority_action", choices=["status", "grant", "revoke"])
    p_auth.add_argument("--with-guardrails", action="store_true", help="Keep path limits (secret roots, system folders) on grant")

    p_skills = sub.add_parser("skills", help="List owner skills from memory/skills/*.md injected into prompts")
    p_skills.add_argument("skills_action", nargs="?", default="list", choices=["list"])

    p_defense = sub.add_parser("defense", help="Read-only self and host security audit (GOD Goal slice 5 / DEFEND)")
    p_defense.add_argument("--json", action="store_true", help="Print the full report as JSON")

    p_build = sub.add_parser("build", help="Build a small project and verify its tests (GOD Goal slice 6 / BUILD)")
    p_build.add_argument("goal", nargs="?", default="", help="Build goal text (model generates files)")
    p_build.add_argument("--from", dest="build_source", default="", help="JSON build spec file (name + files)")
    p_build.add_argument("--name", dest="build_name", default="", help="Existing build name under tmp/builds for --pack/--deploy")
    p_build.add_argument("--pack", action="store_true", help="Package a passing build into dist/ (zip + SHA-256 manifest)")
    p_build.add_argument("--deploy", dest="deploy_dir", default="", help="Deploy a passing build to <dir>/<name> with backup and smoke tests")
    p_build.add_argument("--version", default="0.1.0", help="Package/deploy version string")
    p_build.add_argument("--rollback", dest="rollback_name", default="", help="Restore newest backup for <name> under --deploy <dir>")
    p_build.add_argument("--timeout", type=float, default=30.0, help="Test timeout in seconds")
    p_build.add_argument("--debug-rounds", type=int, default=3, help="Model fix attempts on failing tests")

    p_hk = sub.add_parser("hotkey", help="Run global Win32 hotkey + push-to-talk listener")
    p_hk.add_argument("--chord", default="Ctrl+Alt+Space", help="Primary chord (fallback: Ctrl+Shift+Alt+E)")
    p_hk.add_argument("--dry-run", action="store_true", help="Bind chord and log redacted context without mic capture")

    p_mac = sub.add_parser("macro", help="List, preview, run, or export zero-token local macros")
    p_mac.add_argument("macro_action", choices=["list", "preview", "run", "export-last"])
    p_mac.add_argument("macro_name", nargs="?", default="")
    p_mac.add_argument("--param", action="append", default=[], help="Macro parameter k=v (repeatable)")
    p_mac.add_argument("--armed", action="store_true", help="Explicitly confirm desktop armed for mutating macros")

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
        "daemon": _cmd_daemon,
        "learning": _cmd_learning,
        "extension": _cmd_extension,
        "heal": _cmd_heal,
        "defense": _cmd_defense,
        "authority": _cmd_authority,
        "skills": _cmd_skills,
        "supervisor": _cmd_supervisor,
        "service": _cmd_service,
        "build": _cmd_build,
        "voice": _cmd_voice,
        "hotkey": _cmd_hotkey,
        "macro": _cmd_macro,
    }
    try:
        return dispatch[args.cmd](args)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
