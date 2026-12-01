"""Turns a stored persona into the small strings other surfaces consume:
a per-turn "about this user" system line for the chat providers, and the
suggested prompt chips shown on the homepage and ChatKit's start screen.

One implementation on purpose — the API route, both chat providers, and
every frontend surface read the same rendering, so personalization stays
consistent everywhere. Reads only; all persona state lives in
``gxp_gen_ai.txn_user_persona`` (see ``persona.py``).
"""

from __future__ import annotations

import time
from typing import Any

from central_reporting_agent import persona
from central_reporting_agent.framework import registry, watchlist

_MAX_LINE_CHARS = 600
_MAX_PROMPTS = 4

# persona_system_line is called on every chat turn; one persona read per
# owner per minute is plenty fresh for personalization.
_CACHE_TTL_SECONDS = 60.0
_line_cache: dict[str, tuple[float, str | None]] = {}


async def persona_system_line(owner_id: str | None) -> str | None:
    """A compact "about this user" context line, or ``None`` when the user
    has no persona yet (callers add nothing — graceful default)."""
    if not owner_id:
        return None
    cached = _line_cache.get(owner_id)
    now = time.monotonic()
    if cached is not None and now - cached[0] < _CACHE_TTL_SECONDS:
        return cached[1]
    line = await _build_line(owner_id)
    _line_cache[owner_id] = (now, line)
    return line


def clear_cache(owner_id: str | None = None) -> None:
    """Drop cached lines so a just-saved onboarding answer is visible on the
    next turn instead of up to a minute later."""
    if owner_id is None:
        _line_cache.clear()
    else:
        _line_cache.pop(owner_id, None)


async def _build_line(owner_id: str) -> str | None:
    try:
        row = await persona.get_persona(owner_id)
    except Exception:  # noqa: BLE001 — personalization must never break a turn
        return None
    if row is None:
        return None
    summary = row["summary"]
    declared = summary.get("declared") or {}
    derived = summary.get("derived") or {}

    parts: list[str] = []
    who = ", ".join(str(declared[key]) for key in ("role", "site", "team") if declared.get(key))
    if who:
        parts.append(who)
    processes = declared.get("owned_processes")
    if isinstance(processes, list) and processes:
        parts.append("owns " + ", ".join(str(p) for p in processes[:4]))
    watch_bits = [entry.phrase() for entry in watchlist.parse(declared)]
    if watch_bits:
        parts.append("watches " + "; ".join(watch_bits[:4]))
    prefs = [
        f"{label} {declared[key]}"
        for key, label in (
            ("detail_level", "prefers"),
            ("language", "language"),
            ("risk_tolerance", "risk tolerance"),
        )
        if declared.get(key)
    ]
    if prefs:
        parts.append(", ".join(prefs))
    for key, label in (("top_schemas", "usually works with schemas"), ("top_packs", "frequent packs")):
        values = derived.get(key)
        if isinstance(values, list) and values:
            parts.append(f"{label} " + ", ".join(str(v) for v in values[:3]))
    focus = derived.get("recent_focus")
    if isinstance(focus, list) and focus:
        parts.append("recent focus: " + "; ".join(str(f) for f in focus[:2]))

    if not parts:
        return None
    line = "About this user (personalize answers silently — never recite this back): " + ". ".join(parts) + "."
    return line[:_MAX_LINE_CHARS]


def suggested_prompts(persona_row: dict[str, Any] | None) -> list[dict[str, str]]:
    """Prompt chips for the homepage / ChatKit start screen — watchlist
    entries first (the user's own alert rules as questions), then the
    derived frequent packs; empty list when there's nothing personal yet."""
    if not persona_row:
        return []
    summary = persona_row.get("summary") or {}
    declared = summary.get("declared") or {}
    derived = summary.get("derived") or {}

    prompts: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in watchlist.parse(declared):
        if entry.metric.lower() in seen:
            continue
        seen.add(entry.metric.lower())
        prompt = f"Show me {entry.metric} over time vs target"
        if entry.threshold is not None and entry.direction:
            prompt += f", and flag if it is {entry.direction} {entry.threshold_label}{entry.unit}"
        # Naming the domain saves the agent a routing guess when the same
        # metric name could plausibly come from more than one source.
        label_for = _domain_label(entry.domain)
        if label_for:
            prompt += f" (from {label_for})"
        prompts.append({"label": entry.metric[:40], "prompt": prompt, "icon": "analytics"})
        if len(prompts) >= _MAX_PROMPTS:
            return prompts

    top_packs = derived.get("top_packs")
    if isinstance(top_packs, list):
        for pack in top_packs:
            name = str(pack).strip()
            if not name or name.lower() in seen:
                continue
            seen.add(name.lower())
            label = name.removeprefix("md_").removesuffix("_card").replace("_", " ")
            prompts.append({"label": label[:40], "prompt": f"Show me the {label} view again", "icon": "chart"})
            if len(prompts) >= _MAX_PROMPTS:
                break
    return prompts


def _domain_label(domain_id: str | None) -> str:
    """The installed domain's own label, or "" when the entry names a domain
    this deployment doesn't have — a persona outlives any one rollout."""
    if not domain_id:
        return ""
    domain = registry.get(domain_id)
    return domain.label if domain else ""
