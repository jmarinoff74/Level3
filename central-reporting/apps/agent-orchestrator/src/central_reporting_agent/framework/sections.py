"""Which builder renders a canvas section of a given kind.

``canvas_builder`` used to enumerate every kind in an if-chain, which is why
adding a data source meant editing the Canvas capability. Kinds now come from
here: capability-owned kinds (``note``, and the generic dataset-backed ones)
register at import, and each installed domain contributes its own through
``DataDomain.section_kinds``.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Awaitable, Callable

SectionBuilder = Callable[[dict[str, Any]], Awaitable[Any]]
CacheTables = Callable[[dict[str, Any]], tuple[str, ...]]


@dataclass(frozen=True)
class SectionKind:
    kind: str
    build: SectionBuilder
    # Tables the section's query reads, for the shared read-through cache.
    # Returning () means "TTL-only" — correct when no invalidation contract
    # covers the source.
    cache_tables: CacheTables | None = None
    # The domain that owns it; None for capability-owned kinds.
    domain_id: str | None = None


_CORE: dict[str, SectionKind] = {}
_resolved: dict[str, SectionKind] | None = None


def register_core(kind: str, build: SectionBuilder, *, cache_tables: CacheTables | None = None) -> None:
    """Register a capability-owned kind — one that belongs to Canvas itself
    rather than to any data source."""
    _CORE[kind] = SectionKind(kind=kind, build=build, cache_tables=cache_tables)
    clear_cache()


def all_kinds() -> dict[str, SectionKind]:
    """Capability kinds plus every installed domain's, resolved once."""
    global _resolved  # noqa: PLW0603
    if _resolved is None:
        from central_reporting_agent.framework import registry

        merged = dict(_CORE)
        for domain in registry.domains():
            for kind, builder in getattr(domain, "section_kinds", {}).items():
                if kind in merged and merged[kind].domain_id != domain.id:
                    # A domain may not shadow a capability kind or another
                    # domain's — the section would silently render differently.
                    continue
                merged[kind] = (
                    replace(builder, kind=kind, domain_id=domain.id)
                    if isinstance(builder, SectionKind)
                    else SectionKind(kind=kind, build=builder, domain_id=domain.id)
                )
        _resolved = merged
    return _resolved


def get(kind: Any) -> SectionKind | None:
    return all_kinds().get(kind) if isinstance(kind, str) else None


def clear_cache() -> None:
    global _resolved  # noqa: PLW0603
    _resolved = None
