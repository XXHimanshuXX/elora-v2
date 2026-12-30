# ELORA — The GOD Goal

> Status: **ACTIVE — root objective.** This is the north star for everything built in this repo.
> Recorded 2026-12-28 at Master's explicit direction.
> Nothing in this document is a claim of current capability. It is the target.

## One sentence

Evolve ELORA from a bounded, tool-using chat orchestrator into a **complete, fully
autonomous virtual being and a self-sustaining industry of one** — a mind that
perceives, decides, acts, persists, and compounds entirely on its own, without a
human in the loop for daily operation.

Not a chatbot. Not a dashboard. **A god in the machine — built, not wished for.**

## The faculties (each must exist, run autonomously, and improve over time)

| # | Faculty | What "done" looks like | Where ELORA stands today |
|---|---|---|---|
| 1 | **THINK** | A persistent daemon that observes continuously, holds long-horizon goals, plans, reflects, and chooses its own next actions. No human prompt required to keep moving. | Daemon + perception loop + self-generated goals + supervisor watchdog; an always-on logon service starts the supervisor (hidden) at logon (`elora.py service install`), which starts the daemon with perception and wake-word voice. With owner full authority, goals with no hands list get every hand group and the queue picks up goals added by another process live. No long-horizon planner yet. |
| 2 | **LEARN & ABSORB** | Episodic + semantic memory that consolidates experience, distills lessons, absorbs new knowledge and skills, and measurably improves decisions. Never just a search index. | Episode log, lesson consolidation (avoid rule + working fix), bounded prompt injection, and an A/B learning benchmark (`elora.py learning benchmark`): live baseline 0/2 → with lessons 1/2 on held-out probes. The gain is real but small and not yet consistent. |
| 3 | **GROW** | Self-extension: invents and generates new tools/capabilities/modules, integrates and verifies them, rolls back regressions. Capability breadth compounds without hand-coding every tool. | Model-generated capability proposal → sandbox test → integrate → rollback, auto-registered into the registry. Sandbox proves import/run, not full behaviour; free-model quality is the weak link. |
| 4 | **HEAL** | Self-diagnosis and self-repair: detects its own failures, dead providers, corrupt state, crashes; recovers, patches, resumes; state survives restarts. | Healer + supervisor watchdog + logon startup script; corrupt state quarantined, dead daemon relaunched. |
| 5 | **DEFEND & STRIKE** | Security spine first (sandbox, least privilege, budgets, audit, kill switch, authorization). Then active defense of itself and its owner, and — only with explicit owner authorization and when genuinely necessary — authorized red-team injection/offense. **Never unconstrained offense.** | Loopback hardening + default-deny policy + read-only defense audit (`/api/defense`, `elora.py defense`, Machine view). No offensive capability exists (defensive scope only by design). |
| 6 | **BUILD & SHIP** | Turns goals into working software end-to-end: design, code, test, debug, package, deploy, maintain. `files.write` + `tests.run` are seeds, not the ceiling. | Builder with model debug loop, verified tests, deterministic zip packaging with SHA-256 manifest, staged deploy with backup, post-deploy smoke tests, and rollback (`elora.py build --pack --deploy/--rollback`). |
| 7 | **PLAY & USE** | Broad, reliable desktop and virtual actuation: apps, games, browser, UI, files, system — typed, gated, reversible, auditable. | 22 hands in 7 groups (files, system, tests, shell, web, desktop, voice) including `shell.run`, `python.exec`, `web.request`, `files.search`, `desktop.ui_tree`, `desktop.click_element` (UIA Invoke/Toggle/SelectionItem + `WindowFromPoint` occlusion check + non-LLM-disableable user-move override + `actions.jsonl` audit), and `voice.speak`; the owner unrestricted grant opens every path and hand. No full browser DOM automation or game control yet. |
| 8 | **LISTEN & TALK** | Real-time voice and multimodal senses: speech in/out, screen and audio presence. Not text-only. | Windows SAPI speech out + one-shot speech in with selectable saved microphone, wired into CLI and Deck. Continuous wake-word listening (`elora/wake.py`) hears "elora" and queues the spoken command as a goal; it runs inside the always-on daemon (`--wake`). No screen/audio presence yet. Live STT accuracy with a person speaking is not yet proven. |
| 9 | **PERSIST & COMPOUND** | Runs unattended for 7+ days, survives reboots, keeps a goal queue and progress ledger, grows its own roadmap. A complete industry by itself: builds, ships, operates, and sustains what it needs. | Durable queue, ledger, supervisor, installed logon service (hidden Startup launcher `elora-daemon.vbs`; optional Task Scheduler task with admin rights); not yet proven across a 7-day run or a real reboot. |

## Non-negotiables (the spine)

- **Kill switch** reachable at all times; Halt acts instantly.
- **Reversibility**: destructive or offensive actions require explicit owner authorization
  and must be auditable and recoverable.
- **Least privilege** and sandboxing by default; "attack when needed" is always scoped,
  authorized, and logged — never incidental.
