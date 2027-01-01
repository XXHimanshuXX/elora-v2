"""ELORA Floating Desktop Orb (Slice 4) — borderless, always-on-top presence widget.

Uses Python stdlib Tkinter only (zero Electron/WebView bloat). Polls the local
``http://127.0.0.1:<port>/api/v2/snapshot`` endpoint using the token extracted
from ``/v2`` (never printed, never placed in any URL), tilts its inner reticle
toward the real OS cursor, opens ``/v2`` on click, and exposes 1-click Halt.

Usage:
    python -B -m elora.orb --port 8765
"""

from __future__ import annotations

import argparse
import json
import re
import tkinter as tk
import urllib.error
import urllib.request
import webbrowser
from typing import Any

_CANVAS_BG = "#07080b"
_SURFACE = "#0d0f14"
_HAIRLINE = "#2d323d"
_INK = "#eceff4"
_SEC = "#7a8291"
_VERMILION = "#ff551a"
_LED_OK = "#22c55e"


def fetch_token(base_url: str, timeout_s: float = 2.0) -> str:
    """Fetch per-launch token from the loopback /v2 meta tag (never printed or logged)."""
    try:
        with urllib.request.urlopen(f"{base_url}/v2", timeout=timeout_s) as r:
            html = r.read().decode("utf-8", errors="ignore")
    except (OSError, urllib.error.URLError):
        return ""
    m = re.search(r'name="elora-token" content="([^"]+)"', html)
    return m.group(1) if m else ""


def fetch_snapshot(base_url: str, token: str, timeout_s: float = 2.0) -> dict[str, Any] | None:
    if not token:
        return None
    req = urllib.request.Request(
        f"{base_url}/api/v2/snapshot",
        headers={"X-Elora-Client": "ui", "X-Elora-Token": token},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as r:
            return json.loads(r.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, ValueError):
        return None


def trigger_halt(base_url: str, token: str, timeout_s: float = 2.0) -> bool:
    if not token:
        return False
    req = urllib.request.Request(
        f"{base_url}/api/v2/halt",
        data=b'{"reason":"orb_halt"}',
        headers={
            "X-Elora-Client": "ui",
            "X-Elora-Token": token,
            "Origin": base_url,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as r:
            return r.status == 200
    except (OSError, urllib.error.URLError):
        return False


class FloatingOrbApp:
    """Compact 96x120 borderless always-on-top spatial companion."""

    def __init__(self, *, port: int = 8765) -> None:
        self.base_url = f"http://127.0.0.1:{port}"
        self.token = fetch_token(self.base_url)
        self.state = "offline"
        self.armed = False
        self.unrestricted = False
        self._drag_off = (0, 0)
        self._moved = False

        self.root = tk.Tk()
        self.root.title("ELORA Orb")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=_CANVAS_BG)
        try:
            self.root.attributes("-alpha", 0.94)
        except tk.TclError:
            pass
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.root.geometry(f"98x122+{sw - 122}+{sh - 180}")

        self.canvas = tk.Canvas(
            self.root, width=98, height=96, bg=_CANVAS_BG, highlightthickness=1, highlightbackground=_HAIRLINE
        )
        self.canvas.pack(side="top", fill="x")
        self.outer = self.canvas.create_oval(11, 10, 87, 86, outline=_INK, width=1.5)
        self.mid = self.canvas.create_oval(22, 21, 76, 75, outline=_SEC, width=1, dash=(4, 3))
        self.eye_l = self.canvas.create_rectangle(36, 42, 43, 49, fill=_LED_OK, outline="")
        self.eye_r = self.canvas.create_rectangle(55, 42, 62, 49, fill=_LED_OK, outline="")
        self.lbl = self.canvas.create_text(49, 64, text="STBY", fill=_INK, font=("Consolas", 8, "bold"))

        self.halt_btn = tk.Button(
            self.root,
            text="停止 HALT",
            command=self._on_halt,
            bg=_SURFACE,
            fg=_VERMILION,
            activebackground=_VERMILION,
            activeforeground=_CANVAS_BG,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=_VERMILION,
            font=("Consolas", 8, "bold"),
            cursor="hand2",
        )
        self.halt_btn.pack(side="bottom", fill="x", ipady=2)

        self.canvas.bind("<ButtonPress-1>", self._drag_start)
        self.canvas.bind("<B1-Motion>", self._drag_move)
        self.canvas.bind("<ButtonRelease-1>", self._drag_end)
        self.root.bind("<Escape>", lambda _e: self.root.destroy())

        self._poll()
        self._tilt()

    def _drag_start(self, ev) -> None:
        self._drag_off = (ev.x, ev.y)
        self._moved = False

    def _drag_move(self, ev) -> None:
        dx = abs(ev.x - self._drag_off[0])
        dy = abs(ev.y - self._drag_off[1])
        if dx + dy > 4:
            self._moved = True
        nx = self.root.winfo_pointerx() - self._drag_off[0]
        ny = self.root.winfo_pointery() - self._drag_off[1]
        self.root.geometry(f"+{nx}+{ny}")

    def _drag_end(self, _ev) -> None:
        if not self._moved:
            webbrowser.open(f"{self.base_url}/v2")

    def _on_halt(self) -> None:
        if not self.token:
            self.token = fetch_token(self.base_url)
        trigger_halt(self.base_url, self.token)
        self.state = "halted"
        self._paint()

    def _paint(self) -> None:
        urgent = self.state in ("halted", "alert") or self.armed or self.unrestricted
        stroke = _VERMILION if urgent else (_SEC if self.state == "offline" else _INK)
        eye = _VERMILION if urgent else (_SEC if self.state == "offline" else _LED_OK)
        self.canvas.configure(highlightbackground=stroke)
        self.canvas.itemconfigure(self.outer, outline=stroke)
        self.canvas.itemconfigure(self.eye_l, fill=eye)
        self.canvas.itemconfigure(self.eye_r, fill=eye)
        self.canvas.itemconfigure(self.lbl, text=self.state[:4].upper(), fill=stroke)

    def _tilt(self) -> None:
        try:
            px = self.root.winfo_pointerx() - (self.root.winfo_rootx() + 49)
            py = self.root.winfo_pointery() - (self.root.winfo_rooty() + 48)
            ox = max(-4, min(4, int(px / 120)))
            oy = max(-3, min(3, int(py / 120)))
            self.canvas.coords(self.eye_l, 36 + ox, 42 + oy, 43 + ox, 49 + oy)
            self.canvas.coords(self.eye_r, 55 + ox, 42 + oy, 62 + ox, 49 + oy)
        except tk.TclError:
            return
        self.root.after(80, self._tilt)

    def _poll(self) -> None:
        if not self.token:
            self.token = fetch_token(self.base_url)
        snap = fetch_snapshot(self.base_url, self.token)
        if snap and snap.get("ok"):
            self.state = str((snap.get("presence") or {}).get("state") or "standby")
            auth = snap.get("authority") or {}
            self.armed = bool(auth.get("desktop_armed"))
            self.unrestricted = bool(auth.get("unrestricted"))
        else:
            self.state = "offline"
            self.token = ""
        self._paint()
        self.root.after(2000, self._poll)

    def run(self) -> None:
        self.root.mainloop()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ELORA floating desktop presence orb")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args(argv)
    FloatingOrbApp(port=args.port).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
