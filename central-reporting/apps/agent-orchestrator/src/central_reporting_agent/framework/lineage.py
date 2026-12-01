"""How BYOP explores a source system while tracing a report's data.

The migration flow — upload, read, trace, ask, rebuild — is the same whatever
the report's data sits in. Only these six operations touch the source, so
supporting EDB, then Databricks or Dataverse, is a provider rather than a
rewrite of the tracing agent, its questions, or its session lifecycle.

Every provider is read-only, scoped to approved areas, and audited: those are
the data-layer non-negotiables, not a per-provider choice.

Scope today: exploration goes through this seam. Measure-SQL validation
(``validate_scalar_aggregate`` and the lookup-join planner in
``bridge/claude_runtime/tools.py``) is still Postgres-shaped, and is the next
thing a second provider needs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, Sequence, runtime_checkable


@dataclass(frozen=True)
class TableRef:
    schema: str
    name: str
    table_type: str = "table"


@dataclass(frozen=True)
class ColumnRef:
    name: str
    data_type: str
    is_nullable: bool = True


@dataclass(frozen=True)
class SchemaHit:
    schema: str
    table: str
    column: str | None = None
    matched_on: str = "table"


@dataclass(frozen=True)
class SqlResult:
    ok: bool
    columns: list[str] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)
    truncated: bool = False
    reason: str | None = None


@runtime_checkable
class LineageProvider(Protocol):
    """The source-facing half of tracing. Everything else the tracing agent
    does — asking the human, proposing candidates, confirming measures — is
    source-agnostic and stays in the BYOP capability."""

    async def list_schemas(self) -> Sequence[str]: ...

    async def list_tables(self, schema: str) -> Sequence[TableRef]: ...

    async def search_schema(self, term: str, *, schema: str | None = None) -> Sequence[SchemaHit]: ...

    async def describe_table(self, schema: str, table: str) -> Sequence[ColumnRef]: ...

    async def sample_rows(self, schema: str, table: str, *, limit: int = 20) -> Sequence[dict[str, Any]]: ...

    async def run_readonly_sql(self, sql: str, *, session_id: str) -> SqlResult: ...

    def is_likely_backup_or_test(self, table_name: str) -> bool: ...


_default: LineageProvider | None = None


def register_default(provider: LineageProvider | None) -> None:
    """The provider used when a session names no domain. Postgres registers
    itself — it is the source BYOP traces today."""
    global _default  # noqa: PLW0603
    _default = provider


def provider_for(domain_id: str | None = None) -> LineageProvider:
    """The named domain's provider, else the default. Raises rather than
    silently tracing against the wrong source."""
    if domain_id:
        from central_reporting_agent.framework import registry

        domain = registry.get(domain_id)
        if domain is None or domain.lineage is None:
            raise LookupError(f"domain {domain_id!r} cannot trace report lineage")
        return domain.lineage
    if _default is None:
        raise LookupError("no lineage provider is registered")
    return _default


def traceable_domains() -> list[str]:
    """Installed domains a report could be traced against."""
    from central_reporting_agent.framework import registry

    return [domain.id for domain in registry.domains() if domain.lineage is not None]
