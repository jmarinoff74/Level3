"""Source Bridge — self-service PowerBI ingestion with agent-traced Postgres
lineage, as a subpackage of ``central_reporting_agent`` (see ADR-0005).

``central_reporting_core.pg_bridge_connector`` may only be imported from
inside this subpackage — enforced by
``tools/python/check_pg_bridge_isolation.py``. ``close_pool`` is the one
sanctioned exception: ``main.py``'s app-level lifespan needs to release the
connector's pool on shutdown, so it calls this wrapper instead of importing
the connector module directly.

Importing this package registers Postgres as the default ``LineageProvider``.
It has to happen here rather than in the tracing agent's tool module, which is
only imported once a trace is already running — anything asking which source
BYOP traces against before then would otherwise find none registered.
"""

from __future__ import annotations

from central_reporting_core.pg_bridge_connector.connection import close_pool as _close_pool

from central_reporting_agent.bridge import lineage_pg as _lineage_pg  # noqa: F401 — registers the default provider


async def close_pool() -> None:
    await _close_pool()
