# ELORA

Local-first, zero-dependency (Python stdlib) autonomous AI orchestrator and desktop command deck for Windows.

ELORA routes chat and tool-calling tasks across configured free OpenAI-compatible model gateways using live ledger-based health scoring, persists memory and goal state as plain files, exposes a hardened loopback web UI (`127.0.0.1:8765`), and runs a background daemon with continuous perception, wake-word voice listening, self-healing, packaging/deploy, and a rubric judge gate.

> **Status & honesty note:** ELORA is an actively built personal system (tracked in [docs/ELORA-GOD-GOAL.md](docs/ELORA-GOD-GOAL.md)). All modules listed below are implemented and covered by **334 unit tests (`2` skipped)** plus live Playwright visual/DOM checks (`0` console errors, `0` horizontal overflow at `1440×900` and `390×844`). **3/3 live A/B self-training cycles** are promoted (`33.3%→66.7%`, `50.0%→75.0%`, `50.0%→100.0%`), and the offline `Kokoro 82M → Vosk STT` round-trip is verified live (`1.85s`). Free-tier upstream model reliability fluctuates, live human-spoken wake-word accuracy still needs an on-mic spoken test, and a multi-day unattended soak run is still open.

---

## Requirements

- **OS:** Windows 10/11 (primary target for SAPI voice, desktop actuation, PowerShell observatory, and Startup logon launcher; core router/daemon/memory/builder code runs cross-platform).
- **Python:** 3.12+ (3.14 verified; stdlib only for the core runtime; no `requirements.txt` or Node build step).
- **Optional (Windows voice & offline neural stack):**
  - `pywin32` for Windows SAPI voice & in-process STT.
  - `kokoro-onnx` + local ONNX weights on `D:\Models\kokoro\` (`115.2 MB`, 54 voices) for **100% offline neural TTS** (runs in a short-lived child process so ONNX RAM is freed immediately after synthesis).
  - `vosk` + `D:\Models\vosk\vosk-model-small-en-us-0.15` (`67.6 MB`) + `ffmpeg` for **100% offline STT** (`1.85s` verified `Kokoro → Vosk` round-trip).
  - `edge-tts` for optional online neural TTS fallback.
  - `ffmpeg` for vocal DSP shaping (sample-rate normalized pitch shift, warmth/presence EQ, compressor, `loudnorm`).
- **Provider API keys** (set in your environment; key names only — never committed):
  - `ELORA_LIBERTAI_API_KEY`
  - `ELORA_COARENA_API_KEY`
  - `ELORA_APINEX_API_KEY`
  - `ELORA_AMD_API_KEY`
  - `ELORA_FREEMODEL_API_KEY`
  - `ELORA_FREEAI_API_KEY`
  - `OPENROUTER_API_KEY`

---

## Quick Start

```powershell
# 1. Verify environment, policy, and configured lanes (never prints key values)
python -B elora.py doctor
python -B elora.py lanes

# 2. Run the full offline test suite
python -B elora.py check

# 3. Start the hardened loopback web UI (http://127.0.0.1:8765)
python -B elora.py serve --port 8765
```

Open `http://127.0.0.1:8765` in a local browser. Static assets are served straight from `ui/` with zero build step and a strict CSP (`default-src 'none'`; no inline scripts, styles, or event handlers).

---

## Web UI (`127.0.0.1:8765`)

Six views in a single loopback page (`Presence`, `Senses`, `Mind`, `Forge`, `Life Log`, `System`) with a living **Anime/Manga × NERV/MAGI** companion stage (halftone screentone, radial speed-lines, JP/EN figure-ground state stamps, NERV caution stripes on `ARMED`, hard cel shadows, spring overshoot, `prefers-reduced-motion` support, and opt-in Web Audio SFX):

