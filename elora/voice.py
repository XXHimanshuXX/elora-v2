"""Voice: speech out (TTS) and speech in (STT) using Windows SAPI (GOD Goal slice 9).

TTS uses the Windows Speech API (SAPI.SpVoice). STT uses an in-process SAPI
recognizer (SAPI.SpInprocRecognizer + SpInProcRecoContext). The in-process
recognizer is required so the input device can be chosen: the shared
recognizer is owned by the OS and refuses AudioInput changes while running.

The preferred input microphone is saved in ``state/voice.json`` (override with
the ``ELORA_VOICE_SETTINGS`` env var or a ``settings_path`` argument) so the
owner can point ELORA at a headset when the built-in laptop mic is broken.

No new dependencies, no network. If the platform or SAPI is unavailable, every
function returns a structured result explaining why instead of raising.
"""

from __future__ import annotations

import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SETTINGS_PATH = _ROOT / "state" / "voice.json"
MAX_LISTEN_TIMEOUT_S = 15.0
_AUDIO_INPUT_CATEGORY = r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\AudioInput"


class VoiceUnavailable(RuntimeError):
    pass


# --------------------------------------------------------------------------
# Saved settings (preferred input device)
# --------------------------------------------------------------------------


def _settings_path(settings_path: Path | None = None) -> Path:
    if settings_path is not None:
        return Path(settings_path)
    env = os.environ.get("ELORA_VOICE_SETTINGS")
    return Path(env) if env else DEFAULT_SETTINGS_PATH


