"""Voice hand: let the agent speak through the local speakers (owner authority)."""

from __future__ import annotations

from typing import Any

from elora.config import Policy


def speak_text(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    """Speak text with Windows SAPI. Returns the spoken text and voice."""
    text = args.get("text")
    if not isinstance(text, str) or not text.strip():
        return {"ok": False, "error": "missing_text"}
    if len(text) > 2000:
        return {"ok": False, "error": "text_too_long"}
    voice_name = args.get("voice")
    if voice_name is not None and not isinstance(voice_name, str):
        voice_name = None
    rate_raw = args.get("rate", 0)
    rate = int(rate_raw) if isinstance(rate_raw, int) and not isinstance(rate_raw, bool) else 0
    from elora.voice import speak

    res = speak(text.strip(), voice_name=voice_name or None, rate=max(-10, min(10, rate)), wait=True)
    if not res.get("ok"):
        return {"ok": False, "error": str(res.get("error") or "tts failed")}
    return {"ok": True, "spoken": str(res.get("spoken") or text)[:400], "voice": str(res.get("voice") or "default")}
