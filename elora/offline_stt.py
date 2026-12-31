"""100% offline speech-to-text via Vosk in a short-lived subprocess.

Mirrors ``elora/voice_studio.py``'s Kokoro design: runs Vosk in an isolated
child process so acoustic model RAM is returned to the OS immediately after
transcription (safe on 8 GB RAM Windows hosts). Zero cloud keys or internet.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_VOSK_MODEL = Path(r"D:\Models\vosk\vosk-model-small-en-us-0.15")
_CREATE_NO_WINDOW = 0x08000000


def model_path() -> Path:
    return Path(os.environ.get("ELORA_VOSK_MODEL", "").strip() or str(DEFAULT_VOSK_MODEL))


def is_available() -> bool:
    """Return True when vosk + local model directory + ffmpeg are ready."""
    mp = model_path()
    return bool(
        importlib.util.find_spec("vosk") is not None
        and mp.is_dir()
        and (mp / "conf").is_dir()
        and shutil.which("ffmpeg")
    )


def transcribe_wav(audio_path: str | Path, *, timeout_s: float = 45.0) -> dict[str, Any]:
    """Transcribe any audio file offline via ffmpeg (16kHz mono PCM) + Vosk child process."""
    src = Path(audio_path)
    if not src.is_file():
        return {"ok": False, "error_code": "audio_not_found"}
    mp = model_path()
    if importlib.util.find_spec("vosk") is None or not mp.is_dir():
        return {"ok": False, "error_code": "vosk_unavailable"}
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {"ok": False, "error_code": "ffmpeg_missing"}

    with tempfile.TemporaryDirectory() as td:
        pcm_wav = Path(td) / "input_16k.wav"
        try:
            conv = subprocess.run(
                [ffmpeg, "-y", "-i", str(src), "-ar", "16000", "-ac", "1", "-sample_fmt", "s16", str(pcm_wav)],
                capture_output=True,
                text=True,
                timeout=20.0,
                creationflags=_CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "error_code": "ffmpeg_timeout"}
        except OSError as exc:
            return {"ok": False, "error_code": type(exc).__name__}
        if conv.returncode != 0 or not pcm_wav.is_file() or pcm_wav.stat().st_size <= 44:
            return {"ok": False, "error_code": "ffmpeg_convert_failed"}

        payload = json.dumps({"model": str(mp), "wav": str(pcm_wav)}, ensure_ascii=True)
        child_code = (
            "import json, sys, wave\n"
            "from vosk import Model, KaldiRecognizer, SetLogLevel\n"
            "SetLogLevel(-1)\n"
            "cfg = json.loads(sys.stdin.read())\n"
            "m = Model(cfg['model'])\n"
            "rec = KaldiRecognizer(m, 16000)\n"
            "with wave.open(cfg['wav'], 'rb') as wf:\n"
            "    while True:\n"
            "        chunk = wf.readframes(4000)\n"
            "        if not chunk:\n"
            "            break\n"
            "        rec.AcceptWaveform(chunk)\n"
            "print(rec.FinalResult())\n"
        )
        try:
            proc = subprocess.run(
                [sys.executable, "-B", "-c", child_code],
                input=payload,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                creationflags=_CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "error_code": "vosk_timeout"}
        except OSError as exc:
            return {"ok": False, "error_code": type(exc).__name__}
        if proc.returncode != 0:
            return {"ok": False, "error_code": "vosk_failed"}
        try:
            parsed = json.loads((proc.stdout or "").strip() or "{}")
        except json.JSONDecodeError:
            return {"ok": False, "error_code": "vosk_bad_output"}
        text = str(parsed.get("text") or "").strip()
        return {"ok": True, "engine": "vosk", "model": mp.name, "text": text}
