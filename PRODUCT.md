# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Inferred from the brief and persona: a single technical owner ("Master") driving ELORA from their own Windows PC. They chat with models, check what the machine is doing, and let ELORA look at and act on the desktop only when explicitly armed.

## Product Purpose

ELORA v2 is a personal AI orchestrator: one conversational front door that routes each request to the best available free cloud model, remembers across sessions in plain files, and can optionally see the screen and drive desktop apps on request. Success means the owner can trust what ELORA shows them: real route, real screen, real machine state.

## Positioning

A zero-dependency Python 3.12 stdlib orchestrator. Verified free gateways sit behind one consistent persona; memory is plain files; the desktop capabilities are typed and default-deny, behind an explicit Armed toggle. The browser UI is a hardened loopback page, not a hosted service.

## Operating Context

Runs locally on Windows (`elora.py serve`, loopback `127.0.0.1:8765`). Six views in one page: Deck (streaming chat, lanes, model pin, saved chats, route trace, reply speech toggle, input microphone picker, one-shot Listen button), Eyes & Hands (screen capture, click-to-act, UI Automation element inspector & Invoke/Click controls, app launch, typing and keys, open windows), Brain (live route matrix, cooldowns, API key presence), Shipyard (approvals inbox, builds & deployments, self-extension candidates), Timeline (unified event feed, schedules, connectors, backups), and Machine (observatory, anatomy, resources, Defender/firewall posture, processes, listening ports, shield audit, ops/goals, Memory Vault, voice & audio diagnostics). The only spend is optional cloud API usage under the user's own configured keys.

## Capabilities and Constraints

- Chat lanes (fast, coding, reasoning, vision) with automatic failover, cooldowns, an optional pinned model and a Stealth (no-memory) mode.
- Hands start Locked; actions are refused until Armed and are logged in the action log.
- Owner authority (`elora.py authority grant`, stored in `state/authority.json`) defaults to unrestricted: every hand group and every path on every drive is open for autonomous goals, including `shell.run` (audited), `python.exec` (audited), `web.fetch`/`web.request`, `voice.speak`, `tests.run`, `files.*`, `desktop.*` and every integrated plugin. `authority grant --with-guardrails` keeps the earlier path limits; unknown capability names, the loopback token gate, `/api/shutdown` and the audit logs stay in force.
- Always-on service: `elora.py service install` writes a hidden logon launcher (`elora-daemon.vbs` in the user's Startup folder) that starts the supervisor, which starts the daemon with perception and wake-word voice (`--wake`). The wake listener (`elora.py voice wake`, also inside the daemon) hears "elora" on the saved microphone and queues the spoken command as a goal (`origin=voice`); `voice wake-status` shows its heartbeat in `state/wake.json`. Removing the Startup file or running `service uninstall` disables it.
- Owner skills live in `memory/skills/*.md` and are injected into every prompt as bounded reference text.
- Observatory data comes from `/api/observatory`; a failed PowerShell probe leaves process/port tables empty and is reported as `probe_error`.
- Strict CSP: external CSS/JS only, no inline scripts, styles, event handlers or data URIs. `app.js` must not use `innerHTML`.
- The web page is plain HTML/CSS/JS served from `ui/`. No build step.
- Deliberately not present yet: multi-user accounts, hosted deployment, mobile app, browser DOM automation. Open decision: none recorded for a visual direction beyond the approved redesign.

## Brand Commitments

Name: ELORA. Voice (from `memory/persona.md`): playful, warm, lightly mischievous, calls the user "Master"; plain truth about what ran or failed. No logo asset exists; the wordmark is set in type.

## Evidence on Hand

Real data shapes: `/api/status` lanes/targets, `/api/sessions`, `/api/observatory`. Persona copy in `memory/persona.md`. Fonts are self-hosted in `ui/fonts/`. No testimonials, benchmarks or screenshots exist and none should be invented.

## Product Principles

1. Show the truth: real route, real status, real device readings; never fake a value.
2. Local-first and lean: stdlib, plain files, static assets.
3. Default-deny control: the interface makes Locked vs Armed unmistakable.
4. Calm under load: dense information on demand, one clear focal instrument per view.
