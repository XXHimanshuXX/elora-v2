"""Trusted system-prompt builder (instruction only, not a security boundary)."""

from __future__ import annotations

from pathlib import Path

MAX_PERSONA_CHARS = 4000
MAX_PROFILE_CHARS = 3000
MAX_SKILL_CHARS = 4000


def _read_capped(path: Path, limit: int) -> str:
    if not path.is_file():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    if len(text) > limit:
        text = text[:limit].rstrip() + "\n[truncated]"
    return text


def build_system_prompt(
    persona_path: Path,
    profile_path: Path | None = None,
    skill_text: str = "",
    include_memory: bool = True,
) -> str:
    """Build ordered system prompt: persona first, optional profile, optional 1 skill."""
    parts: list[str] = []
    persona = _read_capped(Path(persona_path), MAX_PERSONA_CHARS)
    if persona:
        parts.append(persona)
    if include_memory and profile_path is not None:
        profile = _read_capped(Path(profile_path), MAX_PROFILE_CHARS)
        if profile:
            parts.append("<!-- untrusted reference profile -->\n" + profile)
    skill = (skill_text or "").strip()
    if skill:
        if len(skill) > MAX_SKILL_CHARS:
            skill = skill[:MAX_SKILL_CHARS].rstrip() + "\n[truncated]"
        parts.append(skill)
    return "\n\n".join(parts)
