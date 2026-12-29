# ELORA v2 Implementation Plan (v1.0 — Frozen, Ready for Task 1)

> **Consolidated from:** Initial plan + **GPT 6.1 Terra** (two security/rigor passes) + **Gemini Neon** (runtime practicality & UI-first sequencing).
> **For agentic workers:** Tool-agnostic — works in Antigravity (`superpowers:executing-plans` or `subagent-driven-development`), `codex exec`, or `dsh --profile headless`. Track tasks with `- [ ]` checkboxes; commit locally after every passing task via explicit `git add <exact files>` (never `git add .`).

**Goal:** Build **ELORA v2** from scratch inside `D:\Coding\active\ELORA\` — a lightweight, zero-dependency Python `3.12` stdlib AI orchestrator unifying verified free cloud gateways under a consistent persona, plain-file memory, a hardened 1-page loopback web chat, and typed, default-deny on-demand capabilities.

**Architecture:** Five small, replaceable layers — `config + persona` → `router` (HTTPS-only, no-redirect OpenAI-compatible failover, atomic disk cooldowns, best-effort deadline, metadata-only ledger) → `memory` (stdlib-first deterministic recall + optional `rg` accelerator) → `server + ui` (Host-validated, token-authenticated, CSP-hardened loopback chat) → `policy + loop + hands` (typed allowlisted capabilities, zero arbitrary shell in core, minimal-env subprocesses, lazy plug-ins). Minecraft, media editing, and browser control remain strictly optional Task 8 plug-ins.

**Tech Stack:** Python `3.12` stdlib (`urllib.request`, `http.server.ThreadingHTTPServer`, `json`, `subprocess`, `pathlib`, `re`, `secrets`, `threading`, `hashlib`, `time`, `unittest`), optional `rg`, static external HTML/CSS/JS (zero Vite, React, Tauri, Electron, Node requirement, or vector DB).

**Spec:** [`D:\Workspace\handoffs\ELORA-V2-ARCHITECTURE.md`](file:///D:/Workspace/handoffs/ELORA-V2-ARCHITECTURE.md) · Audit: [`D:\Workspace\handoffs\api-keys-live-audit-2026-12-28.md`](file:///D:/Workspace/handoffs/api-keys-live-audit-2026-12-28.md)

---

## Global Constraints & Honest Boundaries

- **Root & app-controlled write scope:** Project lives in `D:\Coding\active\ELORA\`. Application-controlled temp/cache/bytecode writes stay on `D:\` (`PYTHONDONTWRITEBYTECODE=1`, `TEMP`/`TMP` on `D:\`). *(Honest limit: we do not claim control over all OS, browser, or external-tool writes to `C:`.)*
- **Resource targets (measured, not assumed):** `<50 MB` Python core RAM and `<20 MB` UI server overhead (specify total server process working set vs incremental overhead; report browser and child process-tree peak separately). Zero background daemons at boot; zero optional plug-in imports during plain chat.
- **Dependencies:** Zero third-party pip/npm packages for Tasks 1–7. All offline tests pass with no network, no credentials, no `Node`, and no `rg`. (`node --check` is optional dev-only.)
- **Cost & privacy policy:** Every lane carries `enabled`, `billing_verified_at` (dated manual check, **not** a zero-cost guarantee), `data_policy_reviewed`, and `allowed_data_categories`. Unverified lanes stay disabled. No bypass flag (`allow_unreviewed`) exists on the public `Router.ask` interface.
- **Credentials:** Read into process memory solely for the intended provider `Authorization` header — never printed, logged, committed, passed to child subprocesses, or exposed to model context/tools.
- **Security boundary:** `memory/persona.md` is a consistent instruction, **not** a security boundary. Provider responses, recalled memory, web content, and tool output are all **untrusted input**. Authorization lives strictly in `elora/policy.py`.
- **Out of scope for core:** No arbitrary `shell_run(cmd: str)` or interpreter execution, no permanent deletion, no public `git push`, no spending, no autonomous installs/downloads, and no unattended browser control.
- **Private memory commit scope:** Ignore `memory/profile.md`, `memory/decisions.md`, `memory/notes/`, `memory/ledger.jsonl`, and `memory/.cooldowns.json` by default in `.gitignore`; commit only `*.example.md` templates.
- **Honest limitations documented:**
  - *Deadlines (MVP):* best-effort overall deadline checked before and between bounded attempts (socket timeouts cannot guarantee hard cutoffs during DNS resolution or slow trickle; hard cutoff requires a killable worker process later).
  - *Same-user threat:* loopback Host/Origin/token checks stop browser-origin & DNS-rebinding attacks, **not** a malicious process running as the same Windows user.
  - *Deduplication:* `action_id` prevents duplicate execution within one run only — **not** crash-safe exactly-once execution across restarts.
  - *Path checks & `tests.run`:* reduce accidental/injection risk, **not** a kernel OS sandbox (TOCTOU races possible; `python -m unittest` runs repo code unsandboxed).
  - *Safe writes:* temp-file-and-replace overwrites a target file / replaces its directory entry — document overwrite & backup behavior instead of claiming absolute "no permanent deletion".
  - *`<think>` stripping:* best-effort formatting cleanup, **not** a confidentiality guarantee.
  - *Secret globs & config checks:* defense in depth alongside strict schemas, explicit secret-root exclusions, and staged diff review.

---

## Hardened Review Focus (All Pinned to Tests)

1. **Outbound HTTP credential protection:** HTTPS-only `base_url` (reject embedded credentials, fragments, unexpected query strings), automatic redirects **disabled** (3xx = provider failure, credentials never follow redirects), strict `extra_headers` allowlist (reject `Authorization`, `Host`, `Cookie`, `Proxy-Authorization`, `Content-Length`, `Transfer-Encoding`), and explicit proxy policy (`ProxyHandler({})` by default — ignore env proxies unless explicitly opted in). *(Task 2)*
2. **Thinking models, malformed JSON & oversized responses:** Per-lane `max_tokens` (`fast: 1024`, `coding: 2048`, `reasoning: 3072`, `vision: 1024`), best-effort `strip_thinking` (test malformed/unclosed/nested/literal `<think>` tags without discarding valid text), empty/`None` content without valid `tool_calls` → soft failure + failover, `max_response_bytes` cap (`1 MB` default), content-type/JSON-shape/finish-reason checks, exact verbatim `model` string forwarding. *(Task 2)*
3. **Cooldown persistence, clocks & failover approval:** Use `time.monotonic()` for in-process durations; epoch `time.time()` **only** for persisted `memory/.cooldowns.json` (atomic temp-replace, clamped expiry, handle corrupted file & clock skew, documented multi-CLI last-write-wins behavior). Enforce `RequestPolicy(approved_providers, allowed_data_categories)` so memory/images/tools never silently escalate to an unapproved provider; list **all** eligible failover providers before first transmission. *(Tasks 2 & 3)*
4. **Metadata-only ledger + rotation:** Under `threading.Lock`, log only `{ts, request_id, lane, provider, model, outcome, latency_ms, attempts}`. Rotate at `ledger_max_bytes` with fixed backup count (`ledger_max_backups`); fail gracefully without losing reply if ledger is full/unavailable. `redact_secrets` (known loaded keys + prefixes) stays defense-in-depth on local diagnostics. *(Task 2)*
5. **Loopback UI DNS-rebinding & bounds:** Validate exact `Host` on **every** route (`GET /`, `/style.css`, `/app.js`, `/api/status`, `/api/chat`, `/api/shutdown`). Require exact `Origin`, `X-Elora-Client: ui`, and **per-launch random token** on all `/api/*` routes (including `/api/status`). No CORS, reject unexpected methods (`405`), strict CSP with external `/app.js` & `/style.css` (no inline scripts/styles), `textContent` only, bounded threads, session count, idle session TTL, request duration, body size (`64 KB`), and history bytes/turns. *(Task 5)*
6. **Subprocess minimal environment allowlist:** Replace blacklists (`scrub_env`) with **`minimal_child_env(policy)`** — allowlist only required Windows vars (e.g., `SYSTEMROOT`, `WINDIR`) + `D:` temp paths + `PYTHONDONTWRITEBYTECODE=1`. Never inherit provider keys or full parent `PATH`. Use absolute executable path, `shell=False`, fixed `cwd`, timeout, output cap, and process-tree cleanup. Applies to optional `rg`, `tests.run`, and future plug-ins. *(Tasks 4, 6, 7)*
7. **Typed capabilities, path containment & `action_id` binding:** Zero generic shell in core. `files.archive` and `tests.run` remain **denied** in v1 while approval is unimplemented (tested via test-only authorization seam, never a production bypass). Generate `action_id` in trusted app code bound to `(capability, canonical_args_hash)`; reject reuse with different args. Path checks allow intentional containment (`writable_roots` inside `allowed_roots`) and block drive-relative (`C:foo`), UNC (`\\server\share`), device paths (`\\?\`, `\\.\`), ADS (`file:stream`), `..`, symlinks/junctions, non-regular files, and secret roots. *(Tasks 6 & 7)*
8. **Defined `--no-memory` & untrusted recall:** `--no-memory` keeps `persona.md`, omits `profile.md` & recalled notes, and persists no conversation. Recall treats retrieved text as untrusted data with path attribution, char cap (`4,000`), safe filenames, explicit encoding/case semantics (fall back to stdlib when `rg` parity cannot be guaranteed). *(Task 4)*

---

## File Map (One Responsibility Per File)

- `config/lanes.json` — ordered lanes with `enabled`, `billing_verified_at`, `data_policy_reviewed`, `allowed_data_categories`, `supports_tools`, `capabilities`, `max_response_bytes`, `allow_env_proxy`, `extra_headers` (zero keys)
- `config/policy.json` — `allowed_roots`, `writable_roots`, `archive_root`, `secret_roots`, `blocked_secret_globs`, `cooldown_s`, `max_cooldown_s`, `request_deadline_s`, `max_loop_steps`, `max_tool_output_chars`, `lane_max_tokens`, `ledger_max_bytes`, `ledger_max_backups`, `server_limits`
- `memory/` — `persona.md` (tracked), `*.example.md` (tracked), private `profile.md`/`decisions.md`/`notes/`/`ledger.jsonl`/`.cooldowns.json` (gitignored)
- `elora/config.py` — strict validated dataclasses, URL/header checks, `resolve_key`
- `elora/persona.py` — builds trusted system message (`persona.md` + optional `profile.md` + optional 1 skill)
- `elora/router.py` — `NoRedirectHandler`, `redact_secrets`, `strip_thinking`, atomic `CircuitBreaker`, `RequestPolicy`, `Router.ask`, locked rotating metadata `Ledger`
- `elora.py` — single CLI (`lanes`, `doctor`, `ask`, `chat`, `recall`, `memory`, `serve`, `run`, `check`)
- `elora/memory.py` — stdlib-first deterministic `recall` (optional parity-checked `rg` accelerator), `append_decision`, `append_note`, inspect/archive helpers
- `elora/server.py` + `ui/{index.html,style.css,app.js}` — hardened `ThreadingHTTPServer` loopback chat (`127.0.0.1:8765`, external CSS/JS, strict CSP, Host on all routes, token on all `/api/*`, bounded sessions/threads)
- `elora/policy.py` — `GateDecision`, `authorize_capability`, Windows path validator, `minimal_child_env`
- `elora/hands/{registry.py,files.py,tests_runner.py}` — lazy allowlisted operations (`files.read`, `files.write`, `files.archive`, fixed-template `tests.run`)
- `elora/loop.py` — bounded loop with trusted `action_id` + canonical args hash deduplication
- `elora/hands/{media.py,browser.py,vision.py,minecraft.py}` — optional Task 8 plug-ins (separate mini-plan each)
- `tests/test_{config,router,memory,server,policy,loop}.py` — offline `unittest` suite (0 network, 0 creds, 0 Node, 0 `rg`)

---

### Task 1 (M1a): Bootstrap Repo, Strict Config, Policy & Persona

**Files:** `.gitignore`, `config/{lanes,policy}.json`, `memory/{persona.md,profile.example.md,decisions.example.md}`, `elora/{__init__,config,persona}.py`, `tests/test_config.py`

**Interfaces:**
- `LaneTarget(provider, base_url, key_env, model, timeout_s, enabled=False, billing_verified_at=None, data_policy_reviewed=False, allowed_data_categories=("chat",), supports_tools=False, capabilities=("chat",), max_response_bytes=1048576, allow_env_proxy=False, extra_headers={})`
- `Policy(allowed_roots, writable_roots, archive_root, secret_roots, blocked_secret_globs, cooldown_s, max_cooldown_s, request_deadline_s, max_loop_steps, max_tool_output_chars, lane_max_tokens, ledger_max_bytes, ledger_max_backups, server_limits)`
- `validate_provider_url(url) -> str` *(HTTPS only; rejects embedded creds, fragments, unexpected query strings)*
- `validate_extra_headers(headers) -> dict[str, str]` *(strict allowlist; rejects `Authorization`, `Host`, `Cookie`, `Proxy-Authorization`, etc.)*
- `load_lanes(path)`, `load_policy(path)` *(allow intentional containment `writable_roots` inside `allowed_roots`; reject ambiguous/non-`D:\` writable roots)*
- `resolve_key(key_env) -> str | None`
- `build_system_prompt(persona_path, profile_path=None, skill_text="", include_memory=True) -> str`

- [ ] **Step 1:** `git init` and write `.gitignore` (ignoring private memory `profile.md`, `decisions.md`, `notes/`, `ledger.jsonl`, `.cooldowns.json`, `*.env`, `*.key`, `tmp/`, `__pycache__/`, `*.pyc`).
- [ ] **Step 2:** Write failing `tests/test_config.py` (HTTP URL rejected, embedded-cred URL rejected, query/fragment rejected, forbidden `extra_headers` rejected, containment `writable_roots ⊂ allowed_roots` accepted, `C:\` writable root rejected, ambiguous root rejected, `--no-memory` keeps persona & drops profile).
- [ ] **Step 3:** Run `python -m unittest tests/test_config.py -v` → FAIL.
- [ ] **Step 4:** Implement `config/`, `memory/`, `elora/config.py`, `elora/persona.py` (all audited lanes default `enabled: false`, `billing_verified_at: null`, `data_policy_reviewed: false` until manually flipped).
- [ ] **Step 5:** Run tests → `OK`. Explicit `git add` + commit: `feat(m1a): bootstrap strict config, URL/header validation, and persona`.

---

### Task 2 (M1b): Hardened Router, Atomic Cooldowns & Rotating Metadata Ledger

**Files:** `elora/router.py`, `tests/test_router.py`

**Interfaces:**
- `RequestPolicy(approved_providers: frozenset[str], allowed_data_categories: frozenset[str])`
- `redact_secrets(text: str, extra_secrets: tuple[str, ...] = ()) -> str`
- `strip_thinking(text: str) -> str`
- `RouterResult(ok, text, tool_calls, provider, model, outcome, latency_ms, attempts, fallback_from, error_code)`
- `CircuitBreaker(cooldown_s, max_cooldown_s, state_path=None, max_entries=64, clock=time.time)` *(atomic temp-replace write, clamps corrupted/future timestamps, handles invalid JSON & clock skew)*
- `MetadataLedger(path, max_bytes, max_backups)` *(thread-locked append + rotation; non-fatal fallback if full/unwritable)*
- `Router(lanes, policy, key_fn=resolve_key, http_fn=None, ledger=None, breaker=None)` with `.eligible_targets(lane, request_policy, tools=None) -> list[LaneTarget]` and `.ask(messages, lane, request_policy, tools=None, max_tokens=None, timeout_s=None, deadline_s=None) -> RouterResult` *(NO `allow_unreviewed` parameter)*

- [ ] **Step 1:** Write failing `tests/test_router.py`:
  - Redirect (`302`) treated as failure — **credentials never sent to redirect target** *(Review Focus #1)*
  - `ProxyHandler({})` default ignores env proxy *(Review Focus #1)*
  - Forbidden header blocked even if injected *(Review Focus #1)*
  - Unapproved provider / data-category escalation skipped *(Review Focus #3)*
  - `401`/`403`/`404`/`429`/`5xx`/timeout classified distinctly + longer auth cooldown
  - Best-effort deadline stops failover using `time.monotonic()`
  - Oversized response (`>max_response_bytes`), bad content-type, malformed JSON fail over
  - Empty `content` without `tool_calls` fails over; valid `tool_calls` with empty content passes
  - `strip_thinking` handles normal, malformed, unclosed, nested, and literal `<think>` tags without losing valid final text
  - `supports_tools=False` skipped when `tools` present; exact `model` string forwarded verbatim
  - Atomic cooldown persists across instances, clamps absurd timestamps, recovers from corrupt JSON
  - Metadata ledger under concurrent threads writes **only** `{ts, request_id, lane, provider, model, outcome, latency_ms, attempts}`, rotates at `max_bytes`, and survives unwritable path
- [ ] **Step 2:** Run to FAIL → **Step 3:** Implement `elora/router.py` → **Step 4:** Run to `OK` → **Step 5:** Explicit `git add` + commit: `feat(m1b): hardened HTTPS router, no-redirect, atomic cooldowns, metadata ledger`.

---

### Task 3 (M1c): `elora.py` CLI, `doctor` & Baseline Recording

**Files:** `elora.py`

**Interfaces:** `lanes`, `doctor`, `ask "<prompt>" [--lane ...] [--no-memory]`, `chat [--lane ...] [--no-memory]`, `check`.
- `ask`/`chat` print **all eligible failover providers** before transmitting the first request.
- `--no-memory` keeps `persona.md`, omits `profile.md`/recalled notes, and persists zero conversation state.
- `doctor` reports Python/Git version, optional `rg`, `D:` free GB, baseline RAM (working set & private bytes), active cooldowns, key presence (`YES`/`NO` only). Never claims `C:` was untouched.

- [ ] **Step 1:** Implement `elora.py` (UTF-8 safe on PowerShell 5.1, clean exit codes, Ctrl+C safe).
- [ ] **Step 2:** Run `python elora.py doctor`, `python elora.py lanes`, `python elora.py check` (all offline).
- [ ] **Step 3:** *(Separately approved live smoke test)* Flip chosen reviewed lane(s) in `config/lanes.json`, run `ask` with explicit approval notice, measure cold/warm startup (3 runs) & idle/peak RAM, verify 1 metadata-only row in `ledger.jsonl`.
- [ ] **Step 4:** Explicit `git add elora.py` + commit: `feat(m1c): add CLI, doctor diagnostics, and failover notice`.

---

### Task 4 (M2): Stdlib-First Memory & Optional Parity-Checked `rg`

**Files:** `elora/memory.py`, modify `elora.py` (`recall`, `memory list|archive`), `tests/test_memory.py`

**Interfaces:**
- `append_decision(memory_dir, title, detail, date_str=None) -> Path`
- `append_note(memory_dir, topic, body, allow_overwrite=False) -> Path` *(safe filename, size cap, collision check)*
- `recall(memory_dir, query, limit=10, max_file_bytes=262144, use_rg=True, policy=None) -> list[dict]` *(stdlib fixed-string baseline; optional `rg` called with `minimal_child_env`, absolute path, `shell=False`, timeout, output cap; falls back to stdlib when `rg` missing or Unicode case-folding/line parity cannot be guaranteed; excludes ledger, `.cooldowns.json`, hidden dirs, binary files, symlinks/junctions, and paths outside `memory_dir`; wraps results as untrusted data)*

- [ ] **Step 1:** Write failing `tests/test_memory.py` (roundtrip, malformed UTF-8, oversized file skipped, `../` topic blocked, overwrite refused, symlink/junction skipped, injection text quoted as data, stdlib works with `rg` absent).
- [ ] **Step 2:** Run to FAIL → **Step 3:** Implement → **Step 4:** Run to `OK` → **Step 5:** Explicit `git add` + commit: `feat(m2): stdlib-first bounded memory with optional rg accelerator`.

---

### Task 5 (M3 — Visual Payoff Early): Hardened Loopback Web Chat (`127.0.0.1:8765`)

**Files:** `elora/server.py`, `ui/{index.html,style.css,app.js}`, modify `elora.py` (`serve [--port 8765]`), `tests/test_server.py`

**Security & Bounds Contract:**
- Bind strictly to `127.0.0.1` (non-loopback refused).
- Validate exact `Host` (`127.0.0.1:<active_port>`) on **every** route including `GET /`, `/style.css`, `/app.js`, and `/api/*` (stops DNS rebinding before HTML/token bootstrap!).
- Generate random per-launch token (`secrets.token_urlsafe(32)`, never in URLs/logs); serve token to same-origin bootstrap HTML **only after** `Host` passes.
- Require exact `Origin`, `X-Elora-Client: ui`, and `X-Elora-Token` on **all** `/api/*` routes (including `/api/status`, `/api/chat`, `/api/shutdown`).
- Zero CORS headers; reject unexpected HTTP methods (`405`); fixed static allowlist only (`/`, `/style.css`, `/app.js`).
- Strict CSP compatible with external `/app.js` & `/style.css` (zero inline `<script>` / `<style>`!), `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`.
- Bounded `max_threads`, `max_sessions`, `session_idle_ttl_s`, `max_history_turns`, `max_history_bytes`, `Content-Length <= 65536`, read timeout.
- `ui/app.js` uses `textContent` only (never `innerHTML`). Generic error codes only (no stack traces/env).

- [ ] **Step 1:** Write failing `tests/test_server.py` (malicious `Host` on `GET /` & static assets → `403`, missing/wrong `Host`/`Origin`/token/`X-Elora-Client` on `/api/status` & `/api/chat` → `403`, unexpected method → `405`, `>64 KB` body → `413`, malformed JSON → `400`, path traversal → `404`, CSP header present & zero inline scripts, bounded session eviction & idle TTL, clean `/api/shutdown`).
- [ ] **Step 2:** Run to FAIL → **Step 3:** Implement `server.py` + `ui/*` (dark clean UI, live `provider · model · ms · failover` pill, lane selector, `No-memory` toggle, New Chat, Stop Server button) → **Step 4:** Run `python -m unittest tests/test_server.py -v` (optional dev-only: `node --check ui/app.js`); live browser smoke check measuring total server process working set separately from browser → **Step 5:** Explicit `git add` + commit: `feat(m3): Host/token/CSP hardened loopback web chat`.

---

### Task 6 (M4a): Typed Capabilities, Windows Path Validator & Minimal Child Env

**Files:** `elora/policy.py`, `tests/test_policy.py`

**Interfaces:**
- `GateDecision(status: str, capability: str, reason: str, approval_id: str | None = None)` *(`"allow" | "deny" | "approval_required"`; v1 treats `"approval_required"` as fail-closed deny)*
- `authorize_capability(capability, args, policy) -> GateDecision` *(default-deny; `files.archive` & `tests.run` return `approval_required`; `public_push`/`spending`/`download`/`shell` return `deny`)*
- `validate_path(path, roots, policy) -> GateDecision` *(path-aware containment; allows `writable_roots` inside `allowed_roots`; rejects drive-relative `C:foo`, UNC `\\host\share`, device paths `\\?\`/`\\.\`, ADS `file:stream`, `..`, symlinks/junctions, non-regular files, and explicit `secret_roots` + defense-in-depth `blocked_secret_globs`)*
- `minimal_child_env(policy) -> dict[str, str]` *(allowlist ONLY required Windows vars + `D:` temp paths + `PYTHONDONTWRITEBYTECODE=1`; never inherits provider keys or full parent `PATH`)*

- [ ] **Step 1:** Write failing `tests/test_policy.py` covering every path edge case, unknown/denied/approval-required capability, secret root exclusion, and `minimal_child_env` allowlist proof.
- [ ] **Step 2:** Run to FAIL → **Step 3:** Implement → **Step 4:** Run to `OK` → **Step 5:** Explicit `git add` + commit: `feat(m4a): typed capability policy, Windows path checks, and minimal child env`.

---

### Task 7 (M4b): Lazy Typed Hands & Bounded Loop (Zero Arbitrary Shell)

**Files:** `elora/hands/{__init__.py,registry.py,files.py,tests_runner.py}`, `elora/loop.py`, modify `elora.py` (`run "<goal>" [--hands files]`), `tests/test_loop.py`

**Core Capabilities:**
- `files.read` (inside `allowed_roots`, bounded size, excludes `secret_roots`)
- `files.write` (inside `writable_roots`, bounded size, temp-file-and-replace with documented overwrite policy & temp cleanup)
- `files.archive` (`approval_required` → **denied in v1**, tested via test-only authorization seam)
- `tests.run` (`approval_required` → **denied in v1**; fixed absolute `sys.executable -m unittest`, `shell=False`, fixed `cwd`, `minimal_child_env`, timeout, output cap, process-tree cleanup; tested via test-only seam; documented as unsandboxed repo code execution)

**Interfaces:**
- `ToolSpec(capability, risk, schema, run)`
- `HandRegistry.schemas_for(groups)` *(`[]` for plain chat; lazy imports enabled hands only)*
- `HandRegistry.execute(capability, args, policy, auth_fn=authorize_capability, run_state=None)` *(trusted code generates `action_id` bound to `(capability, canonical_args_hash)`; rejects reuse with different args; never replays executed side effect on failover; state lives for duration of run only — NOT crash-safe exactly-once)*
- `run_goal(goal, router, registry, policy, request_policy, enabled_groups, system_prompt)` *(bounds steps, calls, elapsed monotonic time, `4,000`-char output, context size; treats tool output as untrusted data)*

- [ ] **Step 1:** Write failing `tests/test_loop.py` (`0` schemas on plain chat, disabled hand denied, `files.archive` & `tests.run` denied in production path, trusted `action_id` blocks replay & arg-mismatch, output truncated at `4,000`, step/time budget halts loop, `minimal_child_env` applied, tool output cannot grant permissions).
- [ ] **Step 2:** Run to FAIL → **Step 3:** Implement → **Step 4:** Run to `OK` → **Step 5:** Explicit `git add` + commit: `feat(m4b): lazy typed hands, trusted action_id, and bounded loop`.

---

### Task 8 (M5 — Optional Plug-Ins, Separate Mini-Plan Each After 7 Days Daily Use)

*(Each plug-in gets its own threat check, dependency pin, license check, `D:\` download-size estimate before pulling, separate subprocess with `minimal_child_env`, timeouts, and zero import during plain chat.)*

- [ ] **`media`:** `ffmpeg 8.1.2` + cached `faster-whisper-base` + `Pillow` (explicit input/output paths, no arbitrary shell).
- [ ] **`browser`:** `vercel-labs/agent-browser` (`~10 MB` DL) over Brave `--cdp 9222` (`D:\Developer\BraveAgentProfile`), closed after use; explicit approval for logins/posts.
- [ ] **`vision`:** on-demand frame/screenshot → privacy-approved multimodal `vision` lane only.
- [ ] **`minecraft`:** optional `Mineflayer` bridge (separate side project).
- [ ] **Phone companion:** evaluate OpenUltron Android APK `v1.0.8-test` (`36.52 MiB`) or PWA on Moto Edge 60 Pro (`12 GB RAM`).

---

## Revised Release Gates (All 6 Must Pass)

- [ ] **Offline gate:** All tests pass without credentials, network access, Node, or `rg`.
- [ ] **Provider gate:** Every enabled target has manually reviewed cost & privacy settings; redirects cannot leak credentials; env proxies ignored by default.
- [ ] **Browser gate:** Every route validates exact `Host` (including `GET /`); all `/api/*` routes require per-launch token + exact `Origin` + `X-Elora-Client: ui`; strict CSP with zero inline scripts/styles.
- [ ] **Execution gate:** Unknown capabilities fail closed; `files.archive` & `tests.run` cannot execute in v1 without future interactive approval; subprocesses use `minimal_child_env`.
- [ ] **Budget gate:** Documented measurements cover idle/peak RAM (server vs browser vs child tree separately), sessions, threads, response sizes, and cold/warm startup.
- [ ] **Honesty gate:** Docs distinguish best-effort controls from OS isolation, hard deadlines, zero-cost guarantees, and crash-safe exactly-once execution.

*Note before starting Task 1:* Inspect `D:\Workspace\handoffs\ELORA-V2-ARCHITECTURE.md` and `api-keys-live-audit-2026-12-28.md` locally when populating `config/lanes.json` (verifying slugs live before flipping any lane to `enabled: true`).