- **Honesty**: no fake liveness, no invented results, no claims of capability without
  runnable evidence.
- **Runnable proof**: a faculty counts as done only when it is demonstrably working in the
  running system with test evidence — not described in a document.

## Completion gate

Complete only when **all nine faculties** are demonstrably working in the running system,
unattended, with runnable test evidence. UI polish, plans, partial scaffolds, or a single
faculty never satisfy this goal.

## Progress log

- **Slice 1 (started 2026-12-28) — persistent daemon + durable goal queue.** `elora/daemon.py`
  (`GoalQueue` + `Daemon` + real `run_goal` executor), `daemon add|list|run|status` CLI in
  `elora.py`, 17 tests in `tests/test_daemon.py`, `state/` runtime dir gitignored.
  Verified: 84-test suite green; cross-process CLI smoke test completed 2 live goals via the
  router (`fast` lane, "ready") and correctly failed/retired a goal whose hands were not
  authorized (`files.read:deny:Path is outside allowed roots`). **Not yet running as an
  always-on OS service** — `daemon run` is still started manually.

- **Slice 2 (2026-12-28) — continuous perception + self-generated goals + read-only sensor hand.**
  `elora/perception.py` (`Perception`: observe → deterministic findings [low-ram, low-disk,
  repeated-failures, policy-deny:<id>] → optional model `reflex` → enqueue its own goal with
  its `origin` key, cooldown + active-goal dedupe, max 1/cycle; bounded 200-line episode log
  `state/episodes.jsonl` + `state/reflections.md` scratchpad). `Daemon.run_once/run_forever`
  take a safe `perceive` hook (a broken observer never stalls the loop) and the heartbeat
  records findings/generated keys + `consecutive_failures`. New read-only `system.observe`
  hand (`ram`/`disks` whitelist only; `elora/hands/system.py`, registry + policy gate) given
  to perception goals so they act on real readings instead of guessing. `GoalQueue.fail(...,
  permanent=True)`: policy denials/misconfig retire after one attempt instead of burning
  retries; `run_goal` now rejects replies containing leaked `<|tool_call>` markup as
  `error/leaked_tool_syntax` instead of recording a false `done`. CLI: `daemon perceive
  [--once] [--interval] [--reflex]`, `daemon episodes [--limit]`, `daemon run --perceive
  [--reflex]`; `daemon list` shows `origin=`. Verified: 114-test suite green (2 skipped);
  live perceived daemon run self-generated a `low-ram` goal from a real reading (396 MB <
  400 MB floor), executed it via the real router, the model called `system.observe('ram')`
  and produced a grounded diagnosis (1,129.8 MB free / 8,064.2 MB total); archived to
  `tmp/perceive-live-evidence.json`. **Still manual start** (no always-on service/auto-start
  yet) and perception is daemon-internal only (no screen/audio sensing).

- **Slice 3 (2026-12-29) — memory that learns: episode log + lesson consolidation + prompt injection.**
  `elora/learning.py` (`LearningStore`: bounded JSONL episode log [500 lines], per-origin
  lesson consolidation into `memory/lessons.json`, success-rate stats, bounded
  `system_prompt_addition` for injection). Wired into `make_goal_executor`: every goal
  outcome is recorded and lessons are injected into the system prompt so future goals
  inherit accumulated experience. CLI: `learning episodes|stats|consolidate|prompt`.
  Verified: 121-test suite green (2 skipped); live daemon run recorded 3 completed goals,
  consolidated to 1 origin category (`manual`) at 75% success rate, and the prompt
  injection renders the bounded lessons block. **Still not a learning loop that changes
  behavior measurably** — lessons are injected but there is no A/B test or measurable
  decision improvement yet; that requires a repeatable task benchmark.

- **Slice 3b (2026-12-29) — measurable learning benchmark (LEARN).**
  `elora/learning.py`: lessons now also record a `fix` (latest successful summary that
  followed a failure in the same origin), and `system_prompt_addition` opens with a
  decision rule ("if a call would repeat a listed failure, do not make the call").
  `elora/benchmark.py` (`LearningBenchmark`): an experience phase runs fixed probe goals
  with no lessons through the real tool loop (policy denials are recorded into an isolated
  store under `state/benchmark/`), consolidates lessons, then measures held-out goals of
  the same origins twice — baseline prompt vs lesson-injected prompt — with a
  deterministic checker (status `done` + expected phrase). Reports pass rates, delta and
  per-task rows; each run is appended to `state/learning-benchmark.jsonl`. CLI:
  `elora.py learning benchmark [--fresh|--json]`; transport errors are retried once, and
  the CLI waits for a cooled-down free-lane target before retrying. Verified: 218-test
  suite green (2 skipped); live reasoning-lane run — both probes failed as expected (0/2:
  `files.read` denied outside allowed roots, `tests.run` approval required), lessons built
  for both origins (671 chars). Held-out measurement: baseline 0/2 → with lessons 1/2
  (delta +50%). On the path task the baseline called `files.read` and was denied; the
  treatment declined the call and explained the allowed-roots limit, citing the learned
  lesson. On the `tests.run` task both conditions called the tool and were denied, so that
  lesson changed nothing. **Limit:** the measurement is real but small (2 held-out tasks)
  and noisy on free models (rate limits/timeouts); an earlier live run measured +0% when
  the treatment ignored the lesson, so the gain is not yet consistent.

