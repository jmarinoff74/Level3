"""In-process Claude Agent SDK tools for one Source Bridge session.

Each tool closes over the ``session_id`` it belongs to (needed for audit
logging and for persisting lineage candidates against the right session), so
tools are built fresh per session via :func:`build_tools` rather than defined
as static module-level singletons.

These run as an SDK MCP server (``create_sdk_mcp_server``, in-process, no
subprocess/IPC) — never the FastMCP-based servers in ``apps/mcp-services``,
and never registered with the main chat agent in
``apps/agent-orchestrator``. That isolation is what ADR-0004 relies on for
``run_readonly_sql``.
"""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import SdkMcpTool, tool

from central_reporting_core.db import quote_ident
from central_reporting_core.pg_bridge_connector import (
    extract_lookup_value_targets,
    validate_scalar_aggregate,
)
from central_reporting_core.pg_bridge_connector import introspection

from central_reporting_agent.bridge import column_confirmation, mappings, questions, sessions
from central_reporting_agent.bridge.activity import registry as activity_registry
from central_reporting_agent.framework import lineage

_CANDIDATE_SCHEMA = {
    "type": "object",
    "properties": {
        "source_kind": {
            "type": "string",
            "enum": ["postgres_table", "ambiguous", "unsupported_source"],
            "description": "'postgres_table' if this candidate names a real reachable table/column, "
            "'ambiguous' if multiple tables could plausibly be right, 'unsupported_source' if the "
            "field's Power Query M source isn't a Postgres connector at all (e.g. Excel, Dataverse).",
        },
        "schema_name": {"type": "string"},
        "table_name": {"type": "string"},
        "column_name": {"type": "string"},
        "confidence": {"type": "number", "description": "0.0-1.0, your confidence this candidate is correct."},
        "evidence": {
            "type": "object",
            "description": "Why you believe this: matching column names/types, sample-row overlap, join-key hints, etc.",
        },
    },
    "required": ["source_kind"],
}

RECORD_CONFIDENT_MAPPING_SCHEMA = {
    "type": "object",
    "properties": {
        "field_id": {
            "type": "string",
            "description": "The same stable identifier you'd use with propose_mapping_candidates.",
        },
        "resolved_schema": {"type": "string"},
        "resolved_table": {"type": "string"},
        "resolved_column": {
            "type": "string",
            "description": "Only set this if the ENTIRE field resolves to one single specific column (rare "
            "— e.g. a lookup value, not a multi-column fact/dimension table). Never list multiple column "
            "names here (not even comma-separated) — leave it unset for a normal table with several columns; "
            "each of the report's individual columns/measures on this table gets confirmed separately "
            "afterward via confirm_column_binding/propose_measure_sql, which you'll be prompted for "
            "automatically right after this call returns.",
        },
        "notes": {"type": "string", "description": "Brief justification — what evidence made you confident."},
    },
    "required": ["field_id", "resolved_schema", "resolved_table"],
}

PROPOSE_MEASURE_SQL_SCHEMA = {
    "type": "object",
    "properties": {
        "field_id": {"type": "string", "description": "The already-confirmed table this value is defined on."},
        "measure_name": {
            "type": "string",
            "description": "The DAX measure's name, exactly as given in the prompt — or, for a plain report "
            "column that turns out to need a derived value (not a DAX measure at all), the column's display "
            "name exactly as given in the column-bindings section of the prompt.",
        },
        "dax_expression": {
            "type": "string",
            "description": "The measure's DAX formula, exactly as given in the prompt — shown to the human "
            "next to your proposed SQL so they can judge the translation themselves. Omit this for a plain "
            "report column with no DAX measure behind it — describe the needed transformation in 'notes' "
            "instead.",
        },
        "resolved_column": {
            "type": "string",
            "description": "The single real column (in this field's already-confirmed table) the value "
            "reads from — verify it exists via describe_table first. For a workdays_between(...)-based "
            "expression (see sql_expression), either of its two date columns is fine here — this field is "
            "just the primary column for display, it doesn't have to be the only column your expression uses.",
        },
        "sql_expression": {
            "type": "string",
            "description": "A single bare Postgres aggregate expression equivalent to the DAX formula (or to "
            "the report column's real computed value) — e.g. 'MAX(days_late_power_bi::numeric)'. No FROM "
            "clause (the table is already fixed), no other tables. Only SUM/AVG/MAX/MIN/COUNT (COUNT DISTINCT "
            "allowed), optionally with one FILTER (WHERE ...) using simple equality/IN conditions, optionally "
            "ANDed together. A business-day count between two date columns (e.g. a 'Days Late (Workdays)' "
            "measure that turns out to be the weekday span from an expected/theoretical date to an actual "
            "date, not calendar days) is NOT arithmetic you should write by hand — use the built-in "
            "workdays_between(start_col, end_col) inside your aggregate instead, e.g. "
            "'AVG(workdays_between(expected_date_col, actual_date_col))'. It counts weekdays strictly after "
            "start_col through and including end_col (negative if end_col is before start_col) — this exact "
            "expression is expanded by the validator into a verified formula; workdays_between itself only "
            "ever takes two bare column names, nothing else. If the real value lives on a genuinely "
            "DIFFERENT table from this field's confirmed one (e.g. Brand/Material Description live on a "
            "batch dimension table, reachable only by joining on batch_num) — don't give up and propose the "
            "table unmapped. Use lookup_value(local_key_column, 'join_schema', 'join_table', "
            "'join_key_column', 'target_column') inside your aggregate instead, e.g. "
            "\"MAX(lookup_value(batch_num, 'po_adh', 'ref_batch_dtl_glbl', 'batch_num', 'glbl_brand_nm'))\" — "
            "verify with describe_table/sample_rows first that the join table, join key, and target column "
            "are all real and that a row with a matching key actually exists with the value you expect. "
            "local_key_column must be a real column of THIS field's already-confirmed table (the join key "
            "on this side); the other four arguments must be plain string literals, not columns. If you've "
            "ALREADY verified the join this way and are confident it's right, prefer confirm_lookup_binding "
            "instead of this tool — it auto-confirms immediately (same trust level as confirm_column_binding), "
            "sparing a human a review they don't need for something you've already checked against real data. "
            "Only bring a lookup_value-based value here (for human review) when you're genuinely unsure. "
            "CRITICAL — verifying against one real row is NOT the same as writing a formula for every row: "
            "you MUST check the value on at least TWO different real batches/entities before proposing this, "
            "and the FILTER you submit must describe a general CATEGORY that holds for every row (an event "
            "type, a status value), NEVER the specific batch/PO/entity identifier you happened to check "
            "against. A real mistake looked like this: verifying batch_num='12899249' gives the right "
            "'Actual Del Date', then submitting "
            "\"MAX(event_actual_dt) FILTER (WHERE batch_num = '12899249' AND event_nm = 'material_delivered')\" "
            "— the batch_num='12899249' clause is WRONG: it pins the whole dashboard to that ONE batch's date "
            "forever, instead of computing it live per row. The correct version drops the batch_num clause "
            "entirely: \"MAX(event_actual_dt) FILTER (WHERE event_nm = 'material_delivered')\". If your FILTER "
            "contains an equality on the same kind of column you'd use to identify ONE row (batch number, PO "
            "number, a unique key) rather than a shared category, you have made this exact mistake — remove it.",
        },
        "notes": {
            "type": "string",
            "description": "Brief justification: why this SQL is equivalent to the DAX formula or to the "
            "report column's real value.",
        },
    },
    "required": ["field_id", "measure_name", "resolved_column", "sql_expression"],
}