def _read_settings(settings_path: Path | None = None) -> dict[str, Any]:
    try:
        data = json.loads(_settings_path(settings_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_settings(data: dict[str, Any], settings_path: Path | None = None) -> None:
    target = _settings_path(settings_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=True), encoding="utf-8")
    os.replace(tmp, target)


def get_preferred_input_device(settings_path: Path | None = None) -> str:
    """Saved preferred microphone name, or '' when the system default is used."""
    return str(_read_settings(settings_path).get("input_device") or "").strip()


def get_tts_settings(settings_path: Path | None = None) -> dict[str, Any]:
    """Saved TTS voice name and rate (-10..10)."""
    data = _read_settings(settings_path)
    try:
        rate = max(-10, min(10, int(data.get("tts_rate", 0))))
    except (TypeError, ValueError):
        rate = 0
    return {"voice": str(data.get("tts_voice") or "").strip(), "rate": rate}


def set_tts_settings(
    *,
    voice_name: str | None = None,
    rate: int | None = None,
    settings_path: Path | None = None,
) -> dict[str, Any]:
    """Persist preferred TTS voice name and speaking rate."""
    data = _read_settings(settings_path)
    if voice_name is not None:
        data["tts_voice"] = str(voice_name).strip()[:200]
    if rate is not None:
        data["tts_rate"] = max(-10, min(10, int(rate)))
    _write_settings(data, settings_path)
    return {"ok": True, **get_tts_settings(settings_path)}


def match_input_device(device: str, devices: list[str]) -> str:
    """Resolve a device name, substring or 1-based index to an installed device name."""
    want = str(device or "").strip()
    if not want:
        return ""
    for name in devices:
        if name == want:
            return name
    if want.isdigit():
        idx = int(want)
        if 1 <= idx <= len(devices):
            return devices[idx - 1]
    low = want.lower()
    for name in devices:
        if low in name.lower():
            return name
    return ""


def set_preferred_input_device(device: str, settings_path: Path | None = None) -> dict[str, Any]:
    """Save the preferred microphone. ``device`` may be a name, substring, index, or '' to reset."""
    want = str(device or "").strip()
    if sys.platform != "win32":
        return {"ok": False, "error": "STT unavailable on this platform", "available": []}
    devices = list_input_devices()
    if not want or want.lower() in ("default", "auto", "system"):
        data = _read_settings(settings_path)
        data.pop("input_device", None)
        _write_settings(data, settings_path)
        return {"ok": True, "input_device": "", "available": devices}
    chosen = match_input_device(want, devices)
    if not chosen:
        return {"ok": False, "error": f"input device not found: {want}", "available": devices}
    data = _read_settings(settings_path)
    data["input_device"] = chosen
    _write_settings(data, settings_path)
    return {"ok": True, "input_device": chosen, "available": devices}


# --------------------------------------------------------------------------
# TTS (speech out)
# --------------------------------------------------------------------------


@contextmanager
def _com():
    """Initialize COM for the calling thread (HTTP handlers run in worker threads)."""
    if sys.platform != "win32":
        yield
        return
    import pythoncom

    pythoncom.CoInitialize()
    try:
        yield
    finally:
        pythoncom.CoUninitialize()


def _sapi_voice():
    import win32com.client

    return win32com.client.Dispatch("SAPI.SpVoice")


def list_voices() -> list[str]:
    """Names of installed SAPI voices (empty on non-Windows/failed)."""
    if sys.platform != "win32":
        return []
    try:
        with _com():
            sp = _sapi_voice()
            voices = sp.GetVoices()
            result = [str(voices.Item(i).GetDescription()) for i in range(voices.Count)]
            voices = None
            sp = None
        return result
    except Exception:  # noqa: BLE001
        return []


def speak(text: str, *, voice_name: str | None = None, rate: int = 0, wait: bool = True) -> dict[str, Any]:
    """Speak ``text`` through the local audio device. Returns a structured result."""
    text = str(text or "").strip()
    if not text:
        return {"ok": False, "error": "empty text", "spoken": ""}
    if sys.platform != "win32":
        return {"ok": False, "error": "TTS unavailable on this platform", "spoken": ""}
    try:
        import win32com.client

        with _com():
            speaker = win32com.client.Dispatch("SAPI.SpVoice")
            if voice_name:
                for i in range(speaker.GetVoices().Count):
                    v = speaker.GetVoices().Item(i)
                    if str(v.GetDescription()).lower().find(voice_name.lower()) >= 0:
                        speaker.Voice = v
                        break
            speaker.Rate = max(-10, min(10, int(rate)))
            # SAPI flags: 1 = async (SVSFlagsAsync), 0 = wait until finished
            speaker.Speak(text, 0 if wait else 1)
            speaker = None  # release COM object before uninitializing the apartment
        return {"ok": True, "spoken": text, "voice": voice_name or "default"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "spoken": ""}


# --------------------------------------------------------------------------
# STT (speech in)
# --------------------------------------------------------------------------


def _strip_sapi_result(text: str) -> str:
    return " ".join(str(text or "").strip().split())


def _input_tokens() -> list[Any]:
    """Object tokens for installed audio input devices. Call inside an initialized COM block."""
    import win32com.client

    cat = win32com.client.Dispatch("SAPI.SpObjectTokenCategory")
    cat.SetId(_AUDIO_INPUT_CATEGORY, False)
    toks = cat.EnumerateTokens()
    return [toks.Item(i) for i in range(toks.Count)]


def list_input_devices() -> list[str]:
    """Names of SAPI audio input devices (microphones/headsets) the OS exposes."""
    if sys.platform != "win32":
        return []
    try:
        with _com():
            toks = _input_tokens()
            result = [str(tok.GetDescription()) for tok in toks]
            toks.clear()
            toks = None
        return result
    except Exception:  # noqa: BLE001
        return []


def _apply_input_device(recog: Any, device: str) -> str:
    """Bind an in-process recognizer to a named input device. Returns the chosen name or ''."""
    with _com():
        devices = list_input_devices()
        chosen = match_input_device(device, devices)
        if not chosen:
            return ""
        for tok in _input_tokens():
            if str(tok.GetDescription()) == chosen:
                recog.AudioInput = tok
                return chosen
    return ""


def _make_recognizer_events() -> type:
    """Build the SAPI recognizer event handler class (pywin32 needs a class, not an instance)."""

    class _RecognizerEvents:
        def __init__(self) -> None:
            self.heard: list[str] = []
            self.done = False

        def OnRecognition(self, stream, pos, rtype, result) -> None:
            try:
                self.heard.append(_strip_sapi_result(str(result.PhraseInfo.GetText())))
            except Exception:  # noqa: BLE001
                pass
            finally:
                self.done = True

        def OnEndStream(self, *args) -> None:
            self.done = True

    return _RecognizerEvents


def _listen_once(timeout_s: float, device: str | None = None) -> dict[str, Any]:
    """Capture one utterance from the named (or system default) microphone, bounded in time."""
    import pythoncom
    import win32com.client

    with _com():
        recog = win32com.client.Dispatch("SAPI.SpInprocRecognizer")
        chosen = ""
        if device:
            chosen = _apply_input_device(recog, device)
            if not chosen:
                return {
                    "heard": "",
                    "device": "",
                    "error": f"input device not found: {device}",
                    "error_code": "device_not_found",
                }
        else:
            try:
                chosen = str(recog.AudioInput.GetDescription())
            except Exception:  # noqa: BLE001
                chosen = ""
        ctx = win32com.client.DispatchWithEvents("SAPI.SpInProcRecoContext", _make_recognizer_events())
        ctx.Recognizer = recog
        grammar = ctx.CreateGrammar(0)
        grammar.DictationSetState(1)
        deadline = time.time() + max(0.5, float(timeout_s))
        try:
            while time.time() < deadline and not ctx.done:
                pythoncom.PumpWaitingMessages()
                time.sleep(0.05)
        finally:
            try:
                grammar.DictationSetState(0)
            except Exception:  # noqa: BLE001
                pass
        heard = ctx.heard[-1] if ctx.heard else ""
        grammar = None
        ctx = None
        recog = None  # release COM objects before uninitializing the apartment
        return {"heard": heard, "device": chosen, "error": "", "error_code": ""}


def listen(*, timeout_s: float = 6.0, device: str | None = None, settings_path: Path | None = None, use_saved: bool = True) -> dict[str, Any]:
    """Listen once through the nominated, saved preferred, or system default microphone.

    Set ``use_saved=False`` to ignore the saved preference and use the system default.
    """
    if sys.platform != "win32":
        return {"ok": False, "error": "STT unavailable on this platform", "error_code": "stt_unavailable", "heard": "", "device": ""}
    timeout_s = max(0.5, min(MAX_LISTEN_TIMEOUT_S, float(timeout_s)))
    requested = str(device or "").strip() or (get_preferred_input_device(settings_path) if use_saved else "")
    try:
        res = _listen_once(timeout_s, device=requested or None)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "error_code": "stt_error",
            "heard": "",
            "device": "",
        }
    if res.get("error_code"):
        return {
            "ok": False,
            "error": res.get("error", "listen failed"),
            "error_code": res["error_code"],
            "heard": "",
            "device": res.get("device", ""),
        }
    if res["heard"]:
        return {"ok": True, "heard": res["heard"], "device": res["device"]}
    return {
        "ok": False,
        "error": "no speech recognized",
        "error_code": "no_speech",
        "heard": "",
        "device": res["device"],
    }