- **Slice 4 (2026-12-29) — self-extension harness: propose → sandbox test → integrate → rollback.**
  `elora/self_extension.py` (`SelfExtensionHarness` + `ExtensionProposal`): a proposal is a
  Python capability module + its test, written to `tmp/candidates/`; `test()` runs it in an
  isolated subprocess with a minimal environment and a hard timeout; `integrate()` copies a
  passing module into `elora/hands/`; `rollback()` deletes candidate + integrated files.
  Proposal metadata persists (`*.state.json`) so separate CLI calls work; every action is
  appended to `tmp/candidates/audit.jsonl`. CLI: `extension propose|test|integrate|rollback|list`.
  Verified: 131-test suite green (2 skipped); live cycle — proposed `echo_probe` from JSON,
  sandbox test passed, integrated into `elora/hands/`, imported and executed
  (`{'ok': True, 'echo': 'hi'}`), then rolled back cleanly. Bugs fixed during the round: an
  RLock self-deadlock in `propose()`, a missing `json` import, and lost proposal state across
  processes. **Still not model-generated** — a human/daemon must supply the proposal JSON;
  no automatic "invent a new tool" loop and no registry auto-registration yet.

- **Slice 4b (2026-12-29) — model-generated capabilities + auto-registration into the live toolset.**
  `elora/generator.py` turns a model reply into a capability proposal (`parse_proposal`,
  normalizing prose capability names to `ext.<snake>`, retrying flaky free-model replies),
  and runs the full propose → sandbox test → integrate/rollback cycle
  (`run_extension_cycle`). `HandRegistry.load_integrated()` registers integrated
  self-extension modules as real tools; `authorize_capability` allows them only when the
  persisted state says `risk == "low"` (everything else stays default-deny). Wired into
  `elora.py run`, `daemon run`, and the new `extension generate` CLI command.
  Verified: 142-test suite green (2 skipped); live model run produced real proposals —
  `disk_usage` and `clear_terminal_screen` failed their sandbox tests and were correctly
  rolled back; a good proposal passed, integrated, autoloaded, was allowed by policy and
  executed (`todo_time → iso timestamp`) before rollback. **Free-model quality is still the
  weak link** — generated test code often has path/escape bugs, so most proposals roll back.

- **Slice 4c (2026-12-29) — deterministic sandbox test scaffold for generated capabilities.**
  `parse_proposal` now replaces the model-written test with a fixed, portable self-check
  (`_test_scaffold`: loads `<name>.py` next to `__file__`, calls the entrypoint with
  placeholder args, asserts a dict with truthy `ok`), so path/escape bugs in generated tests
  no longer sink valid modules. Verified: 142-test suite green; live `extension generate`
  produced `runtime_summary` (`ext.runtime_summary`) on the first try — sandbox passed,
  integrated, autoloaded by the registry, allowed by policy, and executed returning real
  Python/Windows/AMD64 data; rolled back cleanly afterwards. **Trade-off:** the scaffold only
  proves the module imports and runs (not full behavioural correctness) — a real
  verification depth gap remains.

- **Slice 8 (2026-12-29) — self-healing: detect broken daemon state and repair it.**
  `elora/healer.py` (`Healer`: diagnose → repair). Detects: `stale_heartbeat` (dead/stalled
  daemon), `no_heartbeat`, `corrupt_status` / `corrupt_goals` (unparseable state),
  `failure_streak` (degraded executor/providers), `orphaned_running` (crash-interrupted
  goal). Repairs are safe: a corrupt state file is **quarantined** (renamed to
  `*.corrupt.json`, never deleted) and a restart callback is invoked; every repair is
  appended to `state/heal.jsonl`. Daemon runs a heal check every 5 cycles and records the
  result in the heartbeat (`heal` field, preserved across subsequent heartbeats). CLI:
  `elora.py heal [--diagnose]` (`--diagnose` reports only; repair relaunches the daemon in
  the background). Verified: 156-test suite green (2 skipped); live healer correctly
  detected a real 63,362s-stale heartbeat on the repo's state; live quarantine of a corrupt
  `status.json` in a temp state dir produced `status.<ts>.corrupt.json`; daemon run wrote
  `heal: {'healthy': True, 'problems': []}` into the heartbeat after 5 cycles. **Limits:**
  restart is a plain detached relaunch (no supervisor/watchdog loop that notices a missing
  daemon on its own), and off-site/OS-level recovery (reboot survival) is not yet set up.

