# ELORA UI Rebirth — Phase A Audit

**Status:** Phase A only. No UI, backend, or test code has been changed.
**Audit base:** `D:\Coding\active\ELORA`, source read 2026-12-31 (Asia/Kolkata), Git HEAD `1b65b4e`.
**Method:** static source inspection and asset measurement. No browser session was opened, no live server was started, and no runtime visuals are claimed. The README's Playwright and test counts are historical claims, not re-run evidence in this audit.

**Gate check:** `README.md`, `docs/ELORA-GOD-GOAL.md`, `ui/`, and `elora/` all exist. The audit therefore proceeds.

---

## 1. Ruthless teardown of the current Presence UI

### What it is today

The current UI is a six-tab dashboard — `Presence`, `Senses`, `Mind`, `Forge`, `Life Log`, `System` — with a large Anime/Manga × NERV stage inside the first tab. The tabs are defined in [ui/index.html:25–45](file:///D:/Coding/active/ELORA/ui/index.html#L25-L45). The static surface is heavy for a zero-build local control UI: `index.html` is **57.7 KB**, `style.css` is **90.2 KB**, and `app.js` is **166.0 KB**. The code is honest vanilla JavaScript and does not use `innerHTML`; the visual problem is not unsafe rendering, it is structure, state truth, and information architecture.

### Faults, each tied to source

| # | Fault | Evidence | Why it matters |
|---|---|---|---|
| F1 | **It is still a sidebar + cards + tabs dashboard.** | Six top-level tab buttons in [ui/index.html:25–45](file:///D:/Coding/active/ELORA/ui/index.html#L25-L45); CSS breakpoint set for `1180/1100/900/600/720px` in [ui/style.css](file:///D:/Coding/active/ELORA/ui/style.css#L2078-L2200). | This is the forbidden generic structure. It shows information, but it does not make the host an inhabited room. |
| F2 | **Presence is a fixed character in a box, not the room itself.** | The 260×260 SVG companion is inside `#presence-orb` (button) and `.presence-mascot-slot`; the state stamp is a separate `#state-stamp` span ([index.html:195–196](file:///D:/Coding/active/ELORA/ui/index.html#L195-L196), [index.html:345–346](file:///D:/Coding/active/ELORA/ui/index.html#L345-L346)). | The visor is identifiable as ELORA, but the rest of the interface stays unchanged around it. The room does not inherit her state. |
| F3 | **The state machine is a UI client computation, not an authoritative organism state.** | `computePresenceState()` in [ui/app.js:2906–2922](file:///D:/Coding/active/ELORA/ui/app.js#L2906-L2922) derives eight states (`offline`, `armed`, `listening`, `speaking`, `thinking`, `training`, `alert`, `idle`) from a mixture of stale pulse fields and local booleans. It has no `acting`, `healing`, and `halted` states. | Every organ cannot agree on one state. Two tabs can disagree about whether she is active. The visual state is not a backend contract. |
| F4 | **Armed in the room means the wrong thing.** | `armHands.checked` forces the display to `armed` before listening, speaking, thinking, training, or alerts in [ui/app.js:2906–2922](file:///D:/Coding/active/ELORA/ui/app.js#L2906-L2922). The checkbox text calls this “Hands ARMED” in [ui/app.js:1601–1605](file:///D:/Coding/active/ELORA/ui/app.js#L1601-L1605). Meanwhile the backend's owner grant is a separate persisted `authority.json` record loaded in [elora/authority.py:48–87](file:///D:/Coding/active/ELORA/elora/authority.py#L48-L87). | A browser-local checkbox is not the actual authority grant, and it does not stop an action already in progress. The design must expose two distinct facts: **desktop gate armed for the next action** and **persistent owner grant**. They must not share one term, colour, or icon. |
| F5 | **Halt is not an instant, always-available stop.** | “Halt” requires a first click to change `Halt` to `Confirm?`, and only the second click POSTs `/api/shutdown` ([ui/app.js:1737–1758](file:///D:/Coding/active/ELORA/ui/app.js#L1737-L1758)). After the POST, [elora/server.py:2431–2438](file:///D:/Coding/active/ELORA/elora/server.py#L2431-L2438) triggers `self.server.shutdown` on the HTTP server only. | The button is in the header, not part of the organism's state machine, and its scope is ambiguous. It can stop the web server without asserting what happens to a running daemon, goal, or desktop action. The live event state `halted` does not exist. |
| F6 | **The tool trace collapses to one row per history detail; real execution is not first-class.** | `createToolRowEl` makes a `details` row with capability, elapsed_ms, status, args/error ([ui/app.js:593–615](file:///D:/Coding/active/ELORA/ui/app.js#L593-L615)). `sendMessage` adds such rows only after it receives an NDJSON `tool` line ([ui/app.js:833–869](file:///D:/Coding/active/ELORA/ui/app.js#L833-L869)). In agent mode the server calls `run_goal` synchronously, stores the trace, and loops over it to `_emit` only after `run_goal` returns ([server.py:1834–1842](file:///D:/Coding/active/ELORA/elora/server.py#L1834-L1842)). | A long operation is a single spinner for its entire duration. Tool rows arrive as a batch at completion and lack a correlation id, start timestamp, score, and the stage that produced them. The user cannot follow `Intent → Plan → Validate → Execute → Verify → Judge` as it happens. |
| F7 | **The plan is a text blob, and the stage vocabulary is incomplete.** | `/api/chat/stream` emits `status` with `stage: planning`, then `stage: executing`, then a terminal `done` or `error` ([server.py:1772–1775](file:///D:/Coding/active/ELORA/elora/server.py#L1772-L1775), [server.py:1834](file:///D:/Coding/active/ELORA/elora/server.py#L1834), [server.py:1869–1886](file:///D:/Coding/active/ELORA/elora/server.py#L1869-L1886)). `run_goal` validates each call and executes it in a Python loop but emits no separate stage signals ([elora/loop.py:69–189](file:///D:/Coding/active/ELORA/elora/loop.py#L69-L189)). | There is no event for Intent, Validate, Verify, or Judge. The UI can display a plan list, but it cannot prove the plan was followed; a checklist over a static plan would be fake state. |
| F8 | **There is no reusable live stream; pulse is slow polling.** | `/api/chat/stream` is a POST-scoped NDJSON response for one chat ([server.py:1732–1762](file:///D:/Coding/active/ELORA/elora/server.py#L1732-L1762)). `/api/pulse` is a cached snapshot keyed by files ([server.py:1262–1315](file:///D:/Coding/active/ELORA/elora/server.py#L1262-L1315)). The client waits 12 seconds at idle and 4 seconds while active or failing backs off up to 60 seconds ([ui/app.js:3187–3203](file:///D:/Coding/active/ELORA/ui/app.js#L3187-L3203)). | State changes can lag the visual by many seconds. Polling repeatedly sends the full snapshot instead of a small authenticated event. There is no heartbeat, `Last-Event-ID`, reconnect resume, ring buffer, or data-age indicator. |
| F9 | **Telemetry has hidden staleness and false-valid zeros.** | The pulse cache replaces a missing `ram_total_mb` with a prior valid reading, and does not mark the result stale ([server.py:1337–1356](file:///D:/Coding/active/ELORA/elora/server.py#L1337-L1356)). `daemon.alive` means heartbeat age ≤ 120s, not one of the named presence states ([server.py:1314–1315](file:///D:/Coding/active/ELORA/elora/server.py#L1314-L1315)). | A fallback number looks current. “Alive” can be true for one minute after work stopped. The interface needs timestamps and freshness, not just numeric fields. |
| F10 | **The UI claims a behavior it cannot explain from source.** | The room displays `alert` whenever `function findings().length > 0` is true ([ui/app.js:2906–2922](file:///D:/Coding/active/ELORA/ui/app.js#L2906-L2922)). Yet `server._build_pulse_snapshot()` reads `status_obj.get("perception")` and uses the `findings` inside it ([server.py:1335–1338](file:///D:/Coding/active/ELORA/elora/server.py#L1335-L1338)). In `Perception.perceive()`, findings are placed on the returned observation, not on `Daemon`'s status wrapper; `Daemon._perceive` is stored under `perception` in `status.json` ([perception.py:235–272](file:///D:/Coding/active/ELORA/elora/perception.py#L235-L272), [daemon.py:294–302](file:///D:/Coding/active/ELORA/elora/daemon.py#L294-L302), [daemon.py:317–324](file:///D:/Coding/active/ELORA/elora/daemon.py#L317-L324)). | Depending on what a status writer actually stored, the room may stay `standby` while a real finding exists. The likely fault is worth a contract test before choosing the world, not a guess in the UI. |
| F11 | **Visual state does not drive the whole interface.** | `syncPresenceState` adds `is-<state>` only to five elements and updates two sentences ([ui/app.js:2999–3031](file:///D:/Coding/active/ELORA/ui/app.js#L2999-L3031)). The six views are switched by CSS; all sit in one initial HTML document, with only `is-active` on the active view ([ui/index.html:73–885](file:///D:/Coding/active/ELORA/ui/index.html#L73-L885)). | The Space does not change its light, hairlines, typography, sound, or motion as a single system. It keeps the same static dashboard frame. |
| F12 | **Status is partly self-fulfilling and partly decorative.** | The thinking label is overwritten by a wall-clock interval ([ui/app.js:786–789](file:///D:/Coding/active/ELORA/ui/app.js#L786-L789)). `thinkingEl` shows a timer; the server's `stage` label may overwrite it, but timer and server stage both write the same element ([ui/app.js:843–844](file:///D:/Coding/active/ELORA/ui/app.js#L843-L844)). The `Wave` button curates real pulse facts locally ([ui/app.js:3093–3116](file:///D:/Coding/active/ELORA/ui/app.js#L3093-L3116)). | “Thinking” looks alive, but no step/time/tool evidence establishes that a cognitive stage is in progress. The line “Voice link verified” is displayed before `/api/voice/studio/render` resolves ([ui/app.js:3119–3141](file:///D:/Coding/active/ELORA/ui/app.js#L3119-L3141)). |
| F13 | **The top-level state has no scoring or scoring-level versioning.** | The `result.score` shown in the chat line is `judge_result`'s 0–10 heuristic ([elora/planner.py:71–159](file:///D:/Coding/active/ELORA/elora/planner.py#L71-L159)). It scores output, not tool health. `createToolRowEl` has no score (F6). | A displayed 10/10 can look like proof that a tool succeeded when it is text quality. Use the plumbing, but label each thing precisely. |
| F14 | **Type and layout are substantial, not minimal at the source level.** | `style.css` is 4,807 lines (92 KB), with 87 transition/animation-pattern matches and 34 media queries in a rough scan; styles define eight explicitly named orb/animation states. This is not a reason to delete capability; it is a reason the new Space should share a single CSS vocabulary. | The current stylesheet uses many per-element transitions (`background`, `border-color`, `color`, `transform`), while the requested law is transform/opacity only. The old UI is the fallback, not a design template for the new one. |
| F15 | **Accessibility status stamp is hidden from assistive technology.** | The visible state stamp has `aria-hidden="true"` in [ui/index.html:345–346](file:///D:/Coding/active/ELORA/ui/index.html#L345-L346). The orb has a changing `aria-label` ([ui/app.js:3028–3030](file:///D:/Coding/active/ELORA/ui/app.js#L3028-L3030)), but the stamp's text is not exposed as text. | A screen reader can hear the label, but the visible Japanese/English state stamp is not a semantic live region. Keyboard use and status changes need explicit `role="status"` / live-region semantics. |
| F16 | **Mobile is a compressed desktop dashboard, not a one-thumb command world.** | Breakpoints shrink columns and make `.deck-body` scroll ([ui/style.css:4509–4543](file:///D:/Coding/active/ELORA/ui/style.css#L4509-L4543)); the history rail and same controls remain in the same DOM ([ui/index.html:73–116](file:///D:/Coding/active/ELORA/ui/index.html#L73-L116), [ui/app.js:1761–1768](file:///D:/Coding/active/ELORA/ui/app.js#L1761-L1768)). Halt is in the topbar, not a large bottom stop control. | At 390×844, presence, voice, alerts, and Halt are not arranged in reach order. There is only source evidence here; no visual claim is made. |

### What is genuinely good and should survive

- The strict CSP is actually in the server and tests: `CSP_HEADER` in [server.py:59–62](file:///D:/Coding/active/ELORA/elora/server.py#L59-L62), asserted in [tests/test_server.py:340–377](file:///D:/Coding/active/ELORA/tests/test_server.py#L340-L377).
- The UI uses DOM builders and `textContent`; a quick source scan found zero `innerHTML`, `outerHTML`, `insertAdjacentHTML`, or `document.write` in the UI JavaScript.
- `prefers-reduced-motion` exists in CSS ([style.css:4785–4807](file:///D:/Coding/active/ELORA/ui/style.css#L4785-L4807)) and is consulted by the gaze loop ([ui/app.js:2783–2819](file:///D:/Coding/active/ELORA/ui/app.js#L2783-L2819)).
- `document.hidden` stops polling, blinking, and gaze; the visibilitychange handler is in [ui/app.js:3299–3314](file:///D:/Coding/active/ELORA/ui/app.js#L3299-L3314).
- The `Ctrl+K` palette already exists, has a query, keyboard rows, focus cycling, and Escape close ([ui/app.js:2456–2614](file:///D:/Coding/active/ELORA/ui/app.js#L2456-L2614)).
- Token auth is robust at the headers: exact `Host`, a single `Origin` when required, `X-Elora-Client: ui`, and constant-time token compare ([server.py:317–342](file:///D:/Coding/active/ELORA/elora/server.py#L317-L342)).
- The chat stream has an `AbortController` path on the client ([ui/app.js:814–819](file:///D:/Coding/active/ELORA/ui/app.js#L814-L819)) and cancels per-request when the browser aborts the connection.

### Before: measured static baseline

| Asset | Bytes | KB |
|---|---:|---:|
| `ui/index.html` | 59,081 | 57.7 |
| `ui/style.css` | 92,325 | 90.2 |
| `ui/app.js` | 169,938 | 166.0 |
| `ui/fonts/*.woff2` (`manrope`, `geist-mono`, `unbounded`) | 98,564 total | 96.3 total |

**Source scan:** zero forbidden HTML event/style attributes in `index.html`; zero `innerHTML` and friends in `app.js`. **The room still reads as a dashboard because of its composition, not because of HTML injection or missing CSS.**

---

## 2. Full API, event, state and metric inventory from source

### 2.1 HTTP security contract

Every protected route checks Host and `X-Elora-Client: ui` and `X-Elora-Token`; POST routes additionally require exact loopback Origin. The implementation is [server.py:317–342](file:///D:/Coding/active/ELORA/elora/server.py#L317-L342) and the broker does not add CORS headers. The dispatch tables are [server.py:385–636](file:///D:/Coding/active/ELORA/elora/server.py#L385-L636).

### 2.2 Existing API surface (all current routes in the dispatch code)

| Method | Path | Real behavior/source |
|---|---|---|
| GET | `/`, `/style.css`, `/app.js`, `/fonts/manrope.woff2`, `/fonts/unbounded.woff2`, `/fonts/geist-mono.woff2`, `/favicon.svg` | Static asset allowlist, CSP, token injected into HTML. `server.py:67–75, 391–395, 2552–2562`. |
| GET | `/api/status` | Lanes, target cooling state, sessions, ledger health. `server.py:719–743`. |
| GET | `/api/observatory` | Heavy read-only RAM/disk/top-process/ports/Defender/firewall/anatomy probe. **Do not poll it for telemetry.** `server.py:404–409` calls `collect_observatory`. |
| GET | `/api/windows`, `/api/screen/latest` | Desktop window list and the last capture PNG. `server.py:411–424, 2170–2188`. |
| POST | `/api/screen` | Capture current desktop. `server.py:538–543, 2170–2188`. |
| POST | `/api/action` | Desktop actuation; payload must include `armed: true`, otherwise `403 hands_disarmed` before the action dispatcher. `server.py:2191–2215`. |
| GET | `/api/sessions` | Saved chat session list (`server.py:425–431`); GET `/api/sessions/<id>` loads one (`server.py:432–438`); POST `/api/sessions/archive` archives. `server.py:552–557`. |
| GET | `/api/voice/status` | SAPI voices, STT devices and preferred device. `server.py:440–445, 630–641`. |
| GET | `/api/voice/studio` | TTS profiles, active profile, engine availability (kokoro, edge_tts, sapi, ffmpeg_dsp, vosk). `server.py:480–487, 1690–1680` region; handler at `1151`. |
| POST | `/api/voice/speak`, `/api/voice/listen`, `/api/voice/device` | SAPI speak, bounded one-shot listen (no-speech is a valid result), save input device. `server.py:566–585, 2261–2358`. |
| POST | `/api/voice/level`, `/api/voice/tts` | Mic level/dB measurement and voice setting. `server.py:1122–1138`. |
| POST | `/api/voice/studio/save`, `/select`, `/delete`, `/autonomy`, `/render`, `/stop` | Manage profiles, autonomous speech gates, render audio asynchronously, or stop playback. `server.py:621–625`; `_handle_voice_studio_render` at `1182`. |
| POST | `/api/voice/transcribe` | Authenticated base64 audio upload, ≤4 MB decoded, offline Vosk in a short-lived child. `server.py:627, 1197`, tests in `tests/test_voice_transcribe_api.py`. |
| GET | `/api/defense` | Read-only defense audit, findings, checks, notes; each audit may append to `state/defense.jsonl`. `server.py:447–452`. |
| GET | `/api/ops` | Live heartbeat, wake state, authority, goals queue, recent action log, lessons. `server.py:745–804`. |
| POST | `/api/goals` | Enqueue a goal. `server.py:587–592`. |
| GET/POST | `/api/memory` | Note/lessons list and BM25 search (`?q=`), or save a note. `server.py:461–466, 594–599`. |
| POST | `/api/memory/delete` | Delete a note under `memory/notes/`. `server.py:601–605`. |
| POST | `/api/chat` | JSON chat or agent-mode response with `tool_calls`, `score`, `judge`, `plan`. `server.py:531–536`. |
| POST | `/api/chat/stream` | NDJSON per-message flow: `status` (`planning`/`executing`/`routing`), `tool`, `done`, `error`. `server.py:1732–1911`. |
| GET | `/api/pulse` | Lightweight snapshot from `status.json`, `wake.json`, `approvals.json`, training log, goals and cache; 2 s TTL/mtime cache. `server.py:1262–1501`. |
| GET | `/api/evolution` | Real tail series from perception, episodes, ledger and training logs. `server.py:1503–1601`. |
| GET | `/api/events` | Merged audit/runtime timeline by kind. `server.py:471, 914`, backed by `elora/events.py:44–155`. |
| GET | `/api/approvals`; POST `/api/approvals`, `/api/approvals/decide` | Pending approvals list; request; decide. `server.py:926–965`. |
| GET | `/api/shipyard`; POST `/api/shipyard/action` | Builds, packages, extensions, deployments; pack/deploy/rollback and extension test/integrate/rollback. `server.py:966–1049`. |
| GET | `/api/schedules`; POST `/api/schedules`, `/api/schedules/toggle`, `/api/schedules/delete` | Recurring schedules and watchers. `server.py:1052–1085`. |
| GET | `/api/daemon/pause`; POST `/api/daemon/pause` | Read/set the pause flag (`server.py:1087–1095`). This is the closest thing to a Halt, but its semantics are only the flag; the daemon checks it at the start of a cycle (`daemon.py:318–324`). |
| GET | `/api/keys` | API key **presence** matrix for lane config; never values. `server.py:1097–1099`. |
| GET | `/api/connectors`, `/api/project`, `/api/backups`; POST `/api/backup` | Connectors status, project context, backup list/create. `server.py:1105–1120, 471–481`. |
| GET | `/api/training`; POST `/api/training/toggle`, `/api/training/run` | Self-training status, auto-train toggle and async run lock (`202` success / `409 training_in_progress`). `server.py:1675–1730`. |
| GET | `/api/evolution` | Uses `_read_jsonl_tail` with a 200-row cap and 256 KB tail limit. `server.py:78, 90–118, 1503–1601`. |
| POST | `/api/shutdown` | Kill switch for the **loopback web server**, not the daemon or OS process. Request body empty allowed, response `{ok:true,outcome:"shutting_down"}`; calls `self.server.shutdown`. `server.py:2431–2438`. |

### 2.3 Current event objects and producers

| Producer | Current event/record | Fields |
|---|---|---|
| `collect_events()` (merge read model) | all runtime audit events | `{kind, ts, title, detail, level}`; no `id`, `organ`, `severity` enum, `correlation_id`, `payload`, `ttl_s`. `events.py:44–70`. |
| `actions.jsonl` | `action` | `ts`, `capability`, `ok`, `status`, `elapsed_ms`, `args`, `error`, `action_id` from the tool result. `events.py:72–92`, `loop.py:164–171`. |
| `episodes.jsonl` | `goal` | `ts`, `status` (`done`/`failed`), `origin`, `title`, `summary`, `error`. `events.py:94–104`. |
| `defense.jsonl` | `defense` | `ts`, `healthy`, `checks`, `finding_keys`. `events.py:106–115`. |
| `heal.jsonl` | `heal` | `ts`, `action`, `detail`, `extra`. `events.py:117–118`. |
| `supervisor.jsonl` | `supervisor` | `ts`, `action`, `detail`. `events.py:120–121`. |
| `wake.jsonl` | `wake` | `ts`, `event`, `command`/`heard`/`error`. `events.py:123–124`, `wake.py` emits at `147`. |
| `perception.jsonl` | perception findings | `ts`, `findings[]`, `env` (RAM/disk readings), `queue`, `generated_keys`. `events.py:126–131`, `perception.py:235–272`. |
| `deployments.jsonl` | `deploy` | `ts`, `event`, `name`, `version`, `deployed_to`, `restored_from`, `ok`. `events.py:133–142`. |
| `approvals.json` | `approval` | `status` (`pending`/`approved`/`denied`), `kind`, `summary`, `risk`, `payload`, `created_ts`, `decided_ts`. `events.py:144–152`. |
| Chat NDJSON | `status`, `tool`, `done`, `error` | `status`: stage, lane; `tool`: tool object; `done`: ok, text, provider, model, latency, score, judge, plan, session_id, steps, tool_calls, error_code; `error`: terminal code. `server.py:1732–1911`, client handling at `app.js:843–868`. |

**No global producer currently emits the requested event schema.** There is also no unique, append-only ordered event ID across logs and no `ttl_s`.

### 2.4 Presence and authority states — exact truth

**Current UI states** (8): `offline`, `armed`, `listening`, `speaking`, `thinking`, `training`, `alert`, `idle`. Defined in [ui/app.js:2643–2653](file:///D:/Coding/active/ELORA/ui/app.js#L2643-L2653) and computed in priority order at [ui/app.js:2906–2922](file:///D:/Coding/active/ELORA/ui/app.js#L2906-L2922). That priority is: offline on failed pulse; offline when daemon stale unless local activity or Armed; Armed wins next; then listening, speaking, thinking, training, alert, idle.

**Current backend facts** (not one state machine):
- `daemon.alive` is `age_s <= 120` computed from `updated_ts` ([server.py:1304–1315](file:///D:/Coding/active/ELORA/elora/server.py#L1304-L1315)); `daemon.paused` is a state flag ([server.py:1442](file:///D:/Coding/active/ELORA/elora/server.py#L1442)).
- `wake.listening` is a heartbeat boolean ([server.py:1449–1454](file:///D:/Coding/active/ELORA/elora/server.py#L1449-L1454)).
- `voice.speaking` is an in-memory lock in `voice_studio._SPEAK_STATE` ([voice_studio.py:97–111](file:///D:/Coding/active/ELORA/elora/voice_studio.py#L97-L111), [server.py:1491–1495](file:///D:/Coding/active/ELORA/elora/server.py#L1491-L1495)).
- Training is `_TRAINING_STATE["running"]` in the web server ([server.py:64–66](file:///D:/Coding/active/ELORA/elora/server.py#L64-L66)) and an independent daemon path in [daemon.py:452–477](file:///D:/Coding/active/ELORA/elora/daemon.py#L452-L477). These can disagree.
- Persistent owner authority has three fields that matter: `granted` (boolean), `unrestricted` (boolean), and `scopes`. It is read at [authority.py:62–87](file:///D:/Coding/active/ELORA/elora/authority.py#L62-L87); a corrupt file or missing grant resolves OFF.

| Current | Next Phase C `v2` contract (to implement; not present today) |
|---|---|
| 8 UI states | 11: `offline`, `standby`, `listening`, `thinking`, `speaking`, `acting`, `armed`, `training`, `alert`, `healing`, `halted`. `standby` is the calm idle state; `alert` needs a real finding; `healing` needs healer/repair evidence. |
| No explicit priority | Priority must be declared in code and returned with `reason` and `since_ts`: e.g. `offline` > `halted` > `alert` > `healing` > `listening` > `speaking` > `acting` > `thinking` > `training` > `armed` > `standby` (this order is a proposal to validate in Phase C, not a current contract). |
| Local `armHands.checked` | Separate `desktop_gate.armed` (per-session, explicit owner action; default false) and `authority.granted/unrestricted` (persisted; read-only display unless an explicit CLI or API change is in scope). An Armed desktop action must still call the existing authority gate and `/api/action` armed check. |
| No Halt action | `halt` must be one controller/key chord, and its response must identify exactly what is paused/stopped. UI safety requires a **real active-stop API**; the existing `/api/shutdown` is not a halt for the daemon. Do not imply otherwise. |

### 2.5 Metrics actually available, and their limits

| Metric | Source | Limits |
|---|---|---|
| Free/total RAM, C: free space | `perception.py:350–368` via observatory `_memory_info_mb`/`_disk_info_gb`; surfaced in `pulse.daemon.env` at `server.py:1445`. | Snapshot time only. `status.json` heartbeat is the de facto collection cadence; `pulse` can be cached up to 2 s. |
| Daemon `pid`, `cycles`, `age_s`, `alive` | `daemon.py:262–282`, `server.py:1437–1448`. | 120 s staleness threshold is coarse. It does not prove a task is running right now. |
| Queue counts (`queued`, `running`, `done`, `failed`, `total`) | `daemon.GoalQueue.stats()` `daemon.py:232–239`, `server.py:1317–1333`. | Counts are on the daemon copy's in-memory queue, not guaranteed atomic with disk after stale reads. |
| Goals | `status.json`/`goals.json`; `/api/ops` goals last 25. | `/api/pulse` has counts, not full goal rows. |
| Findings | `perception.py:173–231`, surfaced in pulse `daemon.findings` ([server.py:1357–1365](file:///D:/Coding/active/ELORA/elora/server.py#L1357-L1365)). | See F10: the socket in `_perceive` may store findings under heartbeat `perception.findings`, not `daemon.findings` as the pulse reader expects. Contract tests are mandatory. |
| Heal | `status.json.heal` (`healthy`, `problems`), recorded after every `heal_every` cycle; `daemon.py:432–441`. | A heal check is not necessarily an active repair; `healthy` vs `healthy:false` is real but coarse. |
| Wake | `wake.json`: alive (120 s), listening, device, last_heard; server `1437–1454`; `WakeListener._write_state` `wake.py:155–179`. | Wake is a daemon child, not a server websocket. “wake on” assumes the heartbeat is fresh. |
| Voice playback | `_SPEAK_STATE` and `get_speak_state`; `voice_studio.py:97–111`, `server.py:1491–1495`. | In-memory, single web process. No amplitude, no note-on timing, no duration. Existing `/api/voice/level` is mic input level, not playback output. |
| Training | `pulse.training`: `running`, `started_at`, `runs`, `promoted_runs`, `latest{batch, baseline_rate, treatment_rate, delta, heldout_count, ...}`, read from `training_runs.jsonl` (tail). `server.py:1394–1396, 1455–1461`. | `_TRAINING_STATE` in web server can disagree with independent daemon training path. `latest.promoted` is a historical run, not a currently running cycle. |
| Route/circuit state | `/api/status`: `lanes[name][]` with `provider`, `model`, `enabled`, `supports_tools`, `cooling_down`, `health`; `cooldowns`; `active_sessions`. `server.py:719–743`. | `health` is a rolling ledger heuristic; use `ok_rate` and sample count, never show a made-up health integer. |
| Evolution series | `/api/evolution`: perception RAM headroom, episodes outcomes, training delta; `ram_free_mb`, `ram_total_mb`, `c_free_gb`, per-route latency/wire metrics; tail-capped. | Charts are historical tail projections, not a live tick buffer. `/api/evolution` may invoke subprocess logic; must not be in the hot path. |
| Host processes/ports/Defender/firewall | `/api/observatory`; `collect_observatory`. | PowerShell/UIA-class probe with RAM/CPU cost; only user-triggered or very low cadence. Not suitable for 4 Hz visuals; use `/api/pulse` or the new snapshot. |
| Defense findings/checks | `/api/defense` calls a full six-check audit and appends to `state/defense.jsonl`. `server.py:447–452`, `elora/defense.py`. | Not a cheap frame tick; treat as an explicit user command. |
| Approvals, actions, goals, shipyard, schedules, keys presence, connectors, memory, sessions | `server.py` handlers listed in §2.2 | These are authoritative on demand; they cannot be polled as part of a 100 ms cockpit refresh without a significant RAM/IO cost. |

---

## 3. Backend gaps with exact contracts and unit tests (for implementation after approval)

These are proposed Phase C interfaces. **None of these endpoints, schemas, or tests exist yet** in the audited code.

### 3.1 V2 snapshot — `GET /api/v2/snapshot`

**Purpose:** one small, cheap, first-meaningful-paint document for the new spatial world. It must return in under 300 ms on the real Windows host with as little as 400 MB free RAM.

**Response contract (proposed, JSON):**

```json
{
  "ok": true,
  "schema_version": "elora.v2.snapshot",
  "ts": 1798760000.0,
  "boot_id": "opaque-per-server-launch",
  "seq": 42,
  "presence": {
    "state": "standby",
    "since_ts": 1798759990.2,
    "reason": "heartbeat_fresh",
    "priority": 50
  },
  "authority": {
    "owner_granted": false,
    "unrestricted": false,
    "scopes": [],
    "desktop_armed": false
  },
  "host": {
    "ram_free_mb": 412.3,
    "ram_total_mb": 8064.2,
    "c_free_gb": 45.2,
    "reading_ts": 1798759998.0,
    "age_s": 2.0,
    "stale": false
  },
  "daemon": {
    "alive": true,
    "pid": 4321,
    "age_s": 1.2,
    "cycles": 100,
    "queue": {"queued": 0, "running": 0, "done": 100, "failed": 0},
    "heal": {"healthy": true, "problems": []},
    "findings": []
  },
  "voice": {
    "speaking": false,
    "listening": true,
    "active_name": "ELORA",
    "engine": "kokoro"
  },
  "training": {"running": false, "runs": 3, "promoted_runs": 3},
  "routes": {
    "cooldowns": 1,
    "lanes": {
      "fast": [
        {"provider": "amd", "model": "Qwen", "enabled": true, "supports_tools": false, "cooling_down": false, "ok_rate": 0.9, "samples": 42, "avg_ms": 812}
      ]
    }
  },
  "alerts": [{"key": "low-ram", "message": "Free RAM is down to 412 MB", "ts": 1798759998.0}],
  "stale": false
}
```

**Semantics:**
- Read-only, no PowerShell, no model calls, no diagnostics execution. Reuse `_build_pulse_snapshot()`/`/api/status` and `/api/ops` data; do not call `/api/observatory` or `/api/defense`.
- `presence` is a single backend-owned machine with explicit priority. The browser must render `presence.state`; it must not recompute a different semantic state (transient UI animation flags may remain local).
- `authority.owner_granted`/`unrestricted` are read from the same persisted record used by `elora/authority.py`; `desktop_armed` is a per-session, explicit arming fact. Do not mutate owner authority from the UI. Do not present a local checkbox as the owner grant.
- All scalar readings carry their source timestamp or age where feasible. If a reading cannot be refreshed, return `stale: true` with `age_s`; never substitute an old value without marking it.
- Keep the payload bounded (no process list, action history, chats, full logs) and reuse the pulse data; it is allowed to cost a little CPU on read but must meet 300 ms.
- `Cache-Control: no-store`, strict CSP, existing Host/Origin/Client/Token auth retained.

**Required unit tests** (new test module, e.g. `tests/test_v2_api.py`, plus existing tests stay green):
1. `test_snapshot_requires_auth_and_method`: Host/auth/Origin matrix; GET works without Origin if existing GET convention, wrong token is 403, POST is 405, unknown path 404.
2. `test_snapshot_returns_schema_and_presence_contract`: JSON contains every required field and `schema_version`; state parses to allowed 11-state set; first byte/sub-300 ms under a mocked clock.
3. `test_snapshot_does_not_call_heavy_probes`: monkeypatch `/api/observatory` and `/api/defense` collectors to raise; snapshot still returns.
4. `test_snapshot_marks_stale_and_preserves_ts`: cached/paused heartbeat or missing file sets `stale`, does not silently reset an old reading to `0`/valid.
5. `test_authority_and_desktop_arm_are_distinct`: persisted `authority.json` `granted:false` + UI arm cannot set `owner_granted:true`; `unrestricted:true` makes UI unmistakably and explicitly transform the room; corrupt authority file fails closed.
6. `test_room_state_priority_table`: table-driven transitions for offline, halted, alert, healing, listening, speaking, acting, thinking, training, armed, standby, including tie order and `since_ts` only changing on state change.
7. `test_snapshot_size_is_bounded`: capped readings; no full history arrays; expected keys and max byte budget (e.g. < 32 KB for a 4-lane, 20-route fixture).

### 3.2 Authenticated global event stream — `GET /api/v2/stream`

**Purpose:** a bounded, reconnecting, multiplexed activity stream for the new room; not a chat transcript. It must never put the token in the URL query string.

**Transport:**
- Prefer **SSE** only if the browser's `EventSource` can carry the auth header; native `EventSource` cannot send custom headers. Therefore use authenticated `fetch()` with `headers: {"X-Elora-Client":"ui","X-Elora-Token": token, "Origin": origin}` and a documented NDJSON `text/event-stream`-style demux. The existing `POST /api/chat/stream` NDJSON protocol is the fallback if the implementation is kept simple. If SSE framing is used, `Last-Event-ID` is sent by a custom fetch loop, not a native `EventSource` URL. **Token never appears in a URL.**
- A short-lived ticket is an optional design, not a requirement; if used, it is one-use, ≤60 s TTL, loopback-auth-created, and still never puts the main token in the URL. For Phase C, prefer the authenticated fetch loop and avoid a second credential system.
- A dedicated stream treats each connection as a lightweight read loop against bounded in-memory ring buffers; no per-connection polling copy of heavy endpoints. Cap connections and per-buffer entries. Each event carries a monotonic `id` and `ts`; never hold unbounded history.
- `HEARTBEAT` every 10 s (or configurable) with `{id, ts, schema_version:"elora.v2.event", organ:"system", type:"heartbeat", severity:"info", correlation_id, payload:{seq,state}, ttl_s:30}`.
- Reconnect sends `Last-Event-ID: <last seen id>` in a header. Server resumes from a bounded in-memory ring by monotonically increasing `seq`; if the id was evicted or belongs to a previous boot, it sends a `gaps` control/reset event with `{since, reason:"evicted"}` and a fresh snapshot watermark. Client refreshes snapshot and resets. It never silently loses events.
- On token/403: stop reconnect loops, show auth loss. On network error: exponential backoff 1s→2s→4s→30s with jitter, resume with last id.
- Independent client stale detection: if no heartbeat/event for 2× interval (e.g. 25–30 s), mark `stale`, show `史 // STALE`/clock symbol + text; stop idle transforms until evidence resumes. When `document.hidden`, rendering pauses but last-ID/reconnect state persists.
- Existing `/api/chat/stream` remains; v2 stream is complementary. If new code needs activity events, the existing loop/router/daemon producers should emit structured events at boundaries rather than repeatedly parsing growing logs.

**Unified event schema — proposed, required:**

```json
{
  "id": "elora.v2:123",
  "ts": 1798760000.123,
  "organ": "router",
  "type": "tool.call",
  "severity": "info",
  "correlation_id": "turn-7f2a",
  "payload": {"capability": "files.read", "ok": true, "elapsed_ms": 36, "score": null},
  "ttl_s": 60
}
```

Field rules: `id` unique and ordered for resume; `ts` wall-clock seconds; `organ` enum (`host`, `presence`, `daemon`, `router`, `voice`, `training`, `authority`, `memory`, `desktop`, `system`); `type` enum (at minimum `heartbeat`, `presence.changed`, `telemetry.updated`, `goals.changed`, `route.updated`, `voice.started`, `voice.stopped`, `tool.call`, `training.started`, `training.finished`, `approval.pending`, `heal.result`, `halt.changed`, `auth.lost`); `severity` ∈ `info|success|warn|error|critical`; `correlation_id` groups a goal/turn/diagnostic; `payload` object, bounded and redacted; `ttl_s` seconds (heartbeat 30, alert 120, normal event 60). Tools never receive the main token.

**Event producer gaps (exact):**
- `run_goal` accumulates `trace` and does not emit during execution ([loop.py:164–186](file:///D:/Coding/active/ELORA/elora/loop.py#L164-L186)). Add a typed optional `emit(event)` hook at start, plan, before each validate, before/after each tool, and final judge; do not change current defaults or break existing callers/tests. `server._handle_chat_stream()` must emit each tool as it happens to both its own legacy NDJSON stream and a global event bus; a test can prove event order and timing.
- The tool result currently retains no `score`; add tool-level score only if a real rubric gives one (or explicitly `null`). Do not fake.
- `Daemon.run_once` writes heartbeat only after each cycle and has no event bus; global goal.created/claimed/done/failed and heal.result would need a small, in-process event publisher. A file-based wake/daemon process may be a different process; the v2 server must read its bounded heartbeat and publish a `telemetry.updated`/`daemon.changed` synthetic event by comparing its last snapshot; this is derived data and must say `derived:true`.
- `voice_studio._SPEAK_STATE` is in-memory; `/api/voice/studio` currently calls a polling module. For playback state, expose a thread-safe `get_speak_state()` poll hook driven into the server's presence broadcaster; do not try to stream callback code from another process.
- **Backend presence machine:** add a pure `elora/presence.py` (or equivalent) `PresenceMachine` that ingests only real signals: server heartbeat, `/api/pulse` copy, authoritative `authority.json`, training lock, voice state, findings, heal result, and halt flag. It needs explicit `for_input` tests. It must mark every status with source age and never claim a stage when the producer did not emit it.

**Required stream tests** (`tests/test_v2_stream.py`):
1. `test_stream_requires_loopback_auth_and_is_not_url_token`: invalid Host/token/client/Origin yields 403/no upgrade; correct credentials succeed; assert no query token accepted or emitted.
2. `test_stream_emits_schema_heartbeat_and_unique_increasing_ids`: inject mocked clock; every envelope validates against exact schema; first event is initial presence/snapshot or heartbeat; IDs strictly increasing.
3. `test_stream_resumes_with_last_event_id`: read N events, close, reconnect with header; server resumes without duplicates from that id; new event wakes subscriber without polling sleep longer than test bound.
4. `test_stream_gap_is_explicit_not_silent`: overflow/evict ring; resumed id returns `gaps` event and current snapshot watermark; no unbounded memory.
5. `test_stream_ring_buffer_bounded`: 10,000 producer events with small cap; server memory entries ≤ cap; logout/close removes subscriber.
6. `test_stream_heartbeat_and_stale_detection`: mocked wall clock advances past 2× heartbeat -> stale true/`stale` event; next heartbeat clears; hidden tab/client-side pause tested separately in JS tests if available.
7. `test_stream_backpressure_disconnects_slow_client`: fill send buffer; controlled close and reconnect; no per-connection thread leak.
8. `test_stream_preserves_authority_and_never_returns_secrets`: send a secret-shaped payload through redactor; no token/key/secret string in events; authority `unrestricted:true` yields explicit presence change event.
9. `test_chat_stream_emits_tool_event_before_done`: fake router/registry with a slow tool; read NDJSON while tool is running and assert `tool` event arrives before terminal done; existing `/api/chat/stream` tests still pass.

### 3.3 Host and route telemetry — `GET /api/v2/snapshot` + stream `telemetry.updated`

**Current data source:** `/api/pulse` already yields host RAM/disk via perception and daemon stats; `/api/status` yields lanes/target health/cooling; `/api/ops` yields goal rows and authority; `/api/evolution` is historical and tail-capped. The v2 snapshot should compose these without calling heavy `/api/observatory` or `/api/defense`.

**Cadence contract:**
- **Standby:** heartbeat 10 s, host sample no faster than 5 s, full snapshot on reconnect/visibility/token change.
- **Thinking/acting/training/speaking/listening:** sample 1–2 s; stage-specific events as they happen.
- **Armed:** 500 ms or 1 s sample only for cheap fields (host RAM, queue, presence, cooldown/routes), never observatory/primary PowerShell; pause when hidden.
- **Idle/hidden:** stop rendering loops; server keeps a small heartbeat; back off client retries.

**Unit tests:** `test_telemetry_intervals_state_table` (assert exact delays), `test_snapshot_host_values_are_stale_aware`, `test_live_event_only_when_source_changes`, `test_no_heavy_probe_at_armed`, `test_routes_rate_and_age_not_fake_health`.

### 3.4 Authority, desktop gate, and Halt

**Current behavior and non-bypass rule:**
- `/api/action` requires `data["armed"] is true`, but that is a request field, not a persisted session/user arm flag ([server.py:2191–2215](file:///D:/Coding/active/ELORA/elora/server.py#L2191-L2215)). The backend authority gate remains authoritative for `desktop.*` ([policy.py:370–373](file:///D:/Coding/active/ELORA/elora/policy.py#L370-L373)). The new UI must not weaken it.
- Owner authority is persistent JSON `state/authority.json`, controlled by [authority.py](file:///D:/Coding/active/ELORA/elora/authority.py). It is not a browser preference. The UI should read it through snapshot/stream and show e.g. `制限 // LOCKED`, `過渡 // GUARDRAILS`, `無制限 // UNRESTRICTED` as text and icon, never only colour.
- Add a server-owned `desktop_gate` with state `{armed:false, changed_by, changed_ts, expires_ts}` on the server session, mutated only by a loopback-authenticated explicit arm/disarm command. It should default false and auto-disarm on reload, state change of authority, token change, or halt. The old `/api/action` must continue to out-of-path default-deny; new code can compose with it. **Do not let a visual state assume a grant.**

**`POST /api/v2/halt`** (proposed; exact endpoint name to be used by Phase C):
- One request, loopback-authenticated, requires `{reason}`; no confirmation dialog, no face-slap delay. Idempotent. Returns `{ok:true, halted:true, scope:["web_control","desktop_actions"], daemon_pause:true, ts}` or exact list.
- It sets server `halted` state first and disarms desktop gate immediately; publishes `halt.changed`; stops voice playback if `voice_studio.get_speak_state().speaking`. It should set daemon pause (`set_daemon_paused`, from [events.py:337–350](file:///D:/Coding/active/ELORA/elora/events.py#L337-L350)) so the daemon does not claim a new cycle. It must not promise to kill a currently executing tool if no cooperative cancellation hook exists; return that in scope and documented. It must not call `/api/shutdown` unless explicitly requested as a separate hard server kill. A resume action should require an explicit new click and report if the daemon cannot be resumed (`paused:false`).
- Keyboard shortcut must work on focus anywhere, with a focus ring visible and a one-click button on mobile; accessible name `Stop ELORA now`/`停止` and text visible. It must not secretly rely on `Ctrl+K` to reach Halt.

**Tests:** `test_halt_is_idempotent_single_request`, `test_halt_requires_auth_no_csrf`, `test_halt_disarms_desktop_and_sets_pause_flag`, `test_halt_does_not_claim_to_kill_uncooperative_tool`, `test_control_resume_is_explicit`, `test_desktop_action_still_needs_existing_authority_and_armed`, `test_authority_unrestricted_transforms_snapshot_without_exposing_secret`, `test_halt_keyboard_and_mobile_control_e2e` (Playwright in Phase C).

### 3.5 Presence machine — exact state machine to build

**File/module:** `elora/presence.py` (or a small class in `elora/events.py` if simpler; Phase C may pick). Pure, stdlib only, deterministic, no I/O in reducer.

**States:** `offline | standby | listening | thinking | speaking | acting | armed | training | alert | healing | halted`.

**Proposed priority (lowest depends on evidence; all deterministic):**
1. `offline` — server/pulse heartbeat missing or stale; UI still shows reconnect and last successful snapshot age.
2. `halted` — explicit Halt flag/last event active; retired by explicit resume, not by incidental heartbeat.
3. `alert` — real fresh findings exceeding severity threshold or pending high-risk item; requires a finding object and a ttl; auto-decays when the finding is absent/expired. Does not mean “some residual warning forever”.
4. `healing` — healer repair action currently running, not merely old `healthy` status.
5. `listening` — voice wake one-shot window or input capture in progress.
6. `speaking` — TTS playback in progress.
7. `acting` — tool/action currently executing (needs event hook; only real tool start/end).
8. `thinking` — a routed request or plan/validate step is active; not a timer alone.
9. `training` — training lock or trainer phase started event.
10. `armed` — desktop gate explicitly armed for the next action, distinct from persistent owner grant; this should not mask local listening/speaking if the design wants moment-to-moment state. **Use the table/priority chosen in Phase C**; if Armed must remain visible, show it as a second persistent badge (`武装 // ARMED` in authority plaque) instead of overriding listening playhead.
11. `standby` — fallback when all sources agree it is safe and nothing is active.

**Transition contract:** each transition includes `from`, `to`, `reason`, `ts`, `since_ts` (state start), `evidence` and source ages; no transition if reducer picks the same state. A `voice` playback event decays on an explicit stop/end; a `thinking` stage decays on terminal done/error/abort; a tool `acting` decays only on tool end; a stop tears down the UI claim even if backend polling is late. All labels are bilingual only when a real state exists: `待機 // STANDBY`, `武装 // ARMED`, `思考 // THINKING`, `停止 // HALTED`, etc. Do not attach a decorative stamp to an unmeasured state.

**Unit tests:** table-driven all 11 states, priority tests under simultaneous signals, stale source expiry, no oscillation under poll/stream duplicate, timestamps stable while state unchanged, authority granted vs UI armed, and one per-state accessible live label. **Test names are proposed; add them with the implementation, not now.**

### 3.6 Frontend/browser gate after Phase C approval (NOT run now)

When approved and implemented, slice by slice:
```powershell
node --check ui/app.js
# plus every new ui/*.js module, e.g. `node --check ui/v2/presence.js`
python -B elora.py check
```
Then restart the actual `elora.py serve --port 8765` server after edits, because assets are cached in memory, and run Playwright at `1440×900` and `390×844`:
- 0 console errors, 0 CSP violations, 0 horizontal overflow.
- Measure server private working set (Windows private bytes) <20 MB. Verify before/after against the same process's working set, not generic RSS.
- 3-second wow, 3-minute usability, ELORA identity, data truthfulness, motion physiology, typography, RAM/perf, safety clarity, mobile scores; iterate up to three rounds if any <8.
- Record before/after screenshots, JS and CSS sizes in KB, and the server private working set MB.

---

## 4. Proposed Phase B gate — three spatial worlds to pitch next

**These are concepts only, not approval and not implementation.** They are listed so the next turn can revise them against this audit.

| World | Metaphor / ASCII layout | Colour / motion / type | Backend needs / RAM risk | Why it can only be ELORA |
|---|---|---|---|---|
| **I. Vessel** | The host is a body: a long horizontal light band is presence; a waveform/vitals strip carries heartbeat; organs hang as calibrated instruments around a spine. `PRESSURE  [host band]  WAVE  [organs]  LEDGER` | Canvas #07080B/surface #0D0F14 with hairlines; calm pulse from real heartbeat/voice level; vermilion only ARMED/alert/free RAM <512 MB; Japanese state stamp aligned with English; tabular mono for PID/ms/RAM. | Same snapshot/stream; needs real steady telemetry and voice level; low RAM if SVG/CSS only, no canvas/WebGL to avoid GPU/RAM. | ELORA's body is not a character avatar; its physiology is this Windows host, memory, daemon, voice, and authority. |
| **II. Bench** | An instrument bench with organ trays across the back and the work surface in front; Execution Timeline Rail runs vertically as a physical bench with tool heads, timings, pass LEDs, score stamps. `[trays: HOST / ROUTE / VOICE / SELF] ---- [work surface: Intent→...→Judge] ---- [ledger]` | Same palette; meter needles are lights, only transforms/opacity; recorder-like mono labels; hairlines with registration ticks; calm/no motion in standby, recoil on alert, spring only panel summon. | Needs per-stage events/tool trace/score fields; live stream is the main requirement; bounded timeline nodes prevent DOM growth. | ELORA acts and judges itself — an execution bench turns tool use and self-training into first-class working surfaces rather than chat cards. |
| **III. Magi Deck** | One core per authority mode: Locked, Armed, Unrestricted; each is a physical deck bay with its own guard rail; a decision ring sits between them. `LOCKED [core A] ⇄ [core B: ARMED] ⇄ [core C: UNRESTRICTED]` with Master control bar at bottom. | Same palette but authority changes are unmistakable: room light, rail pattern, and bilingual stamp, not colour alone; vermilion only for armed/alert/high-risk; reduced motion stops idle cores. | Needs persisted owner grant read, server-owned desktop gate, transition events, explicit Halt; no auto-mutation of authority from UI. | ELORA's defining danger is authority: a generic dashboard cannot show the full difference between conversational chat, gated desktop action, and persistent unrestricted owner grant. |

**Recommendation:** **II. Bench** as the first Phase C presence slice, with the room background/authority band borrowed from Vessel and the Magi authority readout as a small persistent plaque, not a second UI. Reason: the user's unique requirement is seeing ELORA think, act on Windows, and judge itself in real time; Bench is the only world where the Execution Timeline Rail is structurally native, while a Vessel can remain a host-band substructure. This is a recommendation for the user's approval, not a decision.

**Phase B must stop after the three revised pitches and await approval.** No Phase C code in this turn.

---

## 5. Phase A gate — stop here

- Created: `docs/UI-REBIRTH.md` (this file).
- Not changed: `ui/`, `elora/`, `tests/`, configuration, runtime state, live server.
- Waiting for: approval of the world (Vessel, Bench, or Magi Deck) before any frontend or backend code, plus Phase B pitch revision.
