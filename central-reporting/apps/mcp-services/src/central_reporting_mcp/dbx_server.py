"""TakGen DBX (Databricks/EDB) MCP server.

Read-only, allow-listed access to Takeda's Databricks lab-investigation and
microbiology-QC data: natural-language question -> validated query spec ->
PostgREST-style gateway fetch (or the local mock fixture when USE_DBX is
unset). No SQL text is ever generated, transmitted, or accepted by this
server or anything behind it — only a validated {table, filters, columns,
order, limit} spec checked against ``central_reporting_core.dbx_connector.catalog``'s
explicit table/column allow-list.

    Tools
      • query_dbx_data     — natural-language question -> rows
      • list_dbx_tables    — the approved table catalogue
      • describe_dbx_table — exact columns for one approved table

    Resources
      • takgen://dbx-capabilities — what the server can do, for the agent
      • takgen://dbx-schema       — table/column/join-key grounding

Run:
    uv run python -m mcp_server.dbx_server

This is one of two MCP servers in this app — the other is
``mcp_server.metric_server`` (the "MetriqHub" metric-warehouse connector).
They run as separate processes on separate ports and are both handed to the
one chat agent in ``central_reporting_agent.agent_definition.build_agent()``.
"""

from __future__ import annotations

import os
from typing import Any

from dotenv import load_dotenv
from fastmcp import FastMCP

# This runs as its own process (uv run python -m mcp_server.server), separate
# from the FastAPI backend's process — it doesn't inherit that process's
# dotenv-loaded env. query_dbx_data calls central_reporting_core.dbx_connector.nl_to_query,
# which needs OPENAI_API_KEY/OPENAI_BASE_URL/OPENAI_MODEL to be set here too.
load_dotenv()

from central_reporting_core.dbx_connector import catalog  # noqa: E402
from central_reporting_core.openai_secrets import resolve_openai_api_key  # noqa: E402

# Env first, else AWS Secrets Manager (OPEN_AI_API_KEY) — see
# central_reporting_core.openai_secrets for the resolution order.
resolve_openai_api_key()

mcp = FastMCP(
    name="takgen-dbx-mcp",
    instructions=(
        "Read-only access to Takeda's Databricks (EDB) lab-investigation and "
        "microbiology-QC data. Only SELECT-shaped, allow-listed reads are "
        "possible — there is no write access and no arbitrary SQL, by "
        "construction. Call list_dbx_tables/describe_dbx_table to ground "
        "yourself in the real schema before charting. Call query_dbx_data "
        "to discover which sites/test types/owning groups actually have "
        "data before picking one to plot — not every test type is tracked "
        "at every site."
    ),
)


# ===========================================================================
# Tool 1: query_dbx_data
# ===========================================================================


@mcp.tool(
    name="query_dbx_data",
    description=(
        "Answer a natural-language question against the approved Databricks "
        "(EDB) lab-investigation and microbiology-QC tables. Returns matching "
        "rows plus the exact table/filters that were used, for transparency. "
        "Only read-only, allow-listed requests are possible — there is no "
        "write access and no arbitrary SQL, by construction. Use this to "
        "fetch facts, discover which sites/test types/owning groups actually "
        "have data BEFORE choosing one to chart, or to answer point questions "
        "inline. Also call this with a broad question for demo/default/random "
        "requests to discover live examples without asking the user for scope."
    ),
    tags={"takgen", "dbx", "read-only"},
)
async def query_dbx_data(question: str) -> dict[str, Any]:
    """Fetch rows from the DBX connector for one natural-language question."""
    from central_reporting_core.dbx_connector import nl_to_query

    result = await nl_to_query.ask(question)
    if not result.ok or result.spec is None:
        return {"ok": False, "error": result.reason, "rows": []}
    return {
        "ok": True,
        "table": result.spec.table,
        "filters": [{"column": f.column, "operator": f.operator, "value": f.value} for f in result.spec.filters],
        "rowCount": len(result.rows),
        "rows": result.rows[:50],
    }