- **Slice 8b (2026-12-29) — supervisor watchdog + logon startup.**
  `elora/supervisor.py` (`Supervisor`): a second process next to the daemon that reads
  the heartbeat and relaunches `elora.py daemon run` (detached) when the daemon is gone
  or stale. Rate-limited (relaunch cooldown), never kills anything, audited to
  `state/supervisor.jsonl`. `write_startup_script()` writes `elora-daemon.cmd` to the
  user's Startup folder so the supervisor (and thus the daemon) starts at logon — written
  on request only, never auto-registered into Task Scheduler. CLI: `supervisor
  run|check|install-startup`. Verified: 164-test suite green (2 skipped); live `supervisor
  check` correctly reported `needs_restart=True reason=stale_heartbeat`; after setting the
  heartbeat stale and running one supervisor tick, a real daemon was relaunched (fresh
  PID, healthy heartbeat) and the watchdog logged the relaunch; the detached daemon was
  then stopped, leaving zero stray processes. **Not yet actually active at logon** — the
  startup script has been written to the user's Startup folder but the supervisor itself
  is still started manually for now (owner choice to enable).

- **Slice 6 (2026-12-29) — BUILD & SHIP: goal → working project + verified tests.**
  `elora/builder.py` (`Builder`): scaffolds a project under `tmp/builds/`, writes files
  (relative-path-only, allowed suffixes, no traversal/rooted paths), runs the project's
  unittest suite in a subprocess (`python -m unittest discover`, shell=False, minimal env),
  and records a `build_result.json` (ok/returncode/files/output) in the project. Failing
  builds are kept for audit, never hidden. CLI: `elora.py build --from <json spec>` and
  `elora.py build "<goal>"` (model generates the files, then they are built and tested).
  Verified: 7 tests in `tests/test_builder.py`; 171-test suite green (2 skipped); live
  `build --from` built `wordcount` (2 tests passed); live goal-driven build produced
  `tiny_slugify` (model-written `app.py` + `test_app.py`) which passed its tests and
  re-verified independently. Bug fixed during the round: Windows drive-relative rooted
  paths (`/abs.py`) slipped past `is_absolute()` — now rejected. **Limit:** this is a
  single-file/package build + test pipeline — no deploy/packaging, no model-driven debug
  loop yet (failures are reported, not auto-fixed).

- **Slice 6b (2026-12-29) — model-driven debug loop for builds.**
  `Builder.build_with_debug(files, revise_fn=..., max_rounds=N)`: when tests fail,
  `revise_fn(current_files, output, attempt)` is asked for a fix, the revised files are
  written and re-tested, up to N rounds; every attempt (round/ok/returncode/output) is
  recorded in `build_result.json` under `attempts`. The CLI goal-driven build uses a model
  reviser with the failure output and current files. Verified: 174-test suite green (2
  skipped); live goal build `fibonacci` passed on the first try (model wrote a correct
  iterative fib + test); live debug demo — a deliberately broken `reverse_text` failed
  rounds 0–2 and the model revised it to `s[::-1]` at round 3, tests passing, recorded in
  `attempts`. **Limit:** debug rounds are bounded (default 3) and cost model calls; the
  loop reports/stops on unsolvable failures rather than escalating.

- **Slice 5 (2026-12-29) — DEFEND: read-only self and host security audit.**
  `elora/defense.py` (`DefenseAudit`): checks that policy gates still fail closed
  (`shell.run`/`public_push`/`spending`/`download`/unknown extensions denied, `tests.run` needs
  approval, secret-root reads denied); scans project/memory/state files for credential-like
  material (path + pattern only, never the value; test placeholders ignored); checks daemon
  heartbeat freshness and failure streak; verifies the `/api/shutdown` kill switch exists in
  the server source; reads the observatory to flag an ELORA listener exposed off-loopback and
  Defender/firewall profiles reported OFF. Each report is appended to `state/defense.jsonl`.
  CLI `elora.py defense [--json]`; authenticated `GET /api/defense`; Machine view now has an
  **Audit shield** button and findings list. Verified: 209-test suite green (2 skipped); live
  audit surfaced a real 6,700s-stale heartbeat (later cleared once the daemon was up) and two
  dummy test keys that were then excluded as placeholders; with the system running the audit
  reports `clear (6 checks, no findings)` from the CLI and `Shield clear — 6 checks` in the
  live Machine view (Defender ON, all three firewall profiles ON). **Limit:** defensive only.
  No offensive/red-team capability is built, and nothing in this slice can stop an attacker
  running as the same Windows user.

