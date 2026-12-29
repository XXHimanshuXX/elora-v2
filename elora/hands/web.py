"""Web fetch hand: read-only HTTPS GET with bounded size (full authority only).

Redirects are refused (same opener policy as the router), only https:// URLs
are accepted, the response body is capped, and the text is returned as-is for
the model to read. No cookies, no credentials, no environment proxy.
"""

from __future__ import annotations

import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from elora.config import Policy
from elora.router import build_opener

MAX_BYTES = 512 * 1024
MAX_CHARS = 20000
TIMEOUT_S = 20.0


def fetch_url(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    """Fetch one https:// URL (GET) and return bounded UTF-8 text."""
    url = args.get("url")
    if not isinstance(url, str) or not url.strip():
        return {"ok": False, "error": "missing_url"}
    url = url.strip()
    parsed = urllib.parse.urlsplit(url)
    schemes = ("https", "http") if bool(getattr(policy, "unrestricted", False)) else ("https",)
    if parsed.scheme.lower() not in schemes or not parsed.hostname:
        return {"ok": False, "error": "https_only"}
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "ELORA/2 (local agent)",
            "Accept": "text/html,application/json,text/plain,*/*",
        },
        method="GET",
    )
    opener = build_opener(allow_env_proxy=False)
    try:
        with opener.open(req, timeout=TIMEOUT_S) as resp:
            status = int(getattr(resp, "status", 200))
            content_type = str(resp.headers.get("Content-Type") or "")
            raw = resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        return {"ok": False, "error": f"http_{exc.code}"}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {"ok": False, "error": type(exc).__name__}
    truncated = len(raw) > MAX_BYTES
    text = raw[:MAX_BYTES].decode("utf-8", errors="replace")
    limit = MAX_CHARS
    max_chars = args.get("max_chars")
    if isinstance(max_chars, int) and not isinstance(max_chars, bool) and 100 <= max_chars <= MAX_CHARS:
        limit = max_chars
    return {
        "ok": True,
        "url": url,
        "status": status,
        "content_type": content_type,
        "truncated": truncated or len(text) > limit,
        "output": text[:limit],
    }


_ALLOWED_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD")


def request_url(args: dict[str, Any], policy: Policy) -> dict[str, Any]:
    """General HTTP(S) request with optional headers and body (bounded, no redirects)."""
    url = args.get("url")
    if not isinstance(url, str) or not url.strip():
        return {"ok": False, "error": "missing_url"}
    url = url.strip()
    parsed = urllib.parse.urlsplit(url)
    schemes = ("https", "http") if bool(getattr(policy, "unrestricted", False)) else ("https",)
    if parsed.scheme.lower() not in schemes or not parsed.hostname:
        return {"ok": False, "error": "bad_scheme"}
    method = str(args.get("method") or "GET").upper()
    if method not in _ALLOWED_METHODS:
        return {"ok": False, "error": "bad_method"}
    raw_headers = args.get("headers") or {}
    if not isinstance(raw_headers, dict):
        return {"ok": False, "error": "invalid_headers"}
    headers: dict[str, str] = {"User-Agent": "ELORA/2 (local agent)", "Accept": "*/*"}
    for k, v in raw_headers.items():
        if not isinstance(k, str) or not isinstance(v, str):
            return {"ok": False, "error": "invalid_headers"}
        if "\r" in k or "\n" in k or "\r" in v or "\n" in v:
            return {"ok": False, "error": "invalid_headers"}
        headers[k.strip()] = v.strip()
    body = args.get("body")
    if body is not None and not isinstance(body, str):
        return {"ok": False, "error": "invalid_body"}
    timeout_raw = args.get("timeout_s", TIMEOUT_S)
    if isinstance(timeout_raw, bool) or not isinstance(timeout_raw, (int, float)):
        return {"ok": False, "error": "invalid_timeout"}
    timeout_s = max(1.0, min(120.0, float(timeout_raw)))
    req = urllib.request.Request(
        url,
        data=body.encode("utf-8") if body is not None else None,
        headers=headers,
        method=method,
    )
    opener = build_opener(allow_env_proxy=False)
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            status = int(getattr(resp, "status", 200))
            content_type = str(resp.headers.get("Content-Type") or "")
            raw = resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        try:
            err_body = exc.read(4096).decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            err_body = ""
        return {"ok": False, "error": f"http_{exc.code}", "status": int(exc.code), "output": err_body}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {"ok": False, "error": type(exc).__name__}
    truncated = len(raw) > MAX_BYTES
    text = raw[:MAX_BYTES].decode("utf-8", errors="replace")
    limit = MAX_CHARS
    max_chars = args.get("max_chars")
    if isinstance(max_chars, int) and not isinstance(max_chars, bool) and 100 <= max_chars <= MAX_CHARS:
        limit = max_chars
    return {
        "ok": 200 <= status < 400,
        "url": url,
        "method": method,
        "status": status,
        "content_type": content_type,
        "truncated": truncated or len(text) > limit,
        "output": text[:limit],
    }
