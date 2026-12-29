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
    if parsed.scheme.lower() != "https" or not parsed.hostname:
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