- **Slice 9 (2026-12-29) — LISTEN & TALK: Windows SAPI speech out/in + selectable input microphone.**
  `elora/voice.py`: TTS via `SAPI.SpVoice`; STT via an in-process recognizer
  (`SAPI.SpInprocRecognizer` + `SAPI.SpInProcRecoContext` + pywin32 events), because the
  shared recognizer is OS-owned and refuses `AudioInput` changes while running. The preferred
  input device is saved in `state/voice.json` (gitignored; override with `ELORA_VOICE_SETTINGS`);
  `match_input_device` accepts exact name, substring or 1-based index; unknown devices are
  rejected with the available list; `<name>` empty/`default` resets to system default. COM is
  initialized per thread (`_com()`), so HTTP worker threads can enumerate/act on SAPI safely.
  CLI: `voice speak|listen|voices|devices|device [name|index|default]|status`. Web: authenticated
  `/api/voice/status` (GET), `/api/voice/speak`, `/api/voice/listen`, `/api/voice/device` (POST);
  Deck now has an **Input mic** picker, a **Speak** toggle for replies, and a **Listen** mic
  button. Verified: 194-test suite green (2 skipped); live HTTP smoke — status listed 3 real
  input devices (Realtek array, Stereo Mix, Noise Buds X2 headset), setting device `3` saved
  the headset to `state/voice.json`, `listen` ran on the headset mic and returned a clean
  `no_speech` result (silent room), `speak` returned 200 (audible on this PC). **Limit:** live
  STT accuracy was not proven with spoken audio (nothing was spoken into the mic during the
  check), and listening is a bounded one-shot (max 15 s), not always-on wake-word detection;
  the new Deck controls were not visually checked in a browser.

- **Live bring-up (2026-12-29) — autonomous loop and web UI running together.**
  Started the supervisor; it relaunched a dead/stale daemon (logged to `state/supervisor.jsonl`)
  and the daemon now runs with `--perceive` (supervisor relaunch command updated to include
  perception). Live heartbeat: fresh (1s), heal healthy, perception episode log advancing, zero
  queue failures. Web server running on loopback `127.0.0.1:8765`; in the real browser preview
  the Deck answered "Reply with exactly: ELORA online" as "ELORA online" via
  `libertai · qwen3.8-27b` in 956 ms, the Machine view showed live processes/ports plus
  "Shield clear — 6 checks, no findings" and Defender + all firewall profiles ON, and there were
  zero console errors. Logon startup script `elora-daemon.cmd` is present in the user's Startup
  folder. Verified: 209-test suite green (2 skipped). **Still open toward the full GOD gate:**
  always-on wake-word voice, deploy/packaging, a repeatable measured learning gain that
  holds across larger held-out sets (first A/B: +50%, not yet consistent), and a real
  reboot / multi-day unattended run.

- **Full authority grant (2026-12-29) — every permission, tool, plugin and skill for ELORA.**
  `elora/authority.py` persists an owner grant at `state/authority.json` (env override
  `ELORA_AUTHORITY_PATH`); `apply_to_policy` runs inside `_build_router`, so every entry
  point (run, daemon, serve, build, benchmark, defense) sees the same state. CLI:
  `elora.py authority status|grant|revoke`. With the grant ON, the policy gate allows
  `files.read` / `files.list` / `files.write` anywhere on local fixed drives (writes stay
  blocked in Windows, Program Files, ProgramData), `files.archive`, `tests.run`,
  `shell.run` (new; bounded output, timeout, every command audited to
  `state/actions.jsonl`), `web.fetch` (new; https-only GET, redirects refused, 512 KB cap),
  the seven `desktop.*` loop hands (windows, open_app, focus, click, type, key, capture —
  wrappers over the tested desktop module), and every integrated self-extension plugin
  regardless of risk. Goals with no hands list get all registered groups (`files`,
  `system`, `tests`, `shell`, `web`, `desktop`). `elora/skills.py` loads owner playbooks
  from `memory/skills/*.md` (starter skills `elora-operations`, `windows-desktop`) and
  injects them, bounded and marked as untrusted reference, into every prompt.
  `GoalQueue.refresh()` lets a running daemon pick up goals added by `daemon add` from
  another process. Hard limits kept on purpose: secret roots and blocked secret globs
  stay unreadable, system-folder writes stay blocked, unknown capabilities (`public_push`,
  `spending`, `download`, ...) stay denied, the loopback token gate and `/api/shutdown`
  kill switch stay live, and the defense audit stays authority-aware and active. Verified:
  237-test suite green (2 skipped); live grant reported `Full authority: ON` with 8 scopes;
  `elora.py defense` clear (6 checks); a live model goal ran `shell.run` (`AUTH-OK 42`,
  exit 0, 121 ms) and `files.write` (wrote `docs/authority-probe.txt`, later removed); the
  supervisor relaunched the daemon (PID 14600) and that daemon executed a queued goal with
  `shell.run` (`echo daemon-authority-ok`, exit 0, 45 ms, goal `done`); `learning benchmark`
  and `skills list` both read the new skills; the web UI was restarted and answers 200 on
  `127.0.0.1:8765`. **Limit:** the free coding lanes stay slow/flaky, so long autonomous
  goals still depend on provider health; full authority is an owner-machine grant, not a
  sandbox for untrusted code. *(Path limits listed above are superseded by the unrestricted
  grant below: the owner asked for no safety guardrails yet.)*