CONFIRM_MEASURE_SQL_SCHEMA = {
    "type": "object",
    "properties": {
        "field_id": {"type": "string", "description": "The already-confirmed table this value is defined on."},
        "measure_name": {
            "type": "string",
            "description": "The DAX measure's name, exactly as given in the prompt — or, for a plain report "
            "column, its display name exactly as given in the column-bindings section of the prompt.",
        },
        "dax_expression": {
            "type": "string",
            "description": "The measure's DAX formula, if any — kept for the audit trail. Omit for a plain "
            "report column with no DAX measure behind it.",
        },
        "resolved_column": {
            "type": "string",
            "description": "Same meaning as in propose_measure_sql — the primary real column this reads "
            "from, verified via describe_table.",
        },
        "sql_expression": {
            "type": "string",
            "description": "Identical grammar to propose_measure_sql's sql_expression — a bare "
            "SUM/AVG/MAX/MIN/COUNT aggregate, optionally with one FILTER (WHERE ...), optionally using "
            "workdays_between(...)/lookup_value(...). The only difference from propose_measure_sql is that "
            "calling THIS tool means you've already verified the value, so it never goes to a human — which "
            "makes it MORE important, not less, that the FILTER is a real category condition (an event type, "
            "a status), never the specific batch/PO/entity identifier you happened to verify against. Checking "
            "one real row confirms the FORMULA is right; it never justifies hardcoding that row's own value "
            "into the FILTER — that would freeze every widget using this to one instance's value forever. If "
            "you verified using batch_num='X', that clause must NOT appear in sql_expression at all.",
        },
        "notes": {
            "type": "string",
            "description": "REQUIRED, not optional like propose_measure_sql's: exactly which real report "
            "value(s) you compared this SQL's result against and confirmed matched — this replaces the "
            "human review a person would otherwise do, so it needs to be a genuine, specific evidence trail, "
            "not a restatement of the formula. Name at least TWO different real batches/entities you checked, "
            "not just one — a single match can be a coincidence; two independent matches is real evidence "
            "the FORMULA generalizes. Never restate a checked batch/entity's own identifier here as though it "
            "belongs in sql_expression's FILTER — it doesn't.",
        },
    },
    "required": ["field_id", "measure_name", "resolved_column", "sql_expression", "notes"],
}

CONFIRM_COLUMN_BINDING_SCHEMA = {
    "type": "object",
    "properties": {
        "field_id": {"type": "string", "description": "The already-confirmed table this column belongs to."},
        "binding_key": {
            "type": "string",
            "description": "The exact source column name given in the column-bindings section of the "
            "prompt for this table.",
        },
        "resolved_column": {
            "type": "string",
            "description": "The real column (verified via describe_table) whose values you confirmed "
            "genuinely match the report's real sample values with no transformation needed.",
        },
        "notes": {
            "type": "string",
            "description": "Brief justification — which real sample values you compared and how they matched.",
        },
    },
    "required": ["field_id", "binding_key", "resolved_column"],
}