1. **Presence** — Cursor-tracking SVG mecha-cat visor (`#presence-orb`) + docked `44px` mini-ELORA with natural blinking and 8 reactive states (`offline`, `armed`, `listening`, `speaking`, `thinking`, `training`, `alert`, `idle`), `Wave` / `Test voice` / `SFX` strip, `Controls` popover, streaming multi-turn chat (`event === "tool"` live trace chips + `0–10` rubric score), saved sessions rail, `Tools` / `Stealth` / `Voice out` toggles, mic selector, file attach, and one-shot `Listen` button.
2. **Senses** — Live PNG screen capture (`2560×1440` tested), click-to-act canvas (refused until flipped from **Locked** to **Armed**), **UI Elements** inspector (`desktop.ui_tree` + `desktop.click_element` with UIA `InvokePattern`/Toggle/SelectionItem priority, `WindowFromPoint` occlusion check, overlay-window noise filter, and non-LLM-disableable mouse-move override), app launch, text/key injection, and open-window focus controls.
3. **Mind** — Live route matrix showing all 17 configured targets across 4 lanes ranked by real `memory/ledger.jsonl` reliability (`ok%`, `ok/total`, average latency), cooldown clear, and API key presence matrix.
4. **Forge** — Approvals inbox, builds & deployments (`pack`/`deploy`/`rollback` with inline confirmation), and self-extension candidates.
5. **Life Log** — Live unified event stream (`All`, `Actions`, `Goals`, `Defense`, `Heal`, `Supervisor`, `Wake`, `Deploys`), recurring schedules & watchers, connectors status, and zip + SHA-256 backups.
6. **System** —
   - **Voice & Audio Diagnostics + Voice Studio** — live mic peak meter, **`Offline STT (Vosk)`** browser `MediaRecorder` button (`POST /api/voice/transcribe`), 3-tier custom voice profiles (**`kokoro` offline 82M → `edge-tts` → `sapi-dsp`**) with pitch/warmth/presence/tempo sliders, Stop playback (`SND_PURGE`), and quiet-hours-gated autonomous speech.
   - **Autonomous Self-Training Lab** — detects real failing origins & degraded routes, triggers async A/B benchmarks (`202` + `409` lock), promotes lessons **only when held-out `delta >= 0`**, and renders 3 live SVG evolution charts (`RAM headroom`, `Episode outcomes`, `Training delta` unlocked at `3+` runs).
   - **ELORA anatomy**, **Resources & defense** (RAM, `C:`/`D:` free space, Defender/firewall posture, `Audit shield`), **Top RAM processes**, **Listening ports**, **Daemon, Goals & Action Log**, and **Memory Vault** (note CRUD + BM25 search + consolidated lessons).

---

## Architecture & Module Map