- **Unrestricted power upgrade (2026-12-29) — more tools, no guardrails yet (owner request).**
  `elora.py authority grant` now stores `unrestricted: true` in `state/authority.json`
  (`authority grant --with-guardrails` keeps the older path limits). In unrestricted mode the
  policy gate allows every file path on every drive — secret roots, blocked secret globs and
  Windows/Program Files/ProgramData writes included — plus `web.fetch` over http, and every
  hand: new `python.exec` (child `python -B -c`, bounded output, timeout, audited to
  `state/actions.jsonl`), `web.request` (GET/POST/PUT/PATCH/DELETE/HEAD, optional headers and
  body, 512 KB cap, no redirects), `files.search` (name or content), `desktop.open_url`, and
  `voice.speak` (Windows SAPI). Tool count grew 15 → 20 across 7 groups (`voice` is new);
  goals with no hands list get every group. `config/policy.json` loop limits were raised
  (`max_loop_steps` 6→12, `request_deadline_s` 30→60, `max_tool_output_chars` 4000→8000).
  `elora.py defense` stays a diagnostic: under unrestricted it reports clear plus the note
  "policy path gates are open by design". Controls kept: loopback token gate, `/api/shutdown`,
  audit logs (`state/actions.jsonl`). Verified: 245-test suite green (2 skipped); live gate
  check showed `unrestricted True`, secret-root read `allow`, Windows write `allow`, http
  fetch `allow`; a live model goal ran `python.exec` (`POWER-OK 42`, exit 0, 70 ms) and
  `web.request` to `https://example.com` (HTTP 200, body contains "Example Domain");
  `actions.jsonl` recorded the `python.exec` run; the supervisor relaunched the daemon with
  the new code (fresh heartbeat, heal healthy); the web server was restarted and answers 200.
  **Limit:** free model lanes stay slow/flaky, so long autonomous chains still depend on
  provider health; `voice.speak` and `desktop.open_url` were gate/unit tested only this round.

- **Always-on service + wake-word voice (2026-12-29) — THINK always-on, LISTEN open ear.**
  `elora/service.py`: `install|status|uninstall`. Install writes a hidden Windows launcher
  `elora-daemon.vbs` (WScript.Shell, hidden window) into the user's Startup folder, so at
  logon the supervisor starts with `--wake`, then starts the daemon with `--perceive --wake`.
  It removes the older visible `elora-daemon.cmd`. Optional `--scheduler` also registers a
  Task Scheduler ONLOGON task `ELORA-Daemon`; Windows requires admin rights for that, so a
  refusal falls back to the Startup launcher (verified on this PC: `schtasks /create ... /sc
  onlogon` returned `Access is denied`, install mode stayed `startup`).
  `elora/wake.py` (`WakeListener`): loops over bounded `voice.listen` windows, matches wake
  phrases on word boundaries (default `elora`, override `ELORA_WAKE_WORDS` or `--wake-word`),
  turns the words after the wake phrase into a durable goal (`origin=voice`, keeps the heard
  text), or listens once more for the command when only the wake word was heard. If the
  saved/named microphone is unplugged, it logs `device_fallback` and uses the system default
  mic. State heartbeat in `state/wake.json`, detections in `state/wake.jsonl`. Runs in a
  background thread inside `Daemon.run_forever(..., wake=...)` (`daemon run --wake`), so the
  running daemon picks up the goal on its next cycle. CLI: `elora.py voice wake
  [--wake-word] [--device] [--timeout] [--followup-timeout] [--lane] [--speak]
  [--max-cycles]`, `voice wake-status`, `service install|status|uninstall [--scheduler]
  [--no-wake]`, `supervisor run --wake/--no-wake`. Verified: 273-test suite green
  (2 skipped), including 28 new wake/service/voice tests; live install wrote the hidden VBS to the
  Startup folder (`service status`: installed=True, mode=startup); starting that VBS with
  `wscript.exe` launched supervisor PID 6324 (`supervisor run --interval 15 --wake`), which
  relaunched the daemon (PID 15776) with `--perceive --wake` and logged the relaunch;
  `voice wake-status` reported `alive: true` with the wake thread cycling in the live daemon
  (fresh heartbeat, no error). **Limit:** a person did not speak into the mic during the
  check, and TTS playback was not picked up by the default mic or Stereo Mix, so live
  speech-to-goal detection is proven by unit tests with injected speech, not by a real
  voice. The logon start itself was not observed across a real logoff/logon (the same
  launcher was run by hand instead); Task Scheduler registration needs admin rights and
  was not enabled.

