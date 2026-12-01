"""Schema scoping for ``pg_bridge_connector`` — the "which database, which
schemas" half of ADR-0004's guardrails (statement shape is
``query_validator``'s job; this module is what stops a syntactically-valid
SELECT from reading a schema outside what Source Bridge was configured for).

``BRIDGE_PG_ALLOWED_SCHEMAS`` (comma-separated) narrows or widens the
allow-list. Unset it falls back to ``DEFAULT_ALLOWED_SCHEMAS`` — the schemas
this platform's own domains read — never to "every schema on the instance".

Setting it to ``*`` (or ``all``) opts into wildcard mode — every schema on
the instance is allowed except the non-configurable exclusions below. This
is an explicit, deliberate escape hatch for a dev/sandbox environment where
enumerating real schemas up front isn't worth the friction; it is not the
default, and the hard exclusions below still apply even in wildcard mode, so
a dev-mode shortcut can never grant Source Bridge access to this platform's
own control-plane tables.
"""

from __future__ import annotations

import os

ALLOWED_SCHEMAS_ENV_KEY = "BRIDGE_PG_ALLOWED_SCHEMAS"
# The schemas this platform's own domains read; an operator widens or narrows
# it with the env var rather than having to set it for a stock deployment.
DEFAULT_ALLOWED_SCHEMAS = "gxp_metric,po_adh"
_WILDCARD_VALUES = frozenset({"*", "all"})

# Never queryable through this connector, regardless of BRIDGE_PG_ALLOWED_SCHEMAS
# (including wildcard mode) — these hold this platform's own application state
# (saved canvases/dashboards, dashboard-readiness runs, this feature's own
# bridge_* tables), not the external business data Source Bridge exists to
# trace lineage over.
#
# ``gxp_gen_ai`` is excluded wholesale, not just our own tables within it
# (see ADR-0008/docs/architecture/gxp-gen-ai-data-model.md — our app-state
# tables live there now, not in a schema of our own). This is coarser than
# necessary: the schema also holds an unrelated product's legitimate
# business tables (ref_agent, txn_thread, ...) that a PBIX report could in
# principle source from, and those become unreachable through Source Bridge
# too. Deliberate — this module only supports schema-level allow/deny, not
# table-level, and leaking our own audit/mapping/session rows (which include
# raw confirmed-by identities and executed SQL text) is a worse failure mode
# than a rare, currently-unobserved lineage target becoming unreachable.
NON_CONFIGURABLE_EXCLUDED_SCHEMAS: frozenset[str] = frozenset(
    {
        "takgen_app",
        "bridge_app",
        "gxp_gen_ai",
        "pg_catalog",
        "information_schema",
        "pg_toast",
    }
)


def _configured_value() -> str:
    return (os.getenv(ALLOWED_SCHEMAS_ENV_KEY) or "").strip() or DEFAULT_ALLOWED_SCHEMAS


def is_wildcard_mode() -> bool:
    return _configured_value().lower() in _WILDCARD_VALUES


def allowed_schemas() -> tuple[str, ...]:
    """The explicit configured allow-list. Raises if unset, and raises if
    wildcard mode is active — callers that need to work under either mode
    should use :func:`is_schema_allowed` (a predicate) instead of asking for
    a materialized list; see :func:`central_reporting_core.pg_bridge_connector
    .introspection.list_schemas` for the wildcard-aware discovery path.
    """
    raw = _configured_value()
    if not raw:
        raise RuntimeError(
            f"{ALLOWED_SCHEMAS_ENV_KEY} is not set. Source Bridge's read-only connector "
            "requires an explicit schema allow-list (or '*' for dev-mode wildcard access) "
            "before it can run any query — see ADR-0004."
        )
    if is_wildcard_mode():
        raise RuntimeError(
            f"{ALLOWED_SCHEMAS_ENV_KEY} is set to wildcard mode ({raw!r}); call is_schema_allowed() "
            "instead of requesting a materialized allow-list."
        )
    schemas = tuple(sorted({s.strip() for s in raw.split(",") if s.strip()}))
    denied = [s for s in schemas if s in NON_CONFIGURABLE_EXCLUDED_SCHEMAS]
    if denied:
        raise RuntimeError(
            f"{ALLOWED_SCHEMAS_ENV_KEY} includes schema(s) {denied!r} that this connector "
            "must never access (application-state schemas). Remove them from the "
            f"{ALLOWED_SCHEMAS_ENV_KEY} configuration."
        )
    return schemas


def is_schema_allowed(schema: str) -> bool:
    if schema in NON_CONFIGURABLE_EXCLUDED_SCHEMAS or schema.startswith("pg_"):
        return False
    if is_wildcard_mode():
        return True
    return schema in allowed_schemas()


def search_path_clause() -> str | None:
    """Rendered for a Postgres ``SET search_path TO ...`` statement, or
    ``None`` in wildcard mode — search_path only affects *unqualified* table
    references (a convenience, not the access-control mechanism; that's
    ``is_schema_allowed``/``list_schemas``), and there's no single sensible
    priority order across "every schema on the instance", so wildcard mode
    leaves Postgres' own default search_path in place.
    """
    if is_wildcard_mode():
        return None
    from central_reporting_core.db import quote_ident

    return ", ".join(quote_ident(schema) for schema in allowed_schemas())