def status(settings_path: Path | None = None) -> dict[str, Any]:
    voices = list_voices()
    devices = list_input_devices()
    tts_cfg = get_tts_settings(settings_path)
    return {
        "platform": sys.platform,
        "tts": bool(voices),
        "voices": voices,
        "tts_voice": tts_cfg["voice"],
        "tts_rate": tts_cfg["rate"],
        "stt": bool(devices),
        "input_devices": devices,
        "preferred_input_device": get_preferred_input_device(settings_path),
    }


def measure_input_level(*, duration_s: float = 1.0, device: str | None = None, settings_path: Path | None = None) -> dict[str, Any]:
    """Sample live PCM microphone amplitude (0..1 peak/rms, dBFS) via Windows winmm."""
    if sys.platform != "win32":
        return {"ok": False, "error": "mic level meter unavailable on this platform", "peak": 0.0, "rms": 0.0, "db": -96.0}
    import ctypes
    import math
    import struct

    dur = max(0.3, min(3.0, float(duration_s)))
    requested = str(device or "").strip() or get_preferred_input_device(settings_path)
    winmm = ctypes.windll.winmm
    # Locate winmm waveIn device ID matching preferred/requested name (WAVE_MAPPER = -1)
    dev_id = -1
    matched_name = "system default"

    class _WAVEINCAPSW(ctypes.Structure):
        _fields_ = [
            ("wMid", ctypes.c_ushort),
            ("wPid", ctypes.c_ushort),
            ("vDriverVersion", ctypes.c_uint),
            ("szPname", ctypes.c_wchar * 32),
            ("dwFormats", ctypes.c_uint),
            ("wChannels", ctypes.c_ushort),
            ("wReserved1", ctypes.c_ushort),
        ]

    if requested:
        want = requested.lower()
        n_devs = winmm.waveInGetNumDevs()
        for idx in range(n_devs):
            caps = _WAVEINCAPSW()
            if winmm.waveInGetDevCapsW(idx, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                pname = str(caps.szPname).strip()
                if pname and (pname.lower() in want or want in pname.lower()):
                    dev_id = idx
                    matched_name = pname
                    break

    class _WAVEFORMATEX(ctypes.Structure):
        _fields_ = [
            ("wFormatTag", ctypes.c_ushort),
            ("nChannels", ctypes.c_ushort),
            ("nSamplesPerSec", ctypes.c_uint),
            ("nAvgBytesPerSec", ctypes.c_uint),
            ("nBlockAlign", ctypes.c_ushort),
            ("wBitsPerSample", ctypes.c_ushort),
            ("cbSize", ctypes.c_ushort),
        ]

    class _WAVEHDR(ctypes.Structure):
        _fields_ = [
            ("lpData", ctypes.c_void_p),
            ("dwBufferLength", ctypes.c_uint),
            ("dwBytesRecorded", ctypes.c_uint),
            ("dwUser", ctypes.c_size_t),
            ("dwFlags", ctypes.c_uint),
            ("dwLoops", ctypes.c_uint),
            ("lpNext", ctypes.c_void_p),
            ("reserved", ctypes.c_size_t),
        ]

    rate = 16000
    fmt = _WAVEFORMATEX(1, 1, rate, rate * 2, 2, 16, 0)
    hwi = ctypes.c_void_p()
    rc = winmm.waveInOpen(ctypes.byref(hwi), dev_id, ctypes.byref(fmt), 0, 0, 0)
    if rc != 0:
        return {"ok": False, "error": f"waveInOpen failed (code {rc})", "device": matched_name, "peak": 0.0, "rms": 0.0, "db": -96.0}

    n_bytes = int(rate * dur) * 2
    buf = ctypes.create_string_buffer(n_bytes)
    hdr = _WAVEHDR(ctypes.cast(buf, ctypes.c_void_p), n_bytes, 0, 0, 0, 0, None, 0)
    try:
        winmm.waveInPrepareHeader(hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
        winmm.waveInAddBuffer(hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
        winmm.waveInStart(hwi)
        time.sleep(dur + 0.08)
        winmm.waveInStop(hwi)
        winmm.waveInUnprepareHeader(hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
    finally:
        winmm.waveInClose(hwi)

    recorded = int(hdr.dwBytesRecorded)
    recorded -= recorded % 2
    if recorded <= 0:
        return {"ok": True, "device": matched_name, "peak": 0.0, "rms": 0.0, "db": -96.0, "heard_audio": False, "bytes": 0}
    samples = struct.unpack(f"<{recorded // 2}h", buf.raw[:recorded])
    peak_i = max(abs(s) for s in samples)
    rms_i = math.sqrt(sum(s * s for s in samples) / len(samples))
    peak = round(peak_i / 32768.0, 4)
    rms = round(rms_i / 32768.0, 4)
    db = round(20.0 * math.log10(max(rms, 1e-5)), 1)
    return {
        "ok": True,
        "device": matched_name,
        "peak": peak,
        "rms": rms,
        "db": db,
        "heard_audio": peak >= 0.015,
        "bytes": recorded,
    }
