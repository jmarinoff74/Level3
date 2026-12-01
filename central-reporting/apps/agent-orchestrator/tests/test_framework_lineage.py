"""BYOP's source-facing seam: which provider a trace explores through."""

from __future__ import annotations

import asyncio

import pytest

from central_reporting_agent.bridge import lineage_pg
from central_reporting_agent.framework import lineage, registry
from central_reporting_agent.framework.domain import DataDomain


class _Stub:
    async def list_schemas(self):
        return ["stub_schema"]

    async def list_tables(self, schema):
        return [lineage.TableRef(schema=schema, name="t")]

    async def search_schema(self, term, *, schema=None):
        return [lineage.SchemaHit(schema="s", table="t", matched_on="table")]

    async def describe_table(self, schema, table):
        return [lineage.ColumnRef(name="c", data_type="text")]

    async def sample_rows(self, schema, table, *, limit=20):
        return []

    async def run_readonly_sql(self, sql, *, session_id):
        return lineage.SqlResult(ok=True)

    def is_likely_backup_or_test(self, table_name):
        return False


def test_postgres_is_the_default_provider() -> None:
    assert isinstance(lineage.provider_for(), lineage_pg.PostgresLineage)


def test_the_bridge_package_registers_the_default_on_import() -> None:
    """Registration used to live in the tracing agent's tool module, which is
    only imported once a trace is already running — so a fresh process had no
    provider at all until then. It must come from the package itself."""
    import ast
    from pathlib import Path

    source = Path(lineage_pg.__file__).with_name("__init__.py").read_text(encoding="utf-8")
    imported = {
        alias.name
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ImportFrom) and node.module == "central_reporting_agent.bridge"
        for alias in node.names
    }
    assert "lineage_pg" in imported


def test_the_pg_provider_satisfies_the_protocol() -> None:
    assert isinstance(lineage_pg.PostgresLineage(), lineage.LineageProvider)


def test_a_domain_can_supply_its_own_provider(monkeypatch) -> None:
    from central_reporting_agent.framework import external

    domain = DataDomain(id="edb", label="EDB", lineage=_Stub())
    monkeypatch.setattr(registry, "_from_entry_points", lambda: [domain])
    monkeypatch.setattr(external, "load", lambda: [])
    registry.clear_cache()
    try:
        assert lineage.traceable_domains() == ["edb"]
        provider = lineage.provider_for("edb")
        assert asyncio.run(provider.list_schemas()) == ["stub_schema"]
    finally:
        registry.clear_cache()


def test_naming_a_domain_that_cannot_trace_raises_rather_than_falling_back(monkeypatch) -> None:
    from central_reporting_agent.framework import external

    monkeypatch.setattr(registry, "_from_entry_points", lambda: [DataDomain(id="x", label="X")])
    monkeypatch.setattr(external, "load", lambda: [])
    registry.clear_cache()
    try:
        # Falling back would silently trace the report against the wrong source.
        with pytest.raises(LookupError):
            lineage.provider_for("x")
        with pytest.raises(LookupError):
            lineage.provider_for("not-installed")
    finally:
        registry.clear_cache()