```text
elora.py                 CLI dispatcher (20 subcommands)
config/
  lanes.json             17 routes across 4 lanes (fast: 7, coding: 4, reasoning: 4, vision: 2)
  policy.json            Loop budgets, root limits, cooldowns, server limits
elora/
  router.py              HTTPS-only OpenAI-compatible failover router + dynamic ledger ranking + circuit breaker
  loop.py                Bounded Observe → Plan → Validate → Execute → Verify tool loop + DSML/markup leak guard
  planner.py             Goal decomposition (decompose_goal) + 0-10 rubric judge gate (judge_result)
  policy.py              Capability authorization gate (default-deny unless owner authority grant is active)
  authority.py           Persisted owner grant at state/authority.json (unrestricted or --with-guardrails)
  daemon.py              Durable atomic FIFO GoalQueue + Daemon loop + make_goal_executor
  perception.py          Continuous host/queue observer → state/perception.jsonl + bounded state/reflections.md
  learning.py            Goal episode log (state/episodes.jsonl) → consolidated memory/lessons.json
  benchmark.py           A/B learning benchmark comparing baseline vs lesson-injected probes
  trainer.py             Autonomous weakness detector + async regression-gated A/B self-training loop
  memory.py              Bounded recall + Memory Vault CRUD + BM25 search_vault
  skills.py              Loads owner playbooks from memory/skills/*.md into prompts
  self_extension.py      Propose → sandbox test → integrate → rollback candidate tools
  generator.py           Model-generated capability proposals with deterministic test scaffold
  builder.py             Project scaffold → unittest → model debug loop → deterministic zip/SHA-256 package → staged deploy + auto-rollback
  healer.py              Diagnoses stale/corrupt daemon state; quarantines corrupt files before relaunch
  supervisor.py          Watchdog process that relaunches a dead/stale daemon (120s heartbeat threshold)
  service.py             Windows logon service installer (hidden elora-daemon.vbs in Startup; optional Task Scheduler)
  voice.py               Windows SAPI TTS (SpVoice) + in-process STT (SpInprocRecognizer) + saved input mic
  voice_studio.py        3-tier Voice Studio (kokoro 82M → edge-tts → sapi-dsp) + ffmpeg DSP + quiet-hours autonomous speech
  offline_stt.py         Isolated subprocess Vosk offline STT wrapper (returns RAM immediately after transcription)
  wake.py                Continuous wake-word listener ("elora" → durable voice goal) + active device heartbeat
  observatory.py         Read-only Windows RAM/disk/process/listener/Defender/firewall probe
  defense.py             Read-only self & host security audit (6 checks; appends state/defense.jsonl)
  server.py              Hardened loopback HTTP server (token + Host + Origin checks, strict CSP, /api/pulse, /api/evolution)
  chats.py               Persistent saved chat history under memory/chats/
  hands/                 22 lazy-loaded tools in 7 groups
ui/                      Static HTML/CSS/JS frontend + self-hosted fonts (no build step)
tests/                   334 unittest cases (2 skipped)
```

### Registered Hands (22 tools / 7 groups)

| Group | Tools & Risk Tier |
|---|---|
| `files` | `files.read` (low), `files.list` (low), `files.search` (low), `files.write` (low), `files.archive` (approval_required) |
| `system` | `system.observe` (low — read-only RAM/disk readings) |
| `tests` | `tests.run` (approval_required) |
| `shell` | `shell.run` (high, audited), `python.exec` (high, audited) |
| `web` | `web.fetch` (medium), `web.request` (medium) |
| `desktop` | `desktop.windows`, `desktop.open_app`, `desktop.open_url`, `desktop.focus`, `desktop.click`, `desktop.ui_tree`, `desktop.click_element`, `desktop.type`, `desktop.key`, `desktop.capture` (all medium; audited in `state/actions.jsonl`; mouse-move/input override enforced on click/click_element/type/key) |
| `voice` | `voice.speak` (low) |

Integrated self-extension modules under `tmp/candidates/*.state.json` (status `integrated`) are auto-registered by `HandRegistry.load_integrated()`.

---

## CLI Reference

| Command | Purpose |
|---|---|
| `elora.py lanes` | List configured lanes/models and whether each key env var is set |
| `elora.py doctor` | Read-only environment and policy health check |
| `elora.py check` | Run the full offline `unittest` suite |
| `elora.py ask "<prompt>" [--lane L]` | One-shot routed prompt |
| `elora.py chat [--lane L]` | Interactive terminal multi-turn chat |
| `elora.py run "<goal>" [--lane L]` | Run the bounded tool-calling agent loop |
| `elora.py recall "<query>"` | Deterministic search across `memory/` |
| `elora.py memory ...` | Inspect memory files |
| `elora.py serve [--port 8765]` | Start the hardened loopback web UI |
| `elora.py daemon add\|list\|run\|status\|perceive\|episodes` | Manage the persistent goal queue and daemon (`--perceive --wake`) |
| `elora.py learning episodes\|stats\|consolidate\|prompt\|benchmark` | Inspect episodes/lessons and run the A/B learning benchmark |
| `elora.py extension propose\|test\|integrate\|rollback\|generate\|list` | Manage self-extension candidates |
| `elora.py heal [--diagnose]` | Diagnose or repair broken/stale daemon state |
| `elora.py supervisor run\|check\|install-startup [--wake/--no-wake]` | Run or configure the watchdog supervisor |
| `elora.py service install\|status\|uninstall [--scheduler] [--no-wake]` | Install/manage the hidden Windows logon launcher (`elora-daemon.vbs`) |
| `elora.py voice speak\|listen\|voices\|devices\|device\|wake\|wake-status\|status` | Windows SAPI TTS/STT, microphone selection, and wake-word listener |
| `elora.py authority status\|grant\|revoke [--with-guardrails]` | Manage owner authority grant in `state/authority.json` |
| `elora.py skills list` | List owner playbooks injected from `memory/skills/*.md` |
| `elora.py defense [--json]` | Run the 6-check read-only self and host defense audit |
| `elora.py build ["<goal>"\|--from spec.json] [--name N] [--pack] [--deploy DIR] [--version V] [--rollback N]` | Build, test, debug-loop, package (zip + SHA-256 manifest), deploy with backup/smoke-test/auto-rollback, or roll back |

