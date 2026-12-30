"""Loop-facing wrappers around the Windows desktop hands (full authority only).

The policy gate refuses every ``desktop.*`` capability unless full authority is
granted. Each wrapper just forwards to ``elora.hands.desktop`` so the same
tested implementation serves both the UI (/api/action) and the agent loop.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from elora.config import Policy
from elora.hands import desktop


def windows_list(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    return {"ok": True, "windows": desktop.list_windows()}


def open_app(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    return desktop.open_app(str(args.get("target") or ""))


def open_url(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    return desktop.open_url(str(args.get("url") or ""))


def focus_window(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    pid = args.get("pid")
    title = args.get("title")
    return desktop.focus_window(
        pid=int(pid) if isinstance(pid, int) and not isinstance(pid, bool) else None,
        title_contains=str(title) if isinstance(title, str) else None,
    )


def click(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    x = args.get("x")
    y = args.get("y")
    if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, int) or not isinstance(y, int):
        return {"ok": False, "error": "invalid_coordinates"}
    return desktop.click_screen(
        x,
        y,
        button=str(args.get("button") or "left"),
        double=bool(args.get("double", False)),
    )


def type_text(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    return desktop.type_text(str(args.get("text") or ""), press_enter=bool(args.get("enter", False)))


def press_key(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    return desktop.send_key(str(args.get("key") or ""))


def capture(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    out = Path(policy.temp_dir) / "agent-capture.png"
    return desktop.capture_screen(out)


def ui_tree(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    pid = args.get("pid")
    title = args.get("title")
    ctype = args.get("control_type")
    max_el = args.get("max_elements", 60)
    if isinstance(max_el, bool) or not isinstance(max_el, int):
        max_el = 60
    return desktop.ui_tree(
        pid=int(pid) if isinstance(pid, int) and not isinstance(pid, bool) else None,
        title_contains=str(title) if isinstance(title, str) else None,
        control_type=str(ctype) if isinstance(ctype, str) else None,
        max_elements=max(1, min(200, max_el)),
    )


def click_element(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    name = str(args.get("name") or "").strip()
    if not name:
        return {"ok": False, "error": "missing_name"}
    pid = args.get("pid")
    title = args.get("title")
    ctype = args.get("control_type")
    return desktop.click_element(
        name,
        control_type=str(ctype) if isinstance(ctype, str) else None,
        pid=int(pid) if isinstance(pid, int) and not isinstance(pid, bool) else None,
        title_contains=str(title) if isinstance(title, str) else None,
        exact=bool(args.get("exact", False)),
        button=str(args.get("button") or "left"),
        double=bool(args.get("double", False)),
        abort_on_user_move=bool(args.get("abort_on_user_move", True)),
    )