# ===========================================================================
# Tool 2: list_dbx_tables
# ===========================================================================


@mcp.tool(
    name="list_dbx_tables",
    description=(
        "List every approved Databricks table this app can read, with a "
        "one-line description each. Call this when the user asks what data/"
        "tables are available, or when you need to pick a table before "
        "calling describe_dbx_table."
    ),
    tags={"takgen", "dbx", "catalog"},
)
async def list_dbx_tables() -> list[dict[str, str]]:
    """List the approved DBX tables and their descriptions."""
    return [{"table": t.name, "schema": t.schema, "description": t.description} for t in catalog.all_tables()]


# ===========================================================================
# Tool 3: describe_dbx_table
# ===========================================================================


@mcp.tool(
    name="describe_dbx_table",
    description=(
        "Return the exact approved columns (name, type, description) for one "
        "Databricks table. Call this before authoring a dbxChart/dbxTable "
        "canvas section so the columns you reference actually exist."
    ),
    tags={"takgen", "dbx", "catalog"},
)
async def describe_dbx_table(table: str) -> dict[str, Any]:
    """Describe one approved DBX table's columns."""
    t = catalog.get_table(table)
    if t is None:
        return {"error": f"{table!r} is not an approved table. Call list_dbx_tables for the valid names."}
    return {
        "table": t.name,
        "schema": t.schema,
        "description": t.description,
        "columns": [{"name": c.name, "type": c.type, "description": c.description} for c in t.columns],
    }


# ===========================================================================
# Resources
# ===========================================================================


@mcp.resource(
    uri="takgen://dbx-capabilities",
    name="TakGen DBX capabilities",
    description="What the TakGen DBX MCP server can do, with concrete tool-routing hints.",
    mime_type="text/markdown",
)
def capabilities_resource() -> str:
    return """# TakGen DBX MCP — capabilities

## What lives behind these tools

Read-only, allow-listed Databricks (EDB) tables — no SQL text anywhere in the
path, only a validated `{table, filters, columns, order, limit}` spec:

- **Lab Investigation** (`trkw_glbl_lab_investigation_vw` and related): one
  row per TrackWise deviation/OOS/OOL investigation — status, dates,
  ownership, Result Classification, risk classification.
- **Microbiology QC** (`gmsgq_moda_ripa_rpt_sample_mart_t`, joined via
  `gmsgq_moda_ripa_sample_t` / `gmsgq_glims_sample` / `gmsgq_glims_lot`):
  TAMC/TYMC and related microbial-count readings vs. alert/action limits, by
  test point, site, product, and batch.

## Routing hints

| Question shape | Tool |
| --- | --- |
| "what tables/data do we have?" | `list_dbx_tables()` |
| "what columns does X have?" | `describe_dbx_table(table)` |
| "what sites/test types/owning groups do we have?" | `query_dbx_data(question)` scoped to that dimension |
| "show me open investigations / a TAMC trend" | `query_dbx_data(question)` to confirm it has rows, then build a canvas |
| Missing site/test type but the user said "any"/"default"/"random"/"demo" | `query_dbx_data` with a broad question — do not ask the user to pick |

Never assume a table/column name; always confirm via `list_dbx_tables`/
`describe_dbx_table` first. Never assume a site/test type has data — call
`query_dbx_data` scoped to that entity before charting it.
"""


@mcp.resource(
    uri="takgen://dbx-schema",
    name="TakGen DBX schema",
    description="Approved table/column/join-key registry for the Databricks (EDB) lab-investigation and microbiology-QC data.",
    mime_type="text/markdown",
)
def schema_resource() -> str:
    return catalog.prompt_context()


# ===========================================================================
# Entry point
# ===========================================================================


def main() -> None:
    host = os.getenv("MCP_DBX_HOST", "127.0.0.1")
    port = int(os.getenv("MCP_DBX_PORT", "9001"))
    path = os.getenv("MCP_DBX_PATH", "/mcp")
    mcp.run(transport="http", host=host, port=port, path=path)


if __name__ == "__main__":
    main()
