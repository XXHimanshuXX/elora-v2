"""Loop-facing wrappers around the Windows desktop hands (full authority only).

The policy gate refuses every ``desktop.*`` capability unless full authority is
granted. Each wrapper validates arguments strictly using shared helpers from
``elora.hands.desktop`` and locks ``abort_on_user_move=True`` so untrusted
model output cannot disable the user-override guard.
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
    title = args.get("title")
    hwnd = args.get("hwnd")
    return desktop.focus_window(
        pid=desktop.strict_int(args.get("pid")),
        title_contains=title if isinstance(title, str) else None,
        hwnd=hwnd,
    )


def move_window(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    title = args.get("title")
    cur = desktop.get_cursor_pos()
    expected = (int(cur["x"]), int(cur["y"])) if cur.get("ok") else None
    return desktop.move_window(
        hwnd=args.get("hwnd"),
        pid=desktop.strict_int(args.get("pid")),
        title_contains=title if isinstance(title, str) else None,
        x=args.get("x"),
        y=args.get("y"),
        w=args.get("w"),
        h=args.get("h"),
        abort_on_user_move=True,
        expected_cursor=expected,
    )


def snap_window(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    title = args.get("title")
    cur = desktop.get_cursor_pos()
    expected = (int(cur["x"]), int(cur["y"])) if cur.get("ok") else None
    return desktop.snap_window(
        str(args.get("slot") or ""),
        hwnd=args.get("hwnd"),
        pid=desktop.strict_int(args.get("pid")),
        title_contains=title if isinstance(title, str) else None,
        abort_on_user_move=True,
        expected_cursor=expected,
    )


def close_window(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    title = args.get("title")
    cur = desktop.get_cursor_pos()
    expected = (int(cur["x"]), int(cur["y"])) if cur.get("ok") else None
    return desktop.close_window(
        hwnd=args.get("hwnd"),
        pid=desktop.strict_int(args.get("pid")),
        title_contains=title if isinstance(title, str) else None,
        abort_on_user_move=True,
        expected_cursor=expected,
    )


def click(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    x = desktop.strict_int(args.get("x"))
    y = desktop.strict_int(args.get("y"))
    if x is None or y is None:
        return {"ok": False, "error_code": "invalid_coordinates"}
    cur = desktop.get_cursor_pos()
    expected = (int(cur["x"]), int(cur["y"])) if cur.get("ok") else None
    return desktop.click_screen(
        x,
        y,
        button=str(args.get("button") or "left"),
        double=desktop.strict_bool(args.get("double"), False),
        abort_on_user_move=True,
        expected_cursor=expected,
    )


def type_text(args: dict[str, Any], policy: Policy, *, ui_initiated: bool = False) -> dict[str, Any]:
    return desktop.type_text(
        str(args.get("text") or ""),
        press_enter=desktop.strict_bool(args.get("enter"), False),
        abort_on_user_input=not ui_initiated,
    )


def press_key(args: dict[str, Any], policy: Policy, *, ui_initiated: bool = False) -> dict[str, Any]:
    return desktop.send_key(
        str(args.get("key") or ""),
        abort_on_user_input=not ui_initiated,
    )


def capture(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    out = Path(policy.temp_dir) / "agent-capture.png"
    return desktop.capture_screen(out)


def ui_tree(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    title = args.get("title")
    ctype = args.get("control_type")
    return desktop.ui_tree(
        pid=desktop.strict_int(args.get("pid")),
        title_contains=title if isinstance(title, str) else None,
        control_type=ctype if isinstance(ctype, str) else None,
        max_elements=desktop.clamp_max_elements(args.get("max_elements", 60)),
    )


def click_element(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    name = str(args.get("name") or "").strip()
    if not name:
        return {"ok": False, "error_code": "missing_name"}
    title = args.get("title")
    ctype = args.get("control_type")
    return desktop.click_element(
        name,
        control_type=ctype if isinstance(ctype, str) else None,
        pid=desktop.strict_int(args.get("pid")),
        title_contains=title if isinstance(title, str) else None,
        exact=desktop.strict_bool(args.get("exact"), False),
        button=str(args.get("button") or "left"),
        double=desktop.strict_bool(args.get("double"), False),
        prefer_invoke=desktop.strict_bool(args.get("prefer_invoke"), True),
        auto_focus=desktop.strict_bool(args.get("auto_focus"), True),
        abort_on_user_move=True,
    )
