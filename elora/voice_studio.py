"""ELORA Custom Voice Studio & Independent Speech Engine.

Lets ELORA create, persist, audition, and speak through her own distinct voice
profiles — 100% locally with zero cloud keys:
1. Renders base speech via Windows SAPI ``SpFileStream`` (XML SSML pitch/rate/vol).
2. Shapes the voice identity via ``ffmpeg`` DSP (pitch/formant shift, warmth low
   shelf, vocal presence EQ, gentle compression/normalization) when ``ffmpeg`` is
   installed — producing repeatable, genuinely distinct voices from stock SAPI.
3. Optional ``edge-tts`` backend is auto-detected if installed later.
4. Stores custom profiles + independent-speech policy (cooldown, quiet hours,
   event triggers) in ``state/voice_profiles.json`` and saves WAV samples under
   ``state/voice_samples/`` for live browser playback.

Stdlib + existing Windows COM (pywin32) + optional ffmpeg. Atomic JSON writes.
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from elora import voice as base_voice

_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROFILES_PATH = _ROOT / "state" / "voice_profiles.json"
DEFAULT_SAMPLES_DIR = _ROOT / "state" / "voice_samples"
DEFAULT_KOKORO_MODEL = Path(r"D:\Models\kokoro\kokoro-v1.0.int8.onnx")
DEFAULT_KOKORO_VOICES = Path(r"D:\Models\kokoro\voices-v1.0.bin")
_SLUG_RE = re.compile(r"[^a-z0-9-]+")
_CREATE_NO_WINDOW = 0x08000000

_DEFAULT_PROFILES: list[dict[str, Any]] = [
    {
        "slug": "elora-core",
        "name": "ELORA Core",
        "engine": "sapi-dsp",
        "base_voice": "Microsoft Zira Desktop - English (United States)",
        "rate": 1,
        "pitch_semitones": 1.6,
        "warmth_db": 3.0,
        "presence_db": 2.5,
        "volume": 95,
        "notes": "Signature bright, warm, lightly mischievous ELORA voice.",
        "created_at": 0,
    },
    {
        "slug": "elora-calm",
        "name": "ELORA Calm",
        "engine": "sapi-dsp",
        "base_voice": "Microsoft Zira Desktop - English (United States)",
        "rate": -1,
        "pitch_semitones": -0.8,
        "warmth_db": 4.5,
        "presence_db": 1.0,
        "volume": 88,
        "notes": "Low-tempo night presence voice.",
        "created_at": 0,
    },
    {
        "slug": "elora-alert",
        "name": "ELORA Alert",
        "engine": "sapi-dsp",
        "base_voice": "Microsoft Zira Desktop - English (United States)",
        "rate": 2,
        "pitch_semitones": 2.2,
        "warmth_db": 0.5,
        "presence_db": 4.0,
        "volume": 100,
        "notes": "Crisp autonomous warning & goal completion voice.",
        "created_at": 0,
    },
]

_DEFAULT_AUTONOMY: dict[str, Any] = {
    "enabled": False,
    "cooldown_s": 45,
    "quiet_start_hour": 23,
    "quiet_end_hour": 7,
    "triggers": {
        "goal_done": True,
        "goal_failed": True,
        "heal": True,
        "training_win": True,
        "low_ram": False,
    },
}

_SPEAK_LOCK = threading.Lock()
_SPEAK_STATE_LOCK = threading.Lock()
_SPEAK_STATE: dict[str, Any] = {"speaking": False, "slug": "", "started_at": 0.0}
_RENDER_LOCK = threading.Lock()
_LAST_AUTO_SPEAK_TS = 0.0


def get_speak_state() -> dict[str, Any]:
    """Return a thread-safe snapshot of active local speech playback."""
    with _SPEAK_STATE_LOCK:
        return {
            "speaking": bool(_SPEAK_STATE["speaking"]),
            "slug": str(_SPEAK_STATE["slug"]),
            "started_at": float(_SPEAK_STATE["started_at"]),
        }


def stop_speaking() -> dict[str, Any]:
    """Interrupt active local winsound playback without blocking on _SPEAK_LOCK."""
    if sys.platform != "win32":
        return {"ok": False, "error_code": "windows_only"}
    import winsound

    try:
        winsound.PlaySound(None, winsound.SND_PURGE)
    except RuntimeError:
        pass
    with _SPEAK_STATE_LOCK:
        _SPEAK_STATE["speaking"] = False
        _SPEAK_STATE["slug"] = ""
        _SPEAK_STATE["started_at"] = 0.0
    return {"ok": True, "stopped": True}


def _slugify(raw: str) -> str:
    s = _SLUG_RE.sub("-", str(raw or "").strip().lower()).strip("-")
    return s[:48] or "custom-voice"


def _clamp_num(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    if num != num:
        return default
    return max(lo, min(hi, num))


def _profiles_path(path: Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get("ELORA_VOICE_PROFILES", "").strip()
    return Path(env) if env else DEFAULT_PROFILES_PATH


def _samples_dir(path: Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get("ELORA_VOICE_SAMPLES", "").strip()
    return Path(env) if env else DEFAULT_SAMPLES_DIR


def _read_store(path: Path | None = None) -> dict[str, Any]:
    target = _profiles_path(path)
    if target.is_file():
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("profiles"), list) and data["profiles"]:
                return data
        except (OSError, json.JSONDecodeError):
            pass
    return {
        "active": "elora-core",
        "profiles": [dict(p) for p in _DEFAULT_PROFILES],
        "autonomy": json.loads(json.dumps(_DEFAULT_AUTONOMY)),
    }


def _write_store(data: dict[str, Any], path: Path | None = None) -> None:
    target = _profiles_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=True), encoding="utf-8")
    os.replace(tmp, target)


def _kokoro_paths() -> tuple[Path, Path]:
    model = Path(os.environ.get("ELORA_KOKORO_MODEL", "").strip() or str(DEFAULT_KOKORO_MODEL))
    voices = Path(os.environ.get("ELORA_KOKORO_VOICES", "").strip() or str(DEFAULT_KOKORO_VOICES))
    return model, voices


def list_engines() -> dict[str, bool]:
    """Detect available local synthesis & offline STT backends honestly."""
    from elora import offline_stt

    model, voices = _kokoro_paths()
    kokoro_ready = _has_module("kokoro_onnx") and model.is_file() and voices.is_file()
    return {
        "sapi": sys.platform == "win32",
        "ffmpeg_dsp": bool(shutil.which("ffmpeg")),
        "edge_tts": _has_module("edge_tts"),
        "kokoro": kokoro_ready,
        "vosk_stt": offline_stt.is_available(),
        "piper": _has_module("piper"),
    }


def _has_module(name: str) -> bool:
    import importlib.util

    return importlib.util.find_spec(name) is not None


def get_studio_state(path: Path | None = None) -> dict[str, Any]:
    store = _read_store(path)
    active = str(store.get("active") or "")
    profiles = store.get("profiles") or []
    if profiles and not any(p.get("slug") == active for p in profiles):
        active = str(profiles[0]["slug"])
    autonomy = {**_DEFAULT_AUTONOMY, **(store.get("autonomy") if isinstance(store.get("autonomy"), dict) else {})}
    triggers = {**_DEFAULT_AUTONOMY["triggers"], **(autonomy.get("triggers") if isinstance(autonomy.get("triggers"), dict) else {})}
    autonomy["triggers"] = triggers
    return {
        "ok": True,
        "active": active,
        "profiles": profiles,
        "autonomy": autonomy,
        "engines": list_engines(),
    }


def save_profile(spec: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    """Create or update a custom voice profile."""
    name = str(spec.get("name") or "").strip()[:60]
    if not name:
        return {"ok": False, "error_code": "missing_name"}
    slug = _slugify(str(spec.get("slug") or name))
    profile = {
        "slug": slug,
        "name": name,
        "engine": str(spec.get("engine") or "sapi-dsp").strip()[:24],
        "base_voice": str(spec.get("base_voice") or "").strip()[:160],
        "edge_voice": str(spec.get("edge_voice") or "").strip()[:80],
        "kokoro_voice": str(spec.get("kokoro_voice") or "").strip()[:48],
        "rate": int(round(_clamp_num(spec.get("rate", 0), -10, 10, 0))),
        "pitch_semitones": round(_clamp_num(spec.get("pitch_semitones", 0.0), -6.0, 6.0, 0.0), 2),
        "warmth_db": round(_clamp_num(spec.get("warmth_db", 0.0), -6.0, 9.0, 0.0), 1),
        "presence_db": round(_clamp_num(spec.get("presence_db", 0.0), -6.0, 9.0, 0.0), 1),
        "volume": int(round(_clamp_num(spec.get("volume", 95), 10, 100, 95))),
        "notes": str(spec.get("notes") or "").strip()[:200],
        "created_at": int(time.time()),
    }
    store = _read_store(path)
    profiles = [p for p in store.get("profiles", []) if p.get("slug") != slug]
    profiles.append(profile)
    store["profiles"] = profiles
    if spec.get("activate"):
        store["active"] = slug
    _write_store(store, path)
    return {"ok": True, "profile": profile, "active": store["active"]}


def select_profile(slug: str, path: Path | None = None) -> dict[str, Any]:
    want = _slugify(slug)
    store = _read_store(path)
    if not any(p.get("slug") == want for p in store.get("profiles", [])):
        return {"ok": False, "error_code": "profile_not_found"}
    store["active"] = want
    _write_store(store, path)
    return {"ok": True, "active": want}


def delete_profile(slug: str, path: Path | None = None) -> dict[str, Any]:
    want = _slugify(slug)
    store = _read_store(path)
    remaining = [p for p in store.get("profiles", []) if p.get("slug") != want]
    if len(remaining) == len(store.get("profiles", [])):
        return {"ok": False, "error_code": "profile_not_found"}
    if not remaining:
        return {"ok": False, "error_code": "cannot_delete_last_profile"}
    store["profiles"] = remaining
    if store.get("active") == want:
        store["active"] = str(remaining[0]["slug"])
    _write_store(store, path)
    return {"ok": True, "active": store["active"], "count": len(remaining)}


def set_autonomy_settings(patch: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    store = _read_store(path)
    cur = {**_DEFAULT_AUTONOMY, **(store.get("autonomy") if isinstance(store.get("autonomy"), dict) else {})}
    if "enabled" in patch:
        cur["enabled"] = bool(patch["enabled"])
    if "cooldown_s" in patch:
        cur["cooldown_s"] = int(_clamp_num(patch["cooldown_s"], 5, 3600, 45))
    if "quiet_start_hour" in patch:
        cur["quiet_start_hour"] = int(_clamp_num(patch["quiet_start_hour"], 0, 23, 23))
    if "quiet_end_hour" in patch:
        cur["quiet_end_hour"] = int(_clamp_num(patch["quiet_end_hour"], 0, 23, 7))
    if isinstance(patch.get("triggers"), dict):
        trig = {**_DEFAULT_AUTONOMY["triggers"], **(cur.get("triggers") if isinstance(cur.get("triggers"), dict) else {})}
        for k in _DEFAULT_AUTONOMY["triggers"]:
            if k in patch["triggers"]:
                trig[k] = bool(patch["triggers"][k])
        cur["triggers"] = trig
    store["autonomy"] = cur
    _write_store(store, path)
    return {"ok": True, "autonomy": cur}


def get_active_profile(path: Path | None = None, slug: str | None = None) -> dict[str, Any]:
    state = get_studio_state(path)
    want = _slugify(slug) if slug else state["active"]
    for p in state["profiles"]:
        if p.get("slug") == want:
            return p
    return state["profiles"][0]


def build_ffmpeg_filter(profile: dict[str, Any], sample_rate: int = 22050) -> str:
    """Build deterministic ffmpeg vocal-shaping filter chain for a voice profile."""
    pitch = _clamp_num(profile.get("pitch_semitones", 0.0), -6.0, 6.0, 0.0)
    warmth = _clamp_num(profile.get("warmth_db", 0.0), -6.0, 9.0, 0.0)
    presence = _clamp_num(profile.get("presence_db", 0.0), -6.0, 9.0, 0.0)
    sr = max(8000, min(48000, int(sample_rate)))
    filters: list[str] = []
    if abs(pitch) >= 0.05:
        ratio = round(2.0 ** (pitch / 12.0), 4)
        inv = round(1.0 / ratio, 4)
        # Normalize input rate first (e.g. Kokoro 24kHz) so pitch shift + tempo stay accurate.
        filters.append(f"aresample={sr},asetrate={sr}*{ratio},aresample={sr},atempo={max(0.5, min(2.0, inv))}")
    if abs(warmth) >= 0.1:
        filters.append(f"equalizer=f=180:width_type=o:width=1.4:g={warmth}")
    if abs(presence) >= 0.1:
        filters.append(f"equalizer=f=3200:width_type=o:width=1.5:g={presence}")
    filters.append("highpass=f=70,acompressor=threshold=-18dB:ratio=2.4:attack=10:release=120,loudnorm=I=-16:TP=-1.5:LRA=11")
    return ",".join(filters)


def _render_sapi_wav(text: str, out_wav: Path, profile: dict[str, Any]) -> dict[str, Any]:
    """Render raw SAPI WAV inside an isolated child Python process.

    Running COM in a short-lived subprocess prevents pywin32 ``CoUninitialize``
    ``IUnknown`` release faults from ever destabilizing the HTTP server.
    """
    if sys.platform != "win32":
        return {"ok": False, "error_code": "windows_only"}
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {
            "text": html.escape(text),
            "out": str(out_wav),
            "base_voice": str(profile.get("base_voice") or "").strip(),
            "rate": int(round(_clamp_num(profile.get("rate", 0), -10, 10, 0))),
            "volume": int(round(_clamp_num(profile.get("volume", 95), 10, 100, 95))),
        },
        ensure_ascii=True,
    )
    child_code = (
        "import gc, json, sys, pythoncom, win32com.client\n"
        "cfg = json.loads(sys.stdin.read())\n"
        "pythoncom.CoInitialize()\n"
        "sp = stream = fmt = voices = None\n"
        "try:\n"
        "    sp = win32com.client.Dispatch('SAPI.SpVoice')\n"
        "    want = cfg['base_voice'].lower()\n"
        "    if want:\n"
        "        voices = sp.GetVoices()\n"
        "        for i in range(voices.Count):\n"
        "            v = voices.Item(i)\n"
        "            if want in str(v.GetDescription()).lower():\n"
        "                sp.Voice = v\n"
        "                break\n"
        "            v = None\n"
        "    sp.Rate = cfg['rate']\n"
        "    sp.Volume = cfg['volume']\n"
        "    stream = win32com.client.Dispatch('SAPI.SpFileStream')\n"
        "    fmt = win32com.client.Dispatch('SAPI.SpAudioFormat')\n"
        "    fmt.Type = 22\n"
        "    stream.Format = fmt\n"
        "    stream.Open(cfg['out'], 3, False)\n"
        "    try:\n"
        "        sp.AudioOutputStream = stream\n"
        "        sp.Speak('<speak>' + cfg['text'] + '</speak>', 8)\n"
        "    finally:\n"
        "        stream.Close()\n"
        "finally:\n"
        "    voices = fmt = stream = sp = None\n"
        "    gc.collect()\n"
        "    pythoncom.CoUninitialize()\n"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-B", "-c", child_code],
            input=payload,
            capture_output=True,
            text=True,
            timeout=25.0,
            creationflags=_CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error_code": "sapi_timeout"}
    except OSError as exc:
        return {"ok": False, "error_code": type(exc).__name__}
    if proc.returncode != 0 or not out_wav.is_file() or out_wav.stat().st_size <= 44:
        return {"ok": False, "error_code": "sapi_render_failed"}
    return {"ok": True, "path": str(out_wav), "bytes": out_wav.stat().st_size}


def _render_kokoro_wav(text: str, out_wav: Path, profile: dict[str, Any]) -> dict[str, Any]:
    """Render 100% offline neural speech via kokoro-onnx in a short-lived subprocess.

    Running ONNX Runtime in a child process guarantees its memory is returned to
    the OS immediately after synthesis (safe on 8 GB RAM hosts).
    """
    model, voices = _kokoro_paths()
    if not _has_module("kokoro_onnx") or not model.is_file() or not voices.is_file():
        return {"ok": False, "error_code": "kokoro_unavailable"}
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    voice_name = str(profile.get("kokoro_voice") or "af_heart").strip() or "af_heart"
    rate_int = int(round(_clamp_num(profile.get("rate", 0), -10, 10, 0)))
    speed = round(max(0.7, min(1.35, 1.0 + rate_int * 0.05)), 2)
    payload = json.dumps(
        {"text": text, "out": str(out_wav), "model": str(model), "voices": str(voices), "voice": voice_name, "speed": speed},
        ensure_ascii=True,
    )
    child_code = (
        "import json, sys, wave, numpy as np\n"
        "from kokoro_onnx import Kokoro\n"
        "cfg = json.loads(sys.stdin.read())\n"
        "k = Kokoro(cfg['model'], cfg['voices'])\n"
        "samples, sr = k.create(cfg['text'], voice=cfg['voice'], speed=cfg['speed'], lang='en-us')\n"
        "pcm = np.clip(samples * 32767.0, -32768, 32767).astype('<i2')\n"
        "with wave.open(cfg['out'], 'wb') as wf:\n"
        "    wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(int(sr)); wf.writeframes(pcm.tobytes())\n"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-B", "-c", child_code],
            input=payload,
            capture_output=True,
            text=True,
            timeout=60.0,
            creationflags=_CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error_code": "kokoro_timeout"}
    except OSError as exc:
        return {"ok": False, "error_code": type(exc).__name__}
    if proc.returncode != 0 or not out_wav.is_file() or out_wav.stat().st_size <= 44:
        return {"ok": False, "error_code": "kokoro_render_failed"}
    return {"ok": True, "path": str(out_wav), "bytes": out_wav.stat().st_size, "engine": "kokoro", "voice": voice_name}


def _render_edge_tts_wav(text: str, out_wav: Path, profile: dict[str, Any]) -> dict[str, Any]:
    """Render neural speech via optional edge-tts + ffmpeg to 22.05kHz mono WAV."""
    if not _has_module("edge_tts"):
        return {"ok": False, "error_code": "edge_tts_missing"}
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {"ok": False, "error_code": "ffmpeg_missing"}
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp3 = out_wav.with_suffix(".edge.mp3")
    voice_name = str(profile.get("edge_voice") or "en-US-AriaNeural").strip()
    rate_int = int(round(_clamp_num(profile.get("rate", 0), -10, 10, 0)))
    rate_pct = f"{rate_int * 6:+d}%"
    child_code = (
        "import asyncio, json, sys, edge_tts\n"
        "cfg = json.loads(sys.stdin.read())\n"
        "async def main():\n"
        "    await edge_tts.Communicate(cfg['text'], cfg['voice'], rate=cfg['rate']).save(cfg['out'])\n"
        "asyncio.run(main())\n"
    )
    payload = json.dumps({"text": text, "voice": voice_name, "rate": rate_pct, "out": str(tmp_mp3)}, ensure_ascii=True)
    try:
        proc = subprocess.run(
            [sys.executable, "-B", "-c", child_code],
            input=payload,
            capture_output=True,
            text=True,
            timeout=25.0,
            creationflags=_CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        if proc.returncode != 0 or not tmp_mp3.is_file() or tmp_mp3.stat().st_size <= 0:
            return {"ok": False, "error_code": "edge_tts_failed"}
        conv = subprocess.run(
            [ffmpeg, "-y", "-i", str(tmp_mp3), "-ar", "22050", "-ac", "1", str(out_wav)],
            capture_output=True,
            text=True,
            timeout=20.0,
            creationflags=_CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        if conv.returncode != 0 or not out_wav.is_file() or out_wav.stat().st_size <= 44:
            return {"ok": False, "error_code": "edge_ffmpeg_failed"}
        return {"ok": True, "path": str(out_wav), "bytes": out_wav.stat().st_size, "engine": "edge-tts", "voice": voice_name}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error_code": "edge_tts_timeout"}
    except OSError as exc:
        return {"ok": False, "error_code": type(exc).__name__}
    finally:
        tmp_mp3.unlink(missing_ok=True)


def synthesize_profile(
    text: str,
    *,
    slug: str | None = None,
    profiles_path: Path | None = None,
    samples_dir: Path | None = None,
) -> dict[str, Any]:
    """Synthesize text to a shaped WAV file using the selected custom voice profile."""
    clean = str(text or "").strip()[:1500]
    if not clean:
        return {"ok": False, "error_code": "empty_text"}
    profile = get_active_profile(profiles_path, slug=slug)
    out_dir = _samples_dir(samples_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_wav = out_dir / f".{profile['slug']}.raw.wav"
    final_wav = out_dir / f"{profile['slug']}.wav"

    with _RENDER_LOCK:
        used_engine = "sapi"
        want_eng = str(profile.get("engine") or "").strip().lower()
        raw_res: dict[str, Any] = {"ok": False}
        if want_eng in ("kokoro", "kokoro-onnx", "offline-neural"):
            raw_res = _render_kokoro_wav(clean, raw_wav, profile)
            if raw_res.get("ok"):
                used_engine = "kokoro"
        if not raw_res.get("ok") and want_eng in ("edge-tts", "edge", "neural", "kokoro", "kokoro-onnx", "offline-neural") and _has_module("edge_tts"):
            raw_res = _render_edge_tts_wav(clean, raw_wav, profile)
            if raw_res.get("ok"):
                used_engine = "edge-tts"
        if not raw_res.get("ok"):
            raw_res = _render_sapi_wav(clean, raw_wav, profile)
            used_engine = "sapi"
        if not raw_res.get("ok"):
            return raw_res

        ffmpeg = shutil.which("ffmpeg")
        dsp_applied = False
        if ffmpeg:
            af = build_ffmpeg_filter(profile)
            try:
                proc = subprocess.run(
                    [ffmpeg, "-y", "-i", str(raw_wav), "-af", af, "-ar", "22050", "-ac", "1", str(final_wav)],
                    capture_output=True,
                    text=True,
                    timeout=20.0,
                    creationflags=_CREATE_NO_WINDOW if sys.platform == "win32" else 0,
                )
                if proc.returncode == 0 and final_wav.is_file() and final_wav.stat().st_size > 44:
                    dsp_applied = True
            except (OSError, subprocess.TimeoutExpired):
                dsp_applied = False
        if not dsp_applied:
            os.replace(raw_wav, final_wav)
        else:
            raw_wav.unlink(missing_ok=True)
        size_bytes = final_wav.stat().st_size

    return {
        "ok": True,
        "slug": profile["slug"],
        "name": profile["name"],
        "engine": used_engine,
        "dsp_applied": dsp_applied,
        "path": str(final_wav),
        "bytes": size_bytes,
        "ts": int(time.time()),
    }


def play_wav(wav_path: Path, *, slug: str = "") -> dict[str, Any]:
    """Play a synthesized WAV file locally on Windows speakers (stdlib winsound)."""
    p = Path(wav_path)
    if not p.is_file():
        return {"ok": False, "error_code": "sample_not_found"}
    if sys.platform != "win32":
        return {"ok": False, "error_code": "windows_only"}
    import winsound

    label = _slugify(slug) if slug else str(p.stem)[:48]
    with _SPEAK_LOCK:
        started = time.time()
        with _SPEAK_STATE_LOCK:
            _SPEAK_STATE["speaking"] = True
            _SPEAK_STATE["slug"] = label
            _SPEAK_STATE["started_at"] = started
        try:
            winsound.PlaySound(str(p), winsound.SND_FILENAME | winsound.SND_NODEFAULT)
        finally:
            with _SPEAK_STATE_LOCK:
                if _SPEAK_STATE["started_at"] == started:
                    _SPEAK_STATE["speaking"] = False
                    _SPEAK_STATE["slug"] = ""
                    _SPEAK_STATE["started_at"] = 0.0
    return {"ok": True, "played": str(p)}


def speak_with_profile(
    text: str,
    *,
    slug: str | None = None,
    profiles_path: Path | None = None,
    samples_dir: Path | None = None,
    play: bool = True,
    play_async: bool = False,
) -> dict[str, Any]:
    res = synthesize_profile(text, slug=slug, profiles_path=profiles_path, samples_dir=samples_dir)
    if not res.get("ok"):
        return res
    if play:
        wav_path = Path(res["path"])
        active_slug = str(res.get("slug") or "")
        if play_async:
            threading.Thread(
                target=play_wav,
                args=(wav_path,),
                kwargs={"slug": active_slug},
                name="elora-voice-play",
                daemon=True,
            ).start()
            res["played"] = True
            res["async"] = True
        else:
            pl = play_wav(wav_path, slug=active_slug)
            res["played"] = bool(pl.get("ok"))
    return res


def in_quiet_hours(hour: int, start_hour: int, end_hour: int) -> bool:
    h = int(hour) % 24
    s = int(start_hour) % 24
    e = int(end_hour) % 24
    if s == e:
        return False
    if s < e:
        return s <= h < e
    return h >= s or h < e


def announce_autonomous(
    event_kind: str,
    text: str,
    *,
    profiles_path: Path | None = None,
    now_ts: float | None = None,
    current_hour: int | None = None,
    speak_fn=None,
) -> dict[str, Any]:
    """Speak independently on autonomous events when enabled, outside quiet hours, and off cooldown."""
    global _LAST_AUTO_SPEAK_TS
    state = get_studio_state(profiles_path)
    auto = state["autonomy"]
    if not auto.get("enabled"):
        return {"ok": False, "skipped": "autonomy_disabled"}
    if not auto.get("triggers", {}).get(event_kind, False):
        return {"ok": False, "skipped": "trigger_disabled"}
    hour = time.localtime().tm_hour if current_hour is None else int(current_hour)
    if in_quiet_hours(hour, int(auto.get("quiet_start_hour", 23)), int(auto.get("quiet_end_hour", 7))):
        return {"ok": False, "skipped": "quiet_hours"}
    now = time.time() if now_ts is None else float(now_ts)
    cooldown = max(5, int(auto.get("cooldown_s", 45)))
    if _LAST_AUTO_SPEAK_TS and (now - _LAST_AUTO_SPEAK_TS) < cooldown:
        return {"ok": False, "skipped": "cooldown"}
    _LAST_AUTO_SPEAK_TS = now
    fn = speak_fn or speak_with_profile
    res = fn(text, slug=state["active"], profiles_path=profiles_path, play=True)
    return {"ok": bool(res.get("ok")), "event": event_kind, **res}
