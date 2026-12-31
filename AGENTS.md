# ELORA — Agent & IDE Guide (`AGENTS.md`)

Canonical instructions for any AI or IDE editing `D:\Coding\active\ELORA`. Also see workspace rules in `D:\Coding\AGENTS.md`.

## Non-Negotiable Invariants
- **Loopback security:** Bind strictly to `127.0.0.1`. Keep `Host`, `Origin`, `X-Elora-Client: ui`, and constant-time `X-Elora-Token` auth intact.
- **Strict CSP (byte-for-byte invariant):** `default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' blob:; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'` — enforced by `tests/test_server.py`.
- **DOM safety:** ZERO `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, inline `<style>`, `style=`, `on*=`, or external CDNs in `ui/`.
- **Kept assets:** Keep `/fonts/unbounded.woff2` served (`tests/test_server.py`).
- **RAM discipline (8 GB Windows host):** Run heavy ONNX/Vosk inference (`kokoro-onnx` in `elora/voice_studio.py`, `vosk` in `elora/offline_stt.py`) in short-lived child subprocesses so memory returns to Windows immediately.
- **Git hygiene:** Leave `.agents/`, `.claude/`, and `skills-lock.json` untracked unless asked. Never print API keys or push publicly.

## Architecture Quick Map
- **UI (`ui/index.html`, `ui/style.css`, `ui/app.js`):** Zero build step. 6 views: `Presence` (`#tab-deck`), `Senses` (`#tab-hands`), `Mind` (`#tab-brain`), `Forge` (`#tab-shipyard`), `Life Log` (`#tab-timeline`), `System` (`#tab-machine`). Anime/Manga × NERV/MAGI living companion HUD.
- **Voice (`elora/voice_studio.py`, `elora/offline_stt.py`, `elora/voice.py`):**
  - TTS 3-tier fallback: `kokoro` (`D:\Models\kokoro\`, 82M offline) → `edge-tts` → `sapi-dsp` + `ffmpeg` (always normalize `aresample=22050` before `asetrate`).
  - STT: Windows SAPI mic + offline `vosk` (`D:\Models\vosk\`) via `POST /api/voice/transcribe` (≤4 MB decoded, auth-gated) and `System → Voice & Audio Diagnostics → Offline STT (Vosk)`.
- **Self-Training (`elora/trainer.py`, `elora/benchmark.py`):** Regression-gated A/B loop (`3/3` promoted: `33.3%→66.7%`, `50.0%→75.0%`, `50.0%→100.0%`). Do NOT weaken checks to fake scores.
- **Routing (`config/lanes.json`, `elora/router.py`):** 17 routes across 4 lanes ranked dynamically by `memory/ledger.jsonl`.
- **Fast endpoints:** `GET /api/pulse` (2s TTL/mtime cache, zero PowerShell), `GET /api/evolution` (3 SVG charts: `RAM headroom`, `Episode outcomes`, `Training delta`).

## Required Verification Before Done
```powershell
node --check ui/app.js
python -B -m unittest discover -s tests -q   # Expect 334+ OK (skipped=2)
```
Note: Running `elora.py serve --port 8765` caches static `ui/` assets and Python modules in memory — **always restart the server after edits** and visually inspect live Playwright screenshots (desktop `1440×900` + mobile `390×844`, `0` console errors, `0` horizontal overflow).