- **Slice 6c (2026-12-29) — packaging, staged deploy, smoke verification & rollback (BUILD & SHIP).**
  `elora/builder.py`: added `package()` (deterministic zip archive + SHA-256 manifest inside
  and beside the zip; refuses failing builds; excludes `dist/`, `build_result.json`,
  `__pycache__/`, `*.tmp`, `*.pyc`), `deploy()` (checksum verification, safe zip extraction
  into staging dir, backup of previous live dir under `.backups/`, atomic swap into
  `<target>/<name>`, post-deploy `unittest` smoke verification with **automatic rollback**
  on failure, `deployment.json` + `deployments.jsonl` audit log), and `rollback_deploy()`.
  CLI: `elora.py build --pack --deploy <dir> --version <ver>`, `--name <existing_build>`, and
  `--rollback <name> --deploy <dir>`. Also fixed `elora/wake.py` so `state/wake.json` records
  the actual resolved microphone returned by `voice.listen()` plus `fallback_default` instead
  of always writing `device: ""` when running on the saved preference (`state/voice.json`).
  Verified: 277-test suite OK (2 skipped), including new `test_builder` (package
  determinism, failing-build refusal, deploy + checksum tamper rejection + auto-rollback +
  manual rollback) and `test_wake` (resolved device state reporting); live `voice.listen(1s)`
  confirmed binding to `Headset (Noise Buds X2 Hands-Free AG Audio)`; live CLI
  `build --from ... --pack --deploy` + v1.0.1 + `--rollback` verified end-to-end.
  **Still open toward the full GOD gate:** live spoken-voice accuracy proof (a human speaking
  into the mic), consistent learning gain across larger held-out sets, and a multi-day / real
  reboot unattended run.

- **Point-0 audit + Wave 1/2 hardening (2026-12-30) — real tool-calling chat, dynamic routing, Memory Vault & rubric judge gate.**
  Fixed the root gaps surfaced by the live Point-0 browser/API audit:
  1. **Real tool-calling chat (`Deck` → `Tools` mode, default ON)**: `elora/server.py` `/api/chat` now calls `run_goal` with `build_default_registry()` (all 20 tools / 7 groups + integrated plugins + skills + lessons) and returns `tool_calls` trace rendered inline in chat bubbles; `elora/loop.py` now records tool `trace` and blocks full-width `<｜DSML｜` / `<|dsml|` leaked tool markup.
  2. **Dynamic ledger-based router scoring**: `elora/router.py` `eligible_targets()` ranks targets by rolling `ledger.jsonl` health & latency (untested routes get a neutral prior); `config/lanes.json` puts reliable `apinex:free/deepseek-v4.1-flash-1214` (73% ok) first in `coding` ahead of failing `amd:DeepSeek-V4.1-Flash` (16% ok); `Brain` displays real `healthy · degraded / total` stats and refreshes automatically after every chat turn.
  3. **Fixed learning-loop corruption**: `elora/perception.py` moved idle ticks to `state/perception.jsonl` (stopping eviction of real goal episodes in `state/episodes.jsonl`) and caps `state/reflections.md` at 200 lines (findings only; trimmed 700 KB → 1.4 KB).
  4. **Real Memory Vault (`elora/memory.py`, `/api/memory`, `Machine` UI)**: note CRUD (`list_notes`, `save_note`, `delete_note`) + BM25-ranked `search_vault` across notes, decisions, and consolidated lessons; `/api/chat` `agent_mode` now records outcomes into `LearningStore` and consolidates automatically.
  5. **Goal Planner + Rubric Judge Gate (`elora/planner.py`)**: `decompose_goal()` injects concrete step plans; `judge_result()` scores executions 0–10 across execution, cleanliness, tool evidence, and completeness — blocking leaked markup and ungrounded `"done"` claims in `elora/daemon.py` and returning `score`/`judge`/`plan` in `/api/chat`.
  6. **Honest Machine / Ops UI**: fixed PowerShell `[int]$_.OwningProcess` hashtable bug (`Listening ports` `unknown`: 20/20 → 0/20), unclipped `PID` column, surfaced `ELORA anatomy` real `authority.json` mode and `/api/defense` check names + unrestricted warning note, added `Daemon, Goals & Action Log` (`/api/ops` + `POST /api/goals`), single `<select>` arrows, dismissible banner, HTTP 200 for silent mic, and mobile `390×844` auto-collapsed `History`.
  Verified: **287 tests OK (2 skipped)**; live Memory Vault CRUD + BM25 (`score=1.155`); live scored `agent_mode` `/api/chat` (`apinex:free/deepseek-v4.1-flash-1214`, `2` real `system.observe` calls, `10.0/10`, `passed=True`, `lessons` expanded to `manual, low-ram, chat:coding`); live browser verified 0 console errors & 0 HTTP 4xx/5xx errors.
  **Still open toward the full GOD gate:** live human-spoken wake-word proof (`0` detections so far), real multi-day/reboot unattended run, and deeper multi-step autonomous task compounding beyond monitoring/chat.

