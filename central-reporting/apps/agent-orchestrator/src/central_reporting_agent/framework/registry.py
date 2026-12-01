"""Which data domains are installed, and what they contribute.

Discovery is by entry point (group ``central_reporting.domains``) plus
``config/domains.json`` — the framework never imports a domain by name. A
config entry with an id that a package already registered replaces it, so an
operator can retarget or disable a built-in without editing code: an entry of
just ``{"id": ..., "enabled": false}`` disables the packaged domain.

``domains()`` is memoised, and each call returns a frozen tuple, so a caller's
view can never tear. ``framework.flags`` clears that memo from the ConfigCat
polling thread when a flag changes; the next caller recomputes.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from functools import lru_cache
from importlib.metadata import entry_points
from typing import Any, Mapping

from central_reporting_agent.framework import flags
from central_reporting_agent.framework.domain import DataDomain, McpEndpoint

LOGGER = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "central_reporting.domains"


@lru_cache(maxsize=1)
def domains() -> tuple[DataDomain, ...]:
    """Every enabled domain, packages first then config overrides. Ordered
    stably so prompt assembly is reproducible."""
    found: dict[str, DataDomain] = {}
    for domain in _from_entry_points():
        if domain.id in found:
            LOGGER.warning("duplicate domain id %r; keeping the first registration", domain.id)
            continue
        found[domain.id] = domain
    from central_reporting_agent.framework import external

    for domain in external.load():
        # A config entry needs only an id to turn a packaged domain off, so
        # disabling one never means restating its whole definition. Keep the
        # packaged definition and only flip the flag, so a runtime feature flag
        # can still turn the domain back on without a redeploy.
        if not domain.enabled:
            packaged = found.get(domain.id)
            found[domain.id] = replace(packaged, enabled=False) if packaged else domain
            LOGGER.info("domain %r disabled by config", domain.id)
            continue
        if domain.id in found:
            LOGGER.info("domain %r overridden by config", domain.id)
        found[domain.id] = domain
    enabled = [domain for domain in found.values() if flags.domain_enabled(domain)]
    return tuple(sorted(enabled, key=lambda domain: (domain.order, domain.id)))


def get(domain_id: str) -> DataDomain | None:
    return next((domain for domain in domains() if domain.id == domain_id), None)


def clear_cache() -> None:
    from central_reporting_agent.framework import sections

    domains.cache_clear()
    sections.clear_cache()


def dataset_provider(domain_id: str) -> Any | None:
    domain = get(domain_id)
    return domain.datasets if domain else None


def initialize_datasets() -> None:
    """Prepare enabled providers before serving; errors prevent partial startup.

    ``initialize()`` is optional and synchronous, called off the event loop by
    the app lifespan. Providers enabled later must also initialize on first use.
    """
    for domain in domains():
        initialize = getattr(domain.datasets, "initialize", None)
        if callable(initialize):
            initialize()


def mcp_endpoints() -> list[tuple[DataDomain, McpEndpoint]]:
    """Domains that expose an MCP server, with a resolvable URL."""
    return [(domain, domain.mcp) for domain in domains() if domain.mcp is not None and domain.mcp.url()]


def steering(assistant_id: str | None) -> str:
    """Turn steering for the composer's selected assistant, or "" if it isn't
    a domain assistant (capability assistants steer from the provider)."""
    if not assistant_id:
        return ""
    for domain in domains():
        if domain.assistant_id == assistant_id and domain.steering:
            return domain.steering
    return ""


def assistant_specs() -> list[Mapping[str, Any]]:
    """Composer assistants contributed by installed domains."""
    return [domain.assistant for domain in domains() if domain.assistant]


def agent_settings(assistant_id: str | None) -> dict[str, Any]:
    """Server-owned overrides for the selected domain assistant only."""
    if not assistant_id:
        return {}
    domain = next((d for d in domains() if d.assistant_id == assistant_id), None)
    return dict(domain.agent_settings or {}) if domain else {}


def apps() -> list[dict[str, Any]]:
    """Shell apps contributed by enabled domains, for the frontend rail. The
    app id is the frontend-facing one (a domain may name its own); everything
    else falls back to the domain's own label/assistant."""
    entries: list[dict[str, Any]] = []
    for domain in domains():
        spec = domain.app
        if not spec:
            continue
        app_id = str(spec.get("id") or domain.id)
        entries.append(
            {
                "id": app_id,
                "label": str(spec.get("label") or domain.label),
                "shortLabel": str(spec.get("shortLabel") or app_id[:2].upper()),
                "home": str(spec.get("home") or "/"),
                "assistantId": str(spec.get("assistantId") or domain.assistant_id or app_id),
            }
        )
    return entries


def skills_prompt_section() -> str:
    """Every installed domain's knowledge as one system-prompt section — empty
    when nothing is installed, so callers can append unconditionally."""
    blocks = [(domain.label, domain.skill.strip()) for domain in domains() if domain.skill.strip()]
    if not blocks:
        return ""
    parts = ["# Domain skills\n"]
    for label, content in blocks:
        parts.append(f"## Skill: {label}\n\n{content}\n")
    return "\n".join(parts)


def _from_entry_points() -> list[DataDomain]:
    loaded: list[DataDomain] = []
    for entry in entry_points(group=ENTRY_POINT_GROUP):
        try:
            value = entry.load()
        except Exception:
            LOGGER.warning("could not load domain entry point %r", entry.name, exc_info=True)
            continue
        domain = value() if callable(value) and not isinstance(value, DataDomain) else value
        if not isinstance(domain, DataDomain):
            LOGGER.warning("domain entry point %r did not resolve to a DataDomain", entry.name)
            continue
        loaded.append(domain)
    return loaded
