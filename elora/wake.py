"""Wake-word listening: hear a phrase, turn the rest into a queued goal (always-on voice).

The listener loops over bounded ``voice.listen`` windows on the saved microphone.
When a window hears the wake word (default: "elora"), the words after it become a
goal in the durable queue (origin ``voice``), so a running daemon picks it up on
its next cycle. If only the wake word was heard, a short follow-up listen
captures the command.

No new dependencies, no network. Every failure is recorded in ``state/wake.json``
and never raises out of the loop.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WAKE_WORDS = ("elora",)
DEFAULT_WAKE_STATE = "wake.json"
DEFAULT_WAKE_LOG = "wake.jsonl"
_PUNCT = " \t\r\n.,!?;:-\"'"


def parse_wake_words(value: Any = None) -> list[str]:
    """Wake phrases from a string (comma separated), iterable, or env ``ELORA_WAKE_WORDS``."""
    if value is None:
        value = os.environ.get("ELORA_WAKE_WORDS") or ""
    if isinstance(value, str):
        items = [v.strip() for v in value.split(",")]
    else:
        items = [str(v).strip() for v in value]
    words = [" ".join(v.split()).lower() for v in items if str(v).strip()]
    return words or list(DEFAULT_WAKE_WORDS)


def _strip_punct(text: str) -> str:
    return " ".join(str(text or "").split()).strip(_PUNCT)


def split_wake(text: str, wake_words: list[str] | tuple[str, ...] | None = None) -> tuple[bool, str]:
    """Return ``(detected, command)``: does ``text`` contain a wake phrase, and the words after it.

    Matching is case-insensitive on word boundaries so "elora" does not fire on
    "flora" or "explorers". Longer phrases are tried first ("hey elora" before "elora").
    """
    heard = " ".join(str(text or "").split())
    low = heard.lower()
    for phrase in sorted(parse_wake_words(wake_words) if wake_words else list(DEFAULT_WAKE_WORDS), key=len, reverse=True):
        match = re.search(r"(?<![a-z0-9])" + re.escape(phrase) + r"(?![a-z0-9])", low)
        if match:
            command = _strip_punct(heard[match.end():])
            return True, command
    return False, ""


class WakeListener:
    """Continuous voice loop: listen, detect the wake word, queue the command as a goal."""

    def __init__(
        self,
        queue: Any,
        *,
        state_dir: Path | None = None,
        wake_words: Any = None,
        device: str | None = None,
        settings_path: Path | None = None,
        listen_timeout_s: float = 4.0,
        followup_timeout_s: float = 6.0,
        poll_pause_s: float = 0.2,
        lane: str = "coding",
        hands: list[str] | tuple[str, ...] = (),
        listen_fn: Callable[..., dict[str, Any]] | None = None,
        speak_fn: Callable[..., dict[str, Any]] | None = None,
        announce: str = "",
    ) -> None:
        self.queue = queue
        self.state_dir = Path(state_dir) if state_dir else Path(getattr(queue, "path", _ROOT / "state")).parent
        self.wake_words = parse_wake_words(wake_words)
        self.device = str(device or "").strip() or None
        self.settings_path = settings_path
        self.listen_timeout_s = max(0.5, float(listen_timeout_s))
        self.followup_timeout_s = max(0.5, float(followup_timeout_s))
        self.poll_pause_s = max(0.0, float(poll_pause_s))
        self.lane = lane
        self.hands = list(hands)
        self._listen_fn = listen_fn
        self._speak_fn = speak_fn
        self.announce = str(announce or "")
        self._lock = threading.RLock()
        self.cycles = 0
        self.detections = 0
        self.last_heard = ""
        self.last_error = ""
        self.last_goal_id = ""
        self.last_updated_ts = 0
        self.active_device = ""
        self._fallback_default = False

    # ----- internals -----

    def _listen(self, timeout_s: float) -> dict[str, Any]:
        # When the saved/named microphone is gone, fall back to the system default mic.
        device = None if self._fallback_default else self.device
        use_saved = not self._fallback_default
        if self._listen_fn is None:
            from elora import voice

            return voice.listen(timeout_s=timeout_s, device=device, settings_path=self.settings_path, use_saved=use_saved)
        try:
            return dict(
                self._listen_fn(timeout_s=timeout_s, device=device, settings_path=self.settings_path, use_saved=use_saved) or {}
            )
        except TypeError:
            try:
                return dict(self._listen_fn(timeout_s=timeout_s) or {})
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "heard": "", "error": f"{type(exc).__name__}: {exc}", "error_code": "stt_error"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "heard": "", "error": f"{type(exc).__name__}: {exc}", "error_code": "stt_error"}

    def _listen_window(self, timeout_s: float) -> dict[str, Any]:
        res = self._listen(timeout_s)
        if not res.get("ok") and res.get("error_code") == "device_not_found" and not self._fallback_default:
            # The saved or named mic is unplugged: switch to the system default and retry once.
            self._fallback_default = True
            self._append_log({"event": "device_fallback", "error": str(res.get("error") or "")[:300]})
            res = self._listen(timeout_s)
        reported = str(res.get("device") or "").strip()
        if reported:
            self.active_device = reported
        return res

    def _maybe_speak(self, text: str) -> None:
        if not text or self._speak_fn is None:
            return
        try:
            self._speak_fn(text)
        except Exception:  # noqa: BLE001 - speech is best-effort
            pass

    def _append_log(self, record: dict[str, Any]) -> None:
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            with (self.state_dir / DEFAULT_WAKE_LOG).open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": int(time.time()), **record}, ensure_ascii=True) + "\n")
        except OSError:
            pass

    def _write_state(self, *, listening: bool) -> None:
        self.last_updated_ts = int(time.time())
        payload = {
            "pid": os.getpid(),
            "updated_ts": self.last_updated_ts,
            "cycles": self.cycles,
            "detections": self.detections,
            "listening": listening,
            "wake_words": self.wake_words,
            "device": self.active_device or self.device or "",
            "fallback_default": self._fallback_default,
            "last_heard": self.last_heard,
            "last_error": self.last_error,
            "last_goal_id": self.last_goal_id,
        }
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            target = self.state_dir / DEFAULT_WAKE_STATE
            tmp = target.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=True), encoding="utf-8")
            os.replace(tmp, target)
        except OSError:
            pass

    def read_state(self) -> dict[str, Any] | None:
        try:
            data = json.loads((self.state_dir / DEFAULT_WAKE_STATE).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    # ----- goal creation -----

    def handle_utterance(self, heard: str) -> dict[str, Any]:
        """Detect a wake phrase in one utterance. If a command follows, queue it as a goal."""
        text = " ".join(str(heard or "").split())
        if text:
            self.last_heard = text[:300]
        detected, command = split_wake(text, self.wake_words)
        if not detected:
            return {"detected": False, "command": "", "goal": None}
        with self._lock:
            self.detections += 1
        result: dict[str, Any] = {"detected": True, "command": command, "goal": None, "heard": text[:300]}
        if command:
            result["goal"] = self._enqueue(command, text)
        self._append_log({"event": "wake", "heard": text[:300], "command": command[:300], "goal": (result["goal"] or {}).get("id", "")})
        return result

    def _enqueue(self, command: str, heard: str) -> dict[str, Any] | None:
        try:
            goal = self.queue.enqueue(
                command,
                lane=self.lane,
                hands=self.hands,
                origin="voice",
                origin_message=heard[:500],
            )
            self.last_goal_id = str(goal.get("id") or "")
            return goal
        except Exception as exc:  # noqa: BLE001 - queue must never kill the listener
            self.last_error = f"{type(exc).__name__}: {exc}"
            self._append_log({"event": "enqueue_failed", "command": command[:300], "error": self.last_error})
            return None

    # ----- listening loop -----

    def listen_once(self) -> dict[str, Any]:
        """One listen window. Detects the wake word, optionally follows up for the command."""
        res = self._listen_window(self.listen_timeout_s)
        self.cycles += 1
        error_code = str(res.get("error_code") or "")
        if not res.get("ok"):
            # "no_speech" is the normal silent-room result, not an error to keep.
            if error_code == "no_speech":
                self.last_error = ""
                self._write_state(listening=True)
                return {"detected": False, "command": "", "goal": None, "outcome": "silent"}
            self.last_error = str(res.get("error") or error_code or "listen failed")
            self._write_state(listening=error_code != "stt_unavailable")
            return {"detected": False, "command": "", "goal": None, "outcome": "unavailable", "error": self.last_error, "error_code": error_code}
        heard = str(res.get("heard") or "")
        outcome = self.handle_utterance(heard)
        if outcome.get("detected") and not outcome.get("command"):
            # Only the wake word was heard: listen once more for the command.
            self._maybe_speak(self.announce)
            follow = self._listen_window(self.followup_timeout_s)
            follow_text = str(follow.get("heard") or "") if follow.get("ok") else ""
            if follow_text:
                self.last_heard = follow_text[:300]
                command = _strip_punct(follow_text)
                # Drop a repeated wake phrase if the speaker said it again.
                _again, stripped = split_wake(follow_text, self.wake_words)
                if stripped:
                    command = stripped
                if command:
                    outcome["command"] = command
                    outcome["goal"] = self._enqueue(command, f"{heard} {follow_text}".strip())
                    self._append_log({"event": "wake_followup", "heard": follow_text[:300], "command": command[:300], "goal": (outcome["goal"] or {}).get("id", "")})
            outcome["outcome"] = "goal_queued" if outcome.get("goal") else "wake_only"
        elif outcome.get("detected"):
            outcome["outcome"] = "goal_queued" if outcome.get("goal") else "wake_only"
        else:
            outcome["outcome"] = "no_wake"
        self.last_error = ""
        self._write_state(listening=True)
        return outcome

    def run(self, *, stop_event: threading.Event | None = None, max_cycles: int | None = None) -> dict[str, Any]:
        """Listen continuously until ``stop_event`` is set or ``max_cycles`` windows ran."""
        stop = stop_event or threading.Event()
        permanent_error = ""
        while not stop.is_set():
            outcome = self.listen_once()
            if outcome.get("error_code") == "stt_unavailable":
                permanent_error = str(outcome.get("error") or "STT unavailable")
                break
            if max_cycles is not None and self.cycles >= max_cycles:
                break
            if outcome.get("outcome") == "no_wake":
                stop.wait(self.poll_pause_s) if stop is not None else time.sleep(self.poll_pause_s)
        self._write_state(listening=False)
        return {"cycles": self.cycles, "detections": self.detections, "error": permanent_error, "last_error": self.last_error}

    def status(self) -> dict[str, Any]:
        state = self.read_state() or {}
        return {
            "wake_words": self.wake_words,
            "state": state,
        }


def wake_status(state_dir: Path | None = None, *, stale_after_s: int = 60) -> dict[str, Any]:
    """Summary of the wake listener heartbeat from ``state/wake.json``."""
    state_dir = Path(state_dir) if state_dir else _ROOT / "state"
    path = state_dir / DEFAULT_WAKE_STATE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"present": False, "alive": False, "state": {}}
    if not isinstance(data, dict):
        return {"present": False, "alive": False, "state": {}}
    age = int(time.time()) - int(data.get("updated_ts") or 0)
    return {"present": True, "alive": age <= stale_after_s and bool(data.get("listening")), "age_s": age, "state": data}