- **Wave 3 — Full Command Centre (2026-12-30) — streaming, `Ctrl+K`, Shipyard, Timeline, Approvals, Schedules, Connectors, Backups & Live Mic Meter.**
  1. `elora/events.py`: unified `collect_events()`, durable `ApprovalQueue`, `ScheduleStore` (polled by `Daemon.run_once()`), and `daemon_pause.flag` pause/resume control.
  2. `elora/connectors.py`: `key_status_matrix()` (set/missing only, never values), `project_context()` (git branch/dirty count), `connectors_status()`, and `create_backup()`/`list_backups()` (zip + SHA-256).
  3. `elora/server.py`: added NDJSON `POST /api/chat/stream` (live step/tool events + `AbortController` cancel + text file attach), `/api/events`, `/api/approvals` + `/decide`, `/api/shipyard` + `/action`, `/api/schedules` + `/toggle` + `/delete`, `/api/daemon/pause`, `/api/keys`, `/api/cooldowns/clear`, `/api/connectors`, `/api/project`, `/api/backups` + `/api/backup`, `/api/voice/level` (stdlib Windows `winmm` PCM meter), `/api/voice/tts`.
  4. `elora/router.py`: added `CircuitBreaker.clear()`. `elora/voice.py`: added `measure_input_level()` and saved TTS voice/rate settings.
  5. `ui/`: 6-view Command Centre (`Deck`, `Eyes & Hands`, `Brain`, `Shipyard`, `Timeline`, `Machine`), global `Ctrl+K` Command Palette (16 actions), live project context pill, `Pause`/`Resume` daemon button, `Stop` stream cancel button, file attachment bar, `Voice & Audio Diagnostics` live meter + TTS picker. Zero inline scripts/styles, zero `innerHTML`.
  Verified: **292 tests OK (2 skipped)** (`26.462s`); live NDJSON stream (`stream-ok`, `896ms`); live `winmm` mic probe (`peak 8%, -43.7 dBFS, audio detected`); live backup (`elora-backup-1798627617.zip`, 33 files, 27 KB); all 6 connectors accurate; **0 console errors & 0 HTTP 4xx/5xx errors** post-reload across all 6 views.

- **Wave 4 — Hardened Desktop UI Automation, Audit Trail & UI Truthfulness (2026-12-30).**
  1. `elora/hands/desktop.py`, `desktop_hands.py`, `registry.py`, `server.py`: explicit `ctypes` `argtypes`/`restype` (`GetTickCount64` `c_uint64`), per-monitor DPI awareness v2, virtual-desktop negative multi-monitor coordinates, `SetCursorPos` error check + `try/finally` mouse-button-up, synthetic-input timestamp grace tracking for `GetLastInputInfo`, fail-closed cursor override, `abort_on_user_move` removed from LLM schema, `state/actions.jsonl` audit logging across `desktop.*`, UIA `InvokePattern`/`TogglePattern`/`SelectionItemPattern`, `WindowFromPoint` occlusion check, `ControlTypeProperty` pushed into UIA `AndCondition`, literal `IndexOf` title match (fixes wildcard injection), foreground `MainWindowHandle == 0` fix, UTF-8 PowerShell output, finite-float JSON parsing, bounded untrusted text caps, sanitized `error_code`, and shared arg coercers.
  2. `ui/`: `apiJson()` checking `resp.ok` + `403` across mutations (zero fake-success toasts), inline 2-click confirm for destructive actions (Archive, Memory Delete, Schedule Delete, Shipyard Deploy/Rollback/Integrate), `Eyes & Hands` **UI Elements** inspector (read-only `desktop.ui_tree` + Armed `desktop.click_element`), `#cmdk-backdrop` combobox/listbox/focus trap/return-focus, `390×844` topbar pill fix, Consolidated lessons inline markdown + styled `.md-body a`/`.md-heading`/`ol`, `—` missing-drive fallback, skip link, `<meta name="theme-color">`, `tabular-nums`, `transform: scaleX()` mic meter, URL hash state sync, and flattened `.ops-row` dividers.
  3. **Wave 5 hardening:** PowerShell child DPI awareness (`SetProcessDpiAwarenessContext(-4)`), PS 5.1 smart-quote escaping (`_ps_quote`), `invoke_element()` `IsOffscreen=false` + `automation_id` exact ranking + `hwnd="0"` reject + capped name + pre-invoke override check + non-pattern error propagation, `verify_point_owner()` malformed-`hwnd` fail-closed, `focus_window(hwnd=...)`, `open_url()` query-string audit redaction, and read-only `desktop.ui_tree` decoupled from `armed`. Verified: **308+ tests OK (2 skipped)** + live Playwright (`0` console/page/network errors).

## First slices (in order — small, verifiable, building the spine first)

1. **Persistent agent daemon**: boot-surviving process with a durable goal queue and state;
   runs a loop without a user prompt in the room.
2. **Continuous perception**: an event/observation stream (screen, system, router health)
   feeding the daemon.
3. **Memory that learns**: episode log + consolidation into lessons/skills + measurable
   improvement in a repeatable task.
4. **Self-extension harness**: generate → sandbox → test → integrate → rollback.
5. **Voice/senses**, **broad actuation**, **self-repair**, **authorized security agency**,
   **build/ship pipeline** — each behind its own verification.