CONFIRM_LOOKUP_BINDING_SCHEMA = {
    "type": "object",
    "properties": {
        "field_id": {"type": "string", "description": "The already-confirmed table this column belongs to."},
        "binding_key": {
            "type": "string",
            "description": "The exact source column name given in the column-bindings section of the "
            "prompt for this table.",
        },
        "local_key_column": {
            "type": "string",
            "description": "The real column on THIS field's already-confirmed table that identifies which "
            "row to look up in the joined table (e.g. a batch/order/material number) — verify it exists via "
            "describe_table first.",
        },
        "join_schema": {"type": "string", "description": "Schema of the table the real value actually lives on."},
        "join_table": {"type": "string", "description": "Table the real value actually lives on."},
        "join_key_column": {
            "type": "string",
            "description": "Column on join_table that matches local_key_column — verify via describe_table.",
        },
        "target_column": {
            "type": "string",
            "description": "Column on join_table holding the real value — verify via describe_table.",
        },
        "notes": {
            "type": "string",
            "description": "Brief justification — which real sample values you compared (on both sides of "
            "the join) and how they matched.",
        },
    },
    "required": [
        "field_id",
        "binding_key",
        "local_key_column",
        "join_schema",
        "join_table",
        "join_key_column",
        "target_column",
    ],
}

DECLINE_MEASURE_SCHEMA = {
    "type": "object",
    "properties": {
        "field_id": {"type": "string", "description": "The already-confirmed table this measure/column belongs to."},
        "measure_name": {
            "type": "string",
            "description": "The DAX measure's name, or the plain report column's display name, exactly as "
            "given in the prompt.",
        },
        "reason": {
            "type": "string",
            "description": "Brief note on why this can't be reduced to a safe SQL aggregate (e.g. 'uses "
            "ISFILTERED/SELECTEDVALUE dynamic branching over a derived Status field', or 'a ratio of two "
            "other unresolved measures') — kept for the audit trail, not shown as a question to answer.",
        },
    },
    "required": ["field_id", "measure_name", "reason"],
}

PROPOSE_MAPPING_CANDIDATES_SCHEMA = {
    "type": "object",
    "properties": {
        "field_id": {
            "type": "string",
            "description": "A stable identifier for the PowerBI visual/measure/column being mapped "
            "(e.g. the table.column name from the PBIX model).",
        },
        "dax_expression": {"type": "string", "description": "The field's DAX expression, if any."},
        "candidates": {
            "type": "array",
            "items": _CANDIDATE_SCHEMA,
            "minItems": 1,
            "description": "Ranked candidates, best first. Include more than one only when genuinely "
            "ambiguous — the human will be shown these as selectable options.",
        },
    },
    "required": ["field_id", "candidates"],
}


def _text_result(text: str, *, is_error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "is_error": is_error}


async def _validate_measure_expression(
    *, resolved_schema: str, resolved_table: str, resolved_column: str, sql_expression: str
) -> tuple[str | None, str | None]:
    """Shared by propose_measure_sql/confirm_measure_sql: validates
    ``resolved_column`` is real, the SQL shape is safe
    (``validate_scalar_aggregate``), and any ``lookup_value(...)`` join
    target inside it is real too. Returns ``(validated_sql, None)`` on
    success or ``(None, error_message)`` on failure — the caller decides
    whether that failure becomes an error result or something else."""
    try:
        columns = await introspection.describe_table(resolved_schema, resolved_table)
    except ValueError as error:
        return None, str(error)
    allowed_columns = [c.name for c in columns]

    if resolved_column not in allowed_columns:
        return None, (
            f"{resolved_column!r} is not a real column of {resolved_schema}.{resolved_table} — call "
            "describe_table to see the real columns."
        )

    validation = validate_scalar_aggregate(sql_expression, allowed_columns=allowed_columns)
    if not validation.ok or validation.sql is None:
        return None, f"Rejected: {validation.reason}"

    # validate_scalar_aggregate only checked lookup_value(...)'s SHAPE (no DB
    # access there) — a join target's schema/table/columns must still be
    # checked against the real schema before this is ever trusted, same as
    # resolved_column just above.
    for join_schema, join_table, join_key_col, target_col in extract_lookup_value_targets(validation.sql):
        try:
            join_columns = [c.name for c in await introspection.describe_table(join_schema, join_table)]
        except ValueError as error:
            return None, f"lookup_value(...) rejected: {error}"
        for col in (join_key_col, target_col):
            if col not in join_columns:
                return None, (
                    f"lookup_value(...) rejected: {col!r} is not a real column of {join_schema}.{join_table} "
                    "— call describe_table to see the real columns."
                )

    return validation.sql, None


def _sql_string_literal(value: str) -> str:
    """A safely-quoted SQL string literal for a value this module itself is
    embedding into hand-built SQL text (unlike ``quote_ident``, which quotes
    an *identifier* — schema/table/column name — this quotes a *value*, e.g.
    ``lookup_value``'s join_schema/join_table/join_key_column/target_column
    arguments). Embedded single quotes are doubled per standard SQL string
    escaping, so a stray quote in an agent-supplied argument can't break out
    of the literal — the constructed text is re-parsed and shape-validated
    by ``validate_scalar_aggregate`` immediately after anyway, but this is
    what keeps that re-parse trustworthy in the first place."""
    return "'" + value.replace("'", "''") + "'"


