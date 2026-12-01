"""Live values embedded in note prose, resolved by whichever domain owns them.

A note's ``{"template": "...", "bindings": {...}}`` shape lets prose state a
number that is recomputed on every render instead of going stale. Each binding
names a ``source`` — a domain-declared label like ``metric`` or ``dbx`` — and
the owning domain resolves it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class BindingResult:
    ok: bool
    value: Any = None
    reason: str | None = None


@runtime_checkable
class BindingResolver(Protocol):
    async def resolve(self, raw: dict[str, Any]) -> BindingResult: ...

    def cache_tables(self, raw: dict[str, Any]) -> tuple[str, ...]: ...


def resolver_for(source: str | None):
    """The domain that claims this binding source, or None."""
    from central_reporting_agent.framework import registry

    if not source:
        return None
    for domain in registry.domains():
        if source in getattr(domain, "binding_sources", ()) and domain.bindings is not None:
            return domain.bindings
    return None


async def resolve(raw: Any) -> BindingResult:
    if not isinstance(raw, dict):
        return BindingResult(ok=False, reason="binding must be an object")
    resolver = resolver_for(source_of(raw))
    if resolver is None:
        return BindingResult(ok=False, reason=f"no installed domain resolves {source_of(raw)!r} bindings")
    return await resolver.resolve(raw)


def cache_tables(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, dict):
        return ()
    resolver = resolver_for(source_of(raw))
    return tuple(resolver.cache_tables(raw)) if resolver is not None else ()


def source_of(raw: dict[str, Any]) -> str | None:
    """``source`` when present; otherwise inferred from shape, for binding
    specs written before ``source`` existed — one naming ``metricName`` (and
    no ``table``) is a metric binding, anything else is a DBX binding."""
    source = raw.get("source")
    if isinstance(source, str) and source:
        return source
    return "metric" if "metricName" in raw and "table" not in raw else "dbx"