### Common Workflows

**Start always-on background operation (supervisor + daemon + perception + wake voice):**
```powershell
python -B elora.py service install
python -B elora.py service status
```

**Select a Bluetooth headset microphone (saved to `state/voice.json`):**
```powershell
python -B elora.py voice devices
python -B elora.py voice device "Headset"
python -B elora.py voice wake-status
```

**Build, package, deploy, and roll back a generated project:**
```powershell
python -B elora.py build --from spec.json --pack --deploy tmp\deployed --version 1.0.0
python -B elora.py build --name my_app --pack --deploy tmp\deployed --version 1.0.1
python -B elora.py build --rollback my_app --deploy tmp\deployed
```

---

## HTTP API (`127.0.0.1` only)

All `/api/*` endpoints require `X-Elora-Client: ui` and the per-launch `X-Elora-Token` injected into `<meta name="elora-token">`; `POST` routes also require a matching loopback `Origin` header.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/status` | Lanes, targets, cooldowns, active sessions, and rolling `ledger.jsonl` health stats |
| `POST` | `/api/chat` | Chat or tool-calling `agent_mode` (returns `tool_calls`, `score`, `judge`, `plan`) |
| `GET` | `/api/sessions`, `/api/sessions/<id>` | List / load saved chat sessions |
| `POST` | `/api/sessions/archive` | Archive a saved chat session |
| `GET` | `/api/observatory` | RAM, disks, top processes, PID-resolved listening ports, Defender/firewall, anatomy |
| `GET` | `/api/defense` | 6-check read-only security audit (`findings`, `checks`, `notes`) |
| `GET` | `/api/ops` | Live daemon heartbeat, wake state, authority mode, goals queue, recent `actions.jsonl`, lessons |
| `POST` | `/api/goals` | Enqueue a goal into `state/goals.json` for the background daemon |
| `GET` / `POST` | `/api/memory` | List notes/lessons, BM25 search (`?q=`), or save a note |
| `POST` | `/api/memory/delete` | Delete a note safely under `memory/notes/` |
| `GET` | `/api/windows` | List open desktop windows |
| `POST` | `/api/screen` / `GET /api/screen/latest` | Capture and fetch latest desktop PNG |
| `POST` | `/api/action` | Execute a gated desktop action (requires Armed UI toggle) |
| `GET` | `/api/pulse` | Fast zero-PowerShell vitals & state snapshot (2s TTL/mtime cache) |
| `GET` | `/api/evolution` | Real SVG chart series from `perception.jsonl`, `episodes.jsonl`, `training_runs.jsonl` |
| `GET` | `/api/training` | Self-training status, detected weaknesses, run history, and async `running` lock state |
| `POST` | `/api/training/run`, `/api/training/toggle` | Trigger async A/B training cycle (`202` / `409` lock) or toggle scheduled auto-train |
| `GET` | `/api/voice/status` | TTS voices, STT input devices, saved preferred device |
| `GET` | `/api/voice/studio` | Custom voice profiles, active profile, autonomy settings, detected engines (`kokoro`, `edge_tts`, `sapi`, `ffmpeg_dsp`, `vosk_stt`) |
| `POST` | `/api/voice/studio/save`, `/select`, `/delete`, `/autonomy`, `/render`, `/stop` | Manage, synthesize (async playback), stop (`SND_PURGE`), and gate autonomous speech |
| `POST` | `/api/voice/transcribe` | Authenticated base64 audio upload (≤4 MB decoded) transcribed offline via Vosk |
| `POST` | `/api/voice/speak`, `/api/voice/listen`, `/api/voice/device`, `/api/voice/level`, `/api/voice/tts` | Speak text, one-shot SAPI listen (`no_speech` returns `200`), set mic, meter level, save SAPI voice |
| `POST` | `/api/shutdown` | Kill switch — stops the loopback web server |

---

## Security & Authority Model

- **Loopback only:** Server binds to `127.0.0.1` with strict `Host`, `Origin`, `X-Elora-Client`, and constant-time `X-Elora-Token` verification.
- **Strict CSP:** External scripts/styles/fonts only, zero inline HTML styles/scripts, DOM-safe rendering (no `innerHTML`).
- **Two authority modes** (`state/authority.json`, managed by `elora.py authority`):
  - **Default-deny (revoked):** Strict `config/policy.json` root/approval gates apply.
  - **Owner full authority (`authority grant`):** Defaults to `unrestricted: true` — opens all path, drive, HTTP, and registered hand gates for autonomous goals. Use `authority grant --with-guardrails` to keep secret-root/system-write limits.
- **Defense audit:** `elora.py defense` and `Machine → Audit shield` remain active diagnostics and explicitly surface unrestricted mode as a warning note.
- **Audit logs & runtime state** (gitignored under `state/`, `memory/chats/`, `memory/.cooldowns.json`, `tmp/`):
  - `state/actions.jsonl` — audited `shell.run`, `python.exec`, and `desktop.*` (`open_app`, `open_url` with redacted query strings, `focus`, `click`, `click_element`, `type`, `key`, `ui_tree`) runs
  - `state/episodes.jsonl` — goal outcomes only (separate from `state/perception.jsonl` idle ticks)
  - `state/reflections.md` — bounded findings scratchpad (200 lines max)
  - `state/wake.json` & `state/wake.jsonl` — wake listener heartbeat & detections (including resolved device and `fallback_default`)
  - `state/supervisor.jsonl`, `state/heal.jsonl`, `state/defense.jsonl` — watchdog, repair, and audit logs
  - `memory/ledger.jsonl` — metadata-only model call ledger (no prompts, no keys, no replies)

---

## Known Limits

- **Upstream free models vary:** `Router.eligible_targets()` automatically ranks healthy, faster models ahead of degraded ones using `ledger.jsonl`, but long autonomous chains still depend on external gateway availability.
- **Voice STT proof:** Device binding (`Headset (Noise Buds X2 Hands-Free AG Audio)`), fallback to system default, and wake-word cycling are live-verified; real human-spoken wake-word command accuracy still needs an on-mic spoken test.
- **Reboot / multi-day soak:** Supervisor + daemon auto-recovery has been observed across restarts via the Startup VBS launcher; a continuous 7-day unattended run has not yet been completed.
- **No browser automation / offensive tooling:** Desktop actuation uses Win32/GUI primitives only; security scope is read-only defense diagnostics.

---

## Verification

```powershell
python -B -m unittest discover -s tests -v
```

Latest verified run: **`334` tests OK (`2` skipped)** on Python 3.14 (Windows), plus `node --check ui/app.js` and live Playwright checks across desktop (`1440×900`) and mobile (`390×844`). Static security scan (`GuardrailScan`): **`88/100 (B)`** across 51 source files (only finding: the intentionally approval-gated `elora/hands/shell.py:68`). See [docs/ELORA-GOD-GOAL.md](docs/ELORA-GOD-GOAL.md) for the slice-by-slice progress log and completion gate.