def build_tools(session_id: str, *, lineage_domain: str | None = None) -> list[SdkMcpTool[Any]]:
    """Construct this session's tool set. Call once per Claude turn/session —
    the returned tools are cheap closures, not connections. The six
    source-facing tools go through the session's LineageProvider, so tracing
    a report backed by another system is a provider, not a new tool set."""
    source = lineage.provider_for(lineage_domain)

    @tool(
        "list_schemas",
        "List the Postgres schemas Source Bridge is allowed to explore for this session.",
        {},
    )
    async def list_schemas(_args: dict[str, Any]) -> dict[str, Any]:
        schemas = await source.list_schemas()
        return _text_result("\n".join(schemas) if schemas else "(no allow-listed schemas exist yet)")

    @tool(
        "list_tables",
        "List tables and views in one allow-listed schema. Backup/test-looking tables (names containing "
        "bkp/bak/backup/tst/test/old/temp/tmp/copy as a whole word) are hidden by default — pass "
        "include_backup_or_test=true only if you've searched and genuinely need to see them.",
        {"schema": str, "include_backup_or_test": bool},
    )
    async def list_tables(args: dict[str, Any]) -> dict[str, Any]:
        try:
            tables = await source.list_tables(args["schema"])
        except ValueError as error:
            return _text_result(str(error), is_error=True)
        if not args.get("include_backup_or_test"):
            hidden = sum(1 for t in tables if source.is_likely_backup_or_test(t.name))
            tables = [t for t in tables if not source.is_likely_backup_or_test(t.name)]
        else:
            hidden = 0
        lines = [f"{t.schema}.{t.name} ({t.table_type})" for t in tables]
        text = "\n".join(lines) if lines else "(no tables found in this schema)"
        if hidden:
            text += f"\n({hidden} backup/test-looking table(s) hidden — pass include_backup_or_test=true to see them)"
        return _text_result(text)

    @tool(
        "search_schema",
        "Search table AND column names for a term across one schema (or every allow-listed schema if you "
        "omit 'schema') — use this whenever a table's own name doesn't tell you enough. Prefer this over "
        "guessing 'no mapping found'; search first, with a few different terms if the first doesn't hit.",
        {"term": str, "schema": str},
    )
    async def search_schema(args: dict[str, Any]) -> dict[str, Any]:
        try:
            hits = await source.search_schema(args["term"], schema=args.get("schema") or None)
        except ValueError as error:
            return _text_result(str(error), is_error=True)
        if not hits:
            return _text_result(f"No table or column matched {args['term']!r}. Try a different/shorter term.")
        lines = [
            f"{h.schema}.{h.table}"
            + (f" (column {h.column} matched)" if h.matched_on == "column" else " (table name matched)")
            for h in hits
        ]
        return _text_result("\n".join(lines))

    @tool(
        "describe_table",
        "List a table's columns, types, and nullability.",
        {"schema": str, "table": str},
    )
    async def describe_table(args: dict[str, Any]) -> dict[str, Any]:
        try:
            columns = await source.describe_table(args["schema"], args["table"])
        except ValueError as error:
            return _text_result(str(error), is_error=True)
        lines = [f"{c.name}: {c.data_type}{' NULL' if c.is_nullable else ' NOT NULL'}" for c in columns]
        return _text_result("\n".join(lines))

    @tool(
        "sample_rows",
        "Preview a few rows of a table you've already confirmed exists via list_tables/describe_table — "
        "use this to sanity-check a candidate mapping before proposing it.",
        {"schema": str, "table": str, "limit": int},
    )
    async def sample_rows(args: dict[str, Any]) -> dict[str, Any]:
        try:
            rows = await source.sample_rows(args["schema"], args["table"], limit=int(args.get("limit") or 20))
        except ValueError as error:
            return _text_result(str(error), is_error=True)
        return _text_result(str(rows) if rows else "(table has no rows)")

    @tool(
        "run_readonly_sql",
        "Run a single read-only SELECT or WITH...SELECT statement against the allow-listed schemas — "
        "use this only for things list_tables/describe_table/sample_rows can't answer, such as testing "
        "a candidate join between two tables. Never write/DDL statements; those are rejected.",
        {"sql": str},
    )
    async def run_readonly_sql(args: dict[str, Any]) -> dict[str, Any]:
        result = await source.run_readonly_sql(args["sql"], session_id=session_id)
        if not result.ok:
            return _text_result(f"Query rejected: {result.reason}", is_error=True)
        preview = {"columns": result.columns, "rows": result.rows, "truncated": result.truncated}
        return _text_result(str(preview))

    @tool(
        "ask_user_question",
        "Ask the human a free-text question when you have no candidate tables to propose yet — most "
        "commonly 'which schema should I look in?' when list_schemas() returns more than one and the "
        "field's name gives no clue. Use this BEFORE giving up, not instead of searching — if there's "
        "only one allow-listed schema, or search_schema already points somewhere plausible, don't ask, "
        "just proceed. This pauses tracing for this field until the human replies in free text. If several "
        "pending measures/columns are all blocked by the exact same root cause (e.g. they all depend on one "
        "unresolved derived field), name every one of them in a SINGLE question rather than calling this "
        "once per item — a human seeing 4 near-identical questions back to back is a much worse experience "
        "than one question that lists all 4. When no human answer would actually help (the logic is just "
        "too complex, not merely ambiguous), use decline_measure instead of asking at all.",
        {"field_id": str, "question": str},
    )
    async def ask_user_question(args: dict[str, Any]) -> dict[str, Any]:
        created = await questions.ask(session_id, args["field_id"], args["question"])
        await activity_registry.publish(
            session_id, "question_asked", field_id=args["field_id"], question=args["question"]
        )
        return _text_result(
            f"Asked the human: {created['question']!r}. Waiting on their answer for {args['field_id']!r} — "
            "move on to another field if one is available."
        )

    @tool(
        "record_confident_mapping",
        "Record a source-table mapping you are highly confident is correct, without asking a human. "
        "Table/column NAME similarity alone (even a strong-looking one) is never enough by itself to call "
        "this — the decisive test is REAL VALUES: run sample_rows or run_readonly_sql against your "
        "candidate and check whether it actually contains a row matching one of this field's real cached "
        "sample values (a real brand string, plant name, PO number, etc. — shown in the tracing prompt). If "
        "it does, call this tool even if the table/column names themselves looked like only a modest or "
        "partial match — real matching data is stronger evidence than any name similarity. Conversely, "
        "don't call this on name similarity alone without having actually queried for a matching value.",
        RECORD_CONFIDENT_MAPPING_SCHEMA,
    )
    async def record_confident_mapping(args: dict[str, Any]) -> dict[str, Any]:
        mapping = await mappings.resolve_field(
            session_id=session_id,
            field_id=args["field_id"],
            resolved_schema=args["resolved_schema"],
            resolved_table=args["resolved_table"],
            resolved_column=args.get("resolved_column"),
            confirmed_by="agent",
            candidate_id=None,
            notes=args.get("notes"),
        )
        # A table resolved this way (no human involved) must still trigger the
        # same "now confirm each individual column/measure" follow-up the
        # human-resolve route triggers via resume_after_resolution — otherwise
        # a table resolved entirely through this tool ends with a confirmed
        # table and ZERO confirmed columns, and every widget for it falls
        # back to a placeholder at ingest (confirmed against a real session).
        follow_up = ""
        session = await sessions.get_session_by_id(session_id)
        if session is not None:
            has_context_docs = bool(await sessions.list_context_docs(session_id))
            follow_up = await column_confirmation.pending_confirmation_prompt(
                session=session, field_id=args["field_id"], mapping=mapping, has_context_docs=has_context_docs
            )
        return _text_result(
            f"Recorded: {mapping['field_id']} -> {mapping['resolved_schema']}.{mapping['resolved_table']}." + follow_up
        )

    @tool(
        "propose_mapping_candidates",
        "Record one or more ranked candidate source-table mappings for a PowerBI field you genuinely "
        "could not resolve — this pauses tracing for this field until a human confirms or overrides, so "
        "only call it after you've actually tried to verify with real data first. Before calling this for "
        "a field that has real cached sample values available: run sample_rows/run_readonly_sql against "
        "your top 1-2 name-based hypotheses and check whether any of them actually contains a row matching "
        "a real value (not just a similar-looking table/column name). If one does, call "
        "record_confident_mapping instead — don't fall back to this tool just because the initial name "
        "match felt uncertain. Only reach for this when real-value verification against your best "
        "candidate(s) genuinely failed (or came back ambiguous between two equally-plausible tables), or "
        "when no sample values exist to test against at all.",
        PROPOSE_MAPPING_CANDIDATES_SCHEMA,
    )
    async def propose_mapping_candidates(args: dict[str, Any]) -> dict[str, Any]:
        try:
            created = await mappings.create_candidates(
                session_id,
                args["field_id"],
                dax_expression=args.get("dax_expression"),
                candidates=args["candidates"],
            )
        except ValueError as error:
            return _text_result(str(error), is_error=True)
        await activity_registry.publish(
            session_id, "mapping_proposed", field_id=args["field_id"], candidate_count=len(created)
        )
        return _text_result(
            f"Recorded {len(created)} candidate(s) for {args['field_id']!r}. "
            "Waiting on human confirmation for this field."
        )

    @tool(
        "propose_measure_sql",
        "For a DAX measure used as a chart or KPI card's plotted value, OR a plain report column whose real "
        "values turned out NOT to be a simple 1:1 passthrough (something was computed/derived upstream) — "
        "propose the real column it needs plus an equivalent bare SQL aggregate/expression — e.g. "
        "'MAX(days_late_power_bi::numeric)' — over the field's already-confirmed table. Only call this when "
        "it reduces to a SIMPLE aggregate you are confident about: bare SUM/AVG/MAX/MIN/COUNT (COUNT DISTINCT "
        "allowed), optionally with ONE FILTER (WHERE ...) using simple equality/IN conditions (optionally "
        "ANDed). Verify the column really exists via describe_table first — do not guess a column name. If "
        "the required logic involves VAR chains beyond simple aliasing, SWITCH, nested CALCULATE, cross-table "
        "filters, or time intelligence, do NOT call this for it — leave it unconfirmed; the report will show "
        "a table for that value instead of a fabricated chart. A value that lives on a DIFFERENT table "
        "reachable by a single equality join (see sql_expression's lookup_value(...)) is fine to propose — "
        "that's a supported shape, not a reason to give up. For a plain report column with a genuine 1:1 "
        "match and no transformation needed at all, call confirm_column_binding instead. If you've ALREADY "
        "compared this exact SQL's result against real report values and confirmed they match — not just "
        "that the logic looks right, an actual value check — call confirm_measure_sql instead of this tool; "
        "it auto-confirms immediately with the identical SQL grammar, sparing a human a review of something "
        "you've already verified. Reserve this tool (human review, never auto-confirms) for when the "
        "TRANSLATION itself, not just a sampled value, is where your uncertainty actually is.",
        PROPOSE_MEASURE_SQL_SCHEMA,
    )
    async def propose_measure_sql(args: dict[str, Any]) -> dict[str, Any]:
        field_id = args["field_id"]
        measure_name = args["measure_name"]
        resolved_column = args["resolved_column"]

        field_mapping = await mappings.get_field_mapping(session_id, field_id)
        if field_mapping is None:
            return _text_result(
                f"{field_id!r} has no confirmed table mapping yet — resolve the table first.", is_error=True
            )

        validated_sql, error = await _validate_measure_expression(
            resolved_schema=field_mapping["resolved_schema"],
            resolved_table=field_mapping["resolved_table"],
            resolved_column=resolved_column,
            sql_expression=args["sql_expression"],
        )
        if error:
            return _text_result(error, is_error=True)

        await mappings.create_candidates(
            session_id,
            field_id,
            dax_expression=args.get("dax_expression"),
            candidates=[
                {
                    "source_kind": "postgres_table",
                    "schema_name": field_mapping["resolved_schema"],
                    "table_name": field_mapping["resolved_table"],
                    "column_name": resolved_column,
                    "evidence": {"sql_expression": validated_sql, "notes": args.get("notes")},
                }
            ],
            measure_name=measure_name,
        )
        await activity_registry.publish(
            session_id,
            "measure_sql_proposed",
            field_id=field_id,
            measure_name=measure_name,
        )
        return _text_result(
            f"Proposed a SQL expression for {measure_name!r} on {field_id!r}. "
            "Waiting on human approval before it's used."
        )

    @tool(
        "confirm_measure_sql",
        "Auto-confirm counterpart to propose_measure_sql — same SQL grammar (bare SUM/AVG/MAX/MIN/COUNT, "
        "optionally one FILTER, optionally workdays_between(...)/lookup_value(...)), but no human review: "
        "use this INSTEAD of propose_measure_sql when you've already compared the exact real value this SQL "
        "produces against the report's real cached sample data (an actual value check on at least one real "
        "row — e.g. confirming a specific batch's real delivery date matches what "
        "MAX(event_actual_dt) FILTER (WHERE event_nm = 'material_delivered') returns for that batch), not "
        "merely that the DAX/report logic looks equivalent. Same evidence bar as confirm_column_binding — "
        "just for a filtered/aggregated/joined expression instead of a bare column. If the underlying LOGIC "
        "itself is what you're unsure about (genuinely complex DAX: SWITCH, nested CALCULATE, VAR chains) — "
        "not just whether a sampled value happens to match — use propose_measure_sql for human review "
        "instead; don't use this tool to shortcut a translation you aren't fully confident in.",
        CONFIRM_MEASURE_SQL_SCHEMA,
    )
    async def confirm_measure_sql(args: dict[str, Any]) -> dict[str, Any]:
        field_id = args["field_id"]
        measure_name = args["measure_name"]
        resolved_column = args["resolved_column"]

        field_mapping = await mappings.get_field_mapping(session_id, field_id)
        if field_mapping is None:
            return _text_result(
                f"{field_id!r} has no confirmed table mapping yet — resolve the table first.", is_error=True
            )

        validated_sql, error = await _validate_measure_expression(
            resolved_schema=field_mapping["resolved_schema"],
            resolved_table=field_mapping["resolved_table"],
            resolved_column=resolved_column,
            sql_expression=args["sql_expression"],
        )
        if error:
            return _text_result(error, is_error=True)

        created = await mappings.create_candidates(
            session_id,
            field_id,
            dax_expression=args.get("dax_expression"),
            candidates=[
                {
                    "source_kind": "postgres_table",
                    "schema_name": field_mapping["resolved_schema"],
                    "table_name": field_mapping["resolved_table"],
                    "column_name": resolved_column,
                    "confidence": 1.0,
                    "evidence": {"sql_expression": validated_sql, "notes": args["notes"], "auto_confirmed": True},
                }
            ],
            measure_name=measure_name,
        )
        await mappings.resolve_measure(
            session_id=session_id,
            field_id=field_id,
            measure_name=measure_name,
            resolved_column=resolved_column,
            sql_expression=validated_sql,
            confirmed_by="agent",
            candidate_id=created[0]["id"] if created else None,
            notes=args["notes"],
        )
        await activity_registry.publish(
            session_id,
            "measure_sql_resolved",
            field_id=field_id,
            measure_name=measure_name,
        )
        return _text_result(f"Confirmed {measure_name!r} on {field_id!r}: {validated_sql}")

    @tool(
        "confirm_column_binding",
        "For a plain report column (NOT a DAX measure) that the report displays as-is with no calculation — "
        "after comparing its real sample values (from the report's cached sample data given in the prompt) "
        "against the resolved table's real data via describe_table/sample_rows/run_readonly_sql — record "
        "that it maps 1:1 to a real column. This auto-confirms immediately, no human review, since no "
        "derived logic is involved — only call this when you've actually verified the values genuinely "
        "match. If the real value lives on a DIFFERENT table entirely (reachable via a join), use "
        "confirm_lookup_binding instead — same auto-confirm bar, just across a join. If it needs a filtered "
        "aggregate instead (e.g. this event-level table has one row per event type, so getting 'the delivery "
        "date' needs MAX(...) FILTER (WHERE event_nm = '...')) but you've verified the resulting value "
        "against real report data, use confirm_measure_sql — still auto-confirms, no human needed. Only use "
        "propose_measure_sql (human review) when you're genuinely unsure the SQL is right, not merely because "
        "it isn't a bare column.",
        CONFIRM_COLUMN_BINDING_SCHEMA,
    )
    async def confirm_column_binding(args: dict[str, Any]) -> dict[str, Any]:
        field_id = args["field_id"]
        binding_key = args["binding_key"]
        resolved_column = args["resolved_column"]

        field_mapping = await mappings.get_field_mapping(session_id, field_id)
        if field_mapping is None:
            return _text_result(
                f"{field_id!r} has no confirmed table mapping yet — resolve the table first.", is_error=True
            )

        try:
            columns = await introspection.describe_table(
                field_mapping["resolved_schema"], field_mapping["resolved_table"]
            )
        except ValueError as error:
            return _text_result(str(error), is_error=True)
        allowed_columns = [c.name for c in columns]

        if resolved_column not in allowed_columns:
            return _text_result(
                f"{resolved_column!r} is not a real column of "
                f"{field_mapping['resolved_schema']}.{field_mapping['resolved_table']} — call describe_table "
                "to see the real columns.",
                is_error=True,
            )

        created = await mappings.create_candidates(
            session_id,
            field_id,
            dax_expression=None,
            candidates=[
                {
                    "source_kind": "postgres_table",
                    "schema_name": field_mapping["resolved_schema"],
                    "table_name": field_mapping["resolved_table"],
                    "column_name": resolved_column,
                    "confidence": 1.0,
                    "evidence": {"notes": args.get("notes"), "auto_confirmed": True},
                }
            ],
            measure_name=binding_key,
        )
        await mappings.resolve_measure(
            session_id=session_id,
            field_id=field_id,
            measure_name=binding_key,
            resolved_column=resolved_column,
            sql_expression=quote_ident(resolved_column),
            confirmed_by="agent",
            candidate_id=created[0]["id"] if created else None,
            notes=args.get("notes"),
        )
        await activity_registry.publish(
            session_id,
            "measure_sql_resolved",
            field_id=field_id,
            measure_name=binding_key,
        )
        return _text_result(f"Confirmed {binding_key!r} on {field_id!r} maps to real column {resolved_column!r}.")

    @tool(
        "confirm_lookup_binding",
        "Like confirm_column_binding, but for a value that lives on a DIFFERENT table from this field's "
        "confirmed one, reachable by a single equality join (e.g. Brand/Material Description living on a "
        "batch dimension table, joined on batch_num) — auto-confirms immediately, no human review. Only call "
        "this when you've ALREADY verified via sample_rows/run_readonly_sql that a row in join_table with a "
        "matching join_key_column value genuinely holds the real value the report shows — the same evidence "
        "bar as confirm_column_binding, just across a join instead of within one table. If you're not "
        "confident the join is right, use propose_measure_sql (with lookup_value(...) in sql_expression) "
        "instead, for human review.",
        CONFIRM_LOOKUP_BINDING_SCHEMA,
    )
    async def confirm_lookup_binding(args: dict[str, Any]) -> dict[str, Any]:
        field_id = args["field_id"]
        binding_key = args["binding_key"]
        local_key_column = args["local_key_column"]

        field_mapping = await mappings.get_field_mapping(session_id, field_id)
        if field_mapping is None:
            return _text_result(
                f"{field_id!r} has no confirmed table mapping yet — resolve the table first.", is_error=True
            )

        try:
            columns = await introspection.describe_table(
                field_mapping["resolved_schema"], field_mapping["resolved_table"]
            )
        except ValueError as error:
            return _text_result(str(error), is_error=True)
        allowed_columns = [c.name for c in columns]

        if local_key_column not in allowed_columns:
            return _text_result(
                f"{local_key_column!r} is not a real column of "
                f"{field_mapping['resolved_schema']}.{field_mapping['resolved_table']} — call describe_table "
                "to see the real columns.",
                is_error=True,
            )

        sql_expression = (
            f"MAX(lookup_value({quote_ident(local_key_column)}, {_sql_string_literal(args['join_schema'])}, "
            f"{_sql_string_literal(args['join_table'])}, {_sql_string_literal(args['join_key_column'])}, "
            f"{_sql_string_literal(args['target_column'])}))"
        )
        validation = validate_scalar_aggregate(sql_expression, allowed_columns=allowed_columns)
        if not validation.ok or validation.sql is None:
            return _text_result(f"Rejected: {validation.reason}", is_error=True)

        for join_schema, join_table, join_key_col, target_col in extract_lookup_value_targets(validation.sql):
            try:
                join_columns = [c.name for c in await introspection.describe_table(join_schema, join_table)]
            except ValueError as error:
                return _text_result(f"lookup_value(...) rejected: {error}", is_error=True)
            for col in (join_key_col, target_col):
                if col not in join_columns:
                    return _text_result(
                        f"lookup_value(...) rejected: {col!r} is not a real column of {join_schema}.{join_table} "
                        "— call describe_table to see the real columns.",
                        is_error=True,
                    )

        created = await mappings.create_candidates(
            session_id,
            field_id,
            dax_expression=None,
            candidates=[
                {
                    "source_kind": "postgres_table",
                    "schema_name": field_mapping["resolved_schema"],
                    "table_name": field_mapping["resolved_table"],
                    "column_name": local_key_column,
                    "confidence": 1.0,
                    "evidence": {"notes": args.get("notes"), "auto_confirmed": True, "sql_expression": validation.sql},
                }
            ],
            measure_name=binding_key,
        )
        await mappings.resolve_measure(
            session_id=session_id,
            field_id=field_id,
            measure_name=binding_key,
            resolved_column=local_key_column,
            sql_expression=validation.sql,
            confirmed_by="agent",
            candidate_id=created[0]["id"] if created else None,
            notes=args.get("notes"),
        )
        await activity_registry.publish(
            session_id,
            "measure_sql_resolved",
            field_id=field_id,
            measure_name=binding_key,
        )
        return _text_result(
            f"Confirmed {binding_key!r} on {field_id!r} via lookup to "
            f"{args['join_schema']}.{args['join_table']}.{args['target_column']}."
        )

    @tool(
        "decline_measure",
        "Permanently record that a DAX measure or report column genuinely CANNOT be reduced to a safe SQL "
        "aggregate (VAR chains beyond simple aliasing, SWITCH, nested CALCULATE, cross-table filters, time "
        "intelligence, or a ratio/composition of OTHER measures that are themselves unresolved) — no human "
        "review needed. This is a NORMAL, EXPECTED, GOOD outcome for genuinely complex logic, not a failure "
        "— it just means that value renders as a table instead of a chart, which is honest and safe. Always "
        "prefer this over fabricating a weak SQL guess just to have submitted *something*, and prefer it "
        "over asking a human a question they can't usefully answer without rewriting the whole DAX measure "
        "themselves. If several pending measures on the same table are blocked by the exact same underlying "
        "issue (e.g. they all depend on one unresolved 'Status'/'Metric' field), call this once per measure "
        "with a short, consistent reason — never open a separate ask_user_question for each one; a human "
        "reading several near-identical questions is far more frustrating than seeing one calm note per "
        "item in the activity log.",
        DECLINE_MEASURE_SCHEMA,
    )
    async def decline_measure(args: dict[str, Any]) -> dict[str, Any]:
        field_id = args["field_id"]
        measure_name = args["measure_name"]
        reason = args["reason"]

        field_mapping = await mappings.get_field_mapping(session_id, field_id)
        if field_mapping is None:
            return _text_result(
                f"{field_id!r} has no confirmed table mapping yet — resolve the table first.", is_error=True
            )

        created = await mappings.create_candidates(
            session_id,
            field_id,
            dax_expression=None,
            candidates=[{"source_kind": "unsupported_source", "evidence": {"reason": reason, "declined_by": "agent"}}],
            measure_name=measure_name,
        )
        if created:
            await mappings.reject_measure(session_id, field_id, measure_name, candidate_id=created[0]["id"])
        await activity_registry.publish(
            session_id,
            "measure_declined",
            field_id=field_id,
            measure_name=measure_name,
            reason=reason,
        )
        return _text_result(
            f"Recorded: {measure_name!r} on {field_id!r} can't be safely reduced to SQL — will render as a "
            f"table, no human action needed. Reason: {reason}"
        )

    @tool(
        "list_context_docs",
        "List supplementary documents AND free-text notes the human has attached to this session (Excel "
        "extracts, data dictionaries, READMEs, or typed notes) — call this first, then read_context_doc on "
        "whichever looks relevant.",
        {},
    )
    async def list_context_docs(_args: dict[str, Any]) -> dict[str, Any]:
        docs = await sessions.list_context_docs(session_id)
        if not docs:
            return _text_result("(no supplementary documents or notes have been added to this session)")
        lines = []
        for d in docs:
            if d["file_kind"] == "note":
                preview = (d["extracted_text"] or "")[:100]
                lines.append(f"{d['original_filename']}: {preview}")
            else:
                suffix = " — could not be read" if d["extraction_error"] else ""
                lines.append(f"{d['original_filename']} ({d['file_kind']}){suffix}")
        return _text_result("\n".join(lines))

    @tool(
        "read_context_doc",
        "Read the extracted text of one supplementary document by its exact filename (see "
        "list_context_docs). Use this before deciding a column/measure's business rule is unexplainable — "
        "the attached document may be exactly the source that computed it (e.g. the original Excel extract).",
        {"filename": str},
    )
    async def read_context_doc(args: dict[str, Any]) -> dict[str, Any]:
        docs = await sessions.list_context_docs(session_id)
        doc = next((d for d in docs if d["original_filename"] == args["filename"]), None)
        if doc is None:
            names = ", ".join(d["original_filename"] for d in docs) or "(none attached)"
            return _text_result(f"No attached document named {args['filename']!r}. Attached: {names}", is_error=True)
        if doc["extraction_error"]:
            return _text_result(
                f"{doc['original_filename']} could not be read: {doc['extraction_error']}", is_error=True
            )
        return _text_result(doc["extracted_text"] or "(this document has no extractable text)")

    return [
        list_schemas,
        list_tables,
        search_schema,
        describe_table,
        sample_rows,
        run_readonly_sql,
        ask_user_question,
        record_confident_mapping,
        propose_mapping_candidates,
        propose_measure_sql,
        confirm_measure_sql,
        confirm_column_binding,
        confirm_lookup_binding,
        decline_measure,
        list_context_docs,
        read_context_doc,
    ]
