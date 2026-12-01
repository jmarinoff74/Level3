"""Statement-shape enforcement — the security boundary for ``pg_bridge_connector``.

Unlike ``dbx_connector.query_spec`` (a closed table/column allow-list with no
SQL text anywhere), Source Bridge's lineage agent must explore an
uncatalogued schema, so this connector accepts free SQL *text*. The boundary
here is not "which tables" but "which statement shapes": exactly one
``SELECT`` (optionally with a ``WITH`` clause) per call, nothing else,
verified by parsing with ``sqlglot`` and walking the full AST rather than by
string matching — see ADR-0004.

Validated behavior (exercised in
``packages/python/platform-core/tests/test_pg_bridge_query_validator.py``,
against sqlglot's actual parse trees, not assumptions about its API):

- ``sqlglot.parse()`` splits on ``;``. A real second statement (including one
  smuggled after a comment, e.g. ``SELECT 1; DROP TABLE x``) always parses to
  its own concrete node (``Drop``, ``Insert``, ...), so counting non-trivial
  statements catches it. A bare trailing ``;`` (optionally followed only by a
  comment) parses to ``None`` or an inert ``exp.Semicolon`` and is ignored.
- A writable CTE (``WITH t AS (INSERT ... RETURNING id) SELECT * FROM t``)
  parses its *top-level* node as ``Select`` — the top-level type check alone
  is not sufficient. The nested ``Insert`` is only visible by walking the
  full tree, which is why every node in the tree is checked, not just the
  root.
- ``LIMIT`` lives at ``node.args["limit"]`` on both ``Select`` and ``Union``
  top-level nodes and can be replaced in place via ``node.set("limit", ...)``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import cast

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError

from central_reporting_core.db import quote_ident
from central_reporting_core.workday_sql import WORKDAYS_BETWEEN_TEMPLATE as _WORKDAYS_BETWEEN_TEMPLATE

DIALECT = "postgres"

DEFAULT_ROW_CAP = 200
MAX_ROW_CAP = 5000

# Top-level statement shapes that are allowed. A CTE (``WITH ... SELECT``)
# attaches to the Select/Union node itself in sqlglot's tree, so no separate
# "With" wrapper type needs to be allow-listed here.
_ALLOWED_ROOT_TYPES: tuple[type[exp.Expression], ...] = (exp.Select, exp.Union, exp.Except, exp.Intersect)

# Any of these node types anywhere in the parsed tree — not just at the root —
# marks the statement as disallowed. This is what catches a writable CTE
# smuggled inside an otherwise-SELECT-shaped statement.
_FORBIDDEN_NODE_TYPES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Alter,
    exp.Create,
    exp.Merge,
    exp.Command,
    exp.Grant,
    exp.Into,
    exp.TruncateTable,
    exp.Copy,
    exp.Pragma,
    exp.Set,
    exp.Use,
    exp.Cache,
    exp.Refresh,
)

# Functions that can exfiltrate data, hold a connection open, or shell out,
# even from a read-only role. Matched case-insensitively against the parsed
# function name (unrecognized functions parse as exp.Anonymous; sqlglot still
# exposes `.name` uniformly across both exp.Anonymous and known exp.Func
# subclasses).
_DENYLISTED_FUNCTIONS: frozenset[str] = frozenset(
    {
        "pg_sleep",
        "pg_sleep_for",
        "pg_sleep_until",
        "pg_terminate_backend",
        "pg_cancel_backend",
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "pg_ls_logdir",
        "pg_ls_waldir",
        "pg_stat_file",
        "pg_reload_conf",
        "pg_rotate_logfile",
        "lo_import",
        "lo_export",
        "dblink",
        "dblink_connect",
        "dblink_exec",
        "dblink_send_query",
        "copy_from_program",
    }
)


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    reason: str | None = None
    sql: str | None = None


def validate(
    sql_text: str,
    *,
    row_cap: int = DEFAULT_ROW_CAP,
    allowed_schemas: Sequence[str] | Callable[[str], bool] | None = None,
) -> ValidationResult:
    """Validate that ``sql_text`` is exactly one read-only ``SELECT``/``WITH...SELECT``.

    On success, returns the statement re-rendered with a ``LIMIT`` clause
    capped at ``row_cap`` (never above ``MAX_ROW_CAP``). Callers must still
    enforce the cap client-side when reading rows back — this is one of two
    independent layers, not the only one.

    When ``allowed_schemas`` is given, every schema-qualified table reference
    (``exp.Table.db``) must satisfy it — an unqualified reference is permitted
    here since it resolves through the connection's own ``search_path``,
    which ``pg_bridge_connector.scope`` restricts to the same allow-list as a
    second, independent layer. Accepts either a fixed collection of schema
    names or a predicate (e.g. ``scope.is_schema_allowed``, which also covers
    the dev-only wildcard mode) — a predicate is checked per reference rather
    than materializing every schema up front.
    """
    if not isinstance(sql_text, str) or not sql_text.strip():
        return ValidationResult(ok=False, reason="query text is required")

    row_cap = max(1, min(int(row_cap), MAX_ROW_CAP))

    try:
        parsed = sqlglot.parse(sql_text, read=DIALECT)
    except (ParseError, TokenError) as error:
        return ValidationResult(ok=False, reason=f"unparsable SQL: {error}")

    statements = [
        statement for statement in parsed if statement is not None and not isinstance(statement, exp.Semicolon)
    ]
    if len(statements) != 1:
        return ValidationResult(ok=False, reason="exactly one SELECT or WITH...SELECT statement is required")

    root = statements[0]
    if not isinstance(root, _ALLOWED_ROOT_TYPES):
        return ValidationResult(
            ok=False,
            reason=f"only a single SELECT or WITH...SELECT is allowed, got {type(root).__name__}",
        )

    schema_check: Callable[[str], bool] | None
    if allowed_schemas is None:
        schema_check = None
    elif callable(allowed_schemas):
        schema_check = allowed_schemas
    else:
        allowed_set = set(allowed_schemas)
        schema_check = allowed_set.__contains__

    for node in root.walk():
        if isinstance(node, _FORBIDDEN_NODE_TYPES):
            return ValidationResult(ok=False, reason=f"disallowed construct: {type(node).__name__}")
        if isinstance(node, exp.Func):
            name = (node.name or "").strip().lower()
            if name in _DENYLISTED_FUNCTIONS:
                return ValidationResult(ok=False, reason=f"disallowed function: {name}")
        if schema_check is not None and isinstance(node, exp.Table) and node.db and not schema_check(node.db):
            return ValidationResult(ok=False, reason=f"schema {node.db!r} is outside the configured allow-list")

    limited = _cap_limit(root, row_cap)
    return ValidationResult(ok=True, sql=limited.sql(dialect=DIALECT))


_ALLOWED_AGGREGATE_NODE_TYPES: tuple[type[exp.Expression], ...] = (
    exp.Sum,
    exp.Avg,
    exp.Max,
    exp.Min,
    exp.Count,
)

# A single named exception to "every non-aggregate Func node is rejected":
# not a real Postgres function, but a fixed macro this module itself expands
# (see ``_expand_workdays_between``) into a verified closed-form business-day
# count — never agent-authored arithmetic. Recognized ONLY as
# ``workdays_between(<plain column>, <plain column>)`` — exactly two bare
# column operands, nothing nested inside them (a literal, a CAST, another
# function call) — so the agent's only real choice is *which two confirmed
# date columns*, never how the count itself gets computed. That's the
# significant difference from letting the agent free-hand a GREATEST/LEAST/
# EXTRACT/SIGN expression of its own: this module's own formula is the only
# one that ever runs, so a wrong LLM-authored variant of the (genuinely
# fiddly, verified against real DEV2 data — see ``_expand_workdays_between``)
# arithmetic can never reach Postgres.
_WORKDAY_DIFF_FUNCTION_NAME = "workdays_between"

# The closed-form expansion of ``workdays_between(a, b)``: the count of
# weekdays (Mon-Fri) strictly after ``a`` through and including ``b`` — 0 if
# ``a == b``, and negated (b before a) if ``b < a``, so ``a``/``b`` order
# never has to be normalized by the caller. This is Source Bridge's
# "Days Late (Workdays)" measure's real formula — confirmed EXACTLY (not
# approximately) against real DEV2 batches from the source ``Pred
# Overview.pbix`` file (``event_theor_dt``/``event_actual_dt`` in
# ``po_adh.txn_event_dtl_glbl``: 2025-09-03->2025-10-02 = 21,
# 2025-12-10->2026-01-29 = 36, 2026-03-03->2026-04-17 = 33 — the report's own
# "Days Late" values for those exact batches) and independently verified
# against a 300-random-date-pair sweep (±200 days, both orderings) run
# directly against Postgres with zero mismatches against a Python
# day-by-day ground truth. Derivation: split the closed interval into whole
# 7-day weeks (5 workdays each) plus a 0-6 day remainder, then count weekend
# days within just that remainder via two clamped-overlap terms (the second
# term catches the remainder window wrapping across a week boundary) rather
# than a per-day loop/CASE, since only SUM/AVG/MAX/MIN/COUNT-style aggregate
# shapes are otherwise allowed inside this validator.
# A second named exception, same philosophy as workdays_between: not a real
# Postgres function, a fixed shape this module expands into a scalar
# subquery — never an agent-authored JOIN. The mapping model otherwise
# assumes one resolved table per PowerBI field; a real session surfaced
# columns (Brand, Material Description, Plant Name) that live on a genuinely
# DIFFERENT dimension table, reachable only via an equality join on a key
# column (e.g. batch_num) — something no aggregate-over-one-table expression
# could ever express. Recognized ONLY as ``lookup_value(<plain column>,
# 'join_schema', 'join_table', 'join_key_column', 'target_column')`` — one
# bare column (the local join key, still checked against ``allowed_columns``
# like any other column reference) followed by exactly four STRING LITERALS
# naming the join target. Those four literals are never trusted as real by
# this module alone — ``propose_measure_sql`` additionally checks the named
# schema/table/columns actually exist (via ``introspection.describe_table``,
# which itself enforces the schema allow-list) before ever showing the
# proposal to a human; see ``extract_lookup_value_targets``.
_LOOKUP_VALUE_FUNCTION_NAME = "lookup_value"

# The reserved alias every wrapping query built OUTSIDE this module (see
# routes.py's ``bridge_dashboard_fetch``, the only caller of
# ``plan_lookup_joins``) MUST give its outer ``FROM`` table — required for a
# ``lookup_value(...)`` join condition to actually correlate. Verified live, the naive
# approach (leaving the outer reference bare/unqualified, only aliasing the
# lookup table) is NOT enough: a bare, unqualified reference inside a nested
# subquery always resolves to the INNERMOST scope FIRST if a column of that
# name exists there AT ALL, regardless of whether that inner table happens to
# be aliased elsewhere — aliasing a table never hides its own columns from
# unqualified reference. Since the join key column is, in the overwhelmingly
# common real case, named identically on both sides (e.g. `po_num`/`batch_num`
# — the natural key), a bare outer reference silently rebinds to the LOOKUP
# table's own column instead of the intended outer row, turning the join
# condition into a same-table self-tautology (`po_num = po_num`, always
# true) instead of a real per-row correlation — confirmed live: every one of
# 928,540 rows returned the exact same constant value. Qualifying ONLY the
# lookup side (as an earlier, insufficient fix here did) does not solve this;
# the OUTER reference must be qualified too, which requires the wrapping
# query to alias its FROM table with this exact name.
OUTER_ROW_ALIAS = "_bridge_row"


def _expand_workdays_between(node: exp.Anonymous, *, dialect: str) -> exp.Expression:
    a_sql = node.expressions[0].sql(dialect=dialect)
    b_sql = node.expressions[1].sql(dialect=dialect)
    lo = f"LEAST({a_sql}::date, {b_sql}::date)"
    hi = f"GREATEST({a_sql}::date, {b_sql}::date)"
    wa = f"EXTRACT(ISODOW FROM ({lo} + 1))::int"
    formula = _WORKDAYS_BETWEEN_TEMPLATE.format(a=a_sql, b=b_sql, lo=lo, hi=hi, wa=wa)
    return cast(exp.Expression, sqlglot.parse_one(formula, read=dialect))


@dataclass(frozen=True)
class LookupJoin:
    """One deduplicated ``lookup_value(...)`` join target, to be added as a
    single ``LEFT JOIN`` to the caller's own FROM clause — see
    ``plan_lookup_joins``. ``target_cols`` lists every distinct target column
    pulled off this same join (schema/table/join_key_col/local_col) across
    the whole batch of expressions planned together, so e.g. Brand and
    Material Description pulled from the same ``ref_batch_dtl_glbl`` batch
    join share one join, not two."""

    alias: str
    schema: str
    table: str
    join_key_col: str
    local_col: str
    target_cols: tuple[str, ...]

    def join_sql(self, *, dialect: str = DIALECT) -> str:
        """Joins a ``DISTINCT ON``-deduplicated copy of the lookup table,
        never the raw table directly — required because neither real lookup
        table this was built for has a unique constraint on its natural key
        (confirmed against real DEV2 data: ``ref_batch_dtl_glbl`` has ~2,300
        duplicate ``batch_num``s across 45,245 rows; ``ref_po_dtl_glbl`` has
        only 49,624 distinct ``batch_num``s across 105,476 rows — over half
        its rows share a key with another row). A plain ``LEFT JOIN``
        straight against either table would fan out every outer row whose
        key is duplicated, silently inflating any OTHER aggregate
        (SUM/AVG/COUNT) computed in the same query — MAX/MIN happen to be
        duplication-invariant, but this has to hold for every aggregate
        shape ``validate_scalar_aggregate`` allows, not just the ones
        today's widgets happen to use. Deduplicating first keeps this join
        strictly 1:(0 or 1) against the outer table regardless of how dirty
        the source table's key is — and, unlike the correlated subquery this
        replaces, still gives Postgres a real hash-join plan (one pass to
        build the deduplicated side, one pass to probe it) with no index
        required, rather than a per-outer-row re-scan of the whole lookup
        table (confirmed live: with no index on either lookup table's join
        key and a 928,540-row outer table, that re-scan never finished)."""
        target_list = ", ".join(quote_ident(c) for c in self.target_cols)
        key = quote_ident(self.join_key_col)
        dedup_subquery = (
            f"(SELECT DISTINCT ON ({key}) {key}, {target_list} "
            f"FROM {quote_ident(self.schema)}.{quote_ident(self.table)} ORDER BY {key})"
        )
        alias = quote_ident(self.alias)
        return f"LEFT JOIN {dedup_subquery} AS {alias} ON {alias}.{key} = {OUTER_ROW_ALIAS}.{self.local_col}"


def plan_lookup_joins(expressions: Sequence[str], *, dialect: str = DIALECT) -> tuple[list[LookupJoin], list[str]]:
    """Expand ``workdays_between(...)``/``lookup_value(...)`` macros across a
    whole request's worth of already-validated scalar-aggregate SQL strings
    at once, turning every ``lookup_value(...)`` call into a real join
    reference instead of a correlated scalar subquery (this module's earlier
    approach — see ``LookupJoin.join_sql``'s docstring for exactly why that
    was replaced: it silently hung on real data with no index on either
    lookup table's join key, since a correlated subquery re-scans the whole
    lookup table once per OUTER row).

    Every DISTINCT ``lookup_value(...)`` call across ``expressions`` — deduped
    by its join schema/table/key/local-column — becomes one uniquely aliased
    ``LookupJoin``; every call site is rewritten in place to reference that
    join's target column directly. Callers (``routes.py``'s
    ``bridge_dashboard_fetch``) must append every returned join's
    ``join_sql()`` to their query's FROM clause, in the order returned,
    before executing any of the returned rewritten expressions — and that
    FROM clause's own table must be aliased ``OUTER_ROW_ALIAS`` for the join
    condition to correlate (see its docstring).

    Whenever the batch produces at least one join, EVERY bare (unqualified)
    column reference in EVERY expression — not just the ones that themselves
    call ``lookup_value(...)`` — is additionally qualified with
    ``OUTER_ROW_ALIAS``. This is required, not cosmetic: confirmed live
    against a real ingested widget, a sibling expression with no
    ``lookup_value(...)`` call of its own (``COUNT(DISTINCT batch_num)
    FILTER (WHERE event_nm = 'qa_usage_decision' AND NOT event_actual_dt IS
    NULL)``) still broke with "column reference batch_num is ambiguous" once
    a JOIN was added for a different sibling expression in the very same
    query (the join's own deduplicated subquery necessarily selects its
    join-key column under its real name, e.g. ``batch_num``, to join on).
    Every expression shares one FROM clause once joins are added, so
    ambiguity isn't scoped to the expression that introduced the join.
    Qualification is skipped entirely when no join exists for the whole
    batch, keeping the common (no ``lookup_value`` anywhere) case's SQL
    exactly as plain as before."""
    parsed_exprs = [sqlglot.parse_one(sql_text, read=dialect) for sql_text in expressions]

    # Pass 1: discover every lookup_value(...) call across the whole batch,
    # grouping by (schema, table, join_key_col, local_col) so calls sharing
    # the same join accumulate into one join's target_cols instead of
    # producing a duplicate join per call.
    order: list[tuple[str, str, str, str]] = []
    targets_by_key: dict[tuple[str, str, str, str], list[str]] = {}
    for parsed in parsed_exprs:
        for node in parsed.walk():
            if isinstance(node, exp.Anonymous) and (node.name or "").strip().lower() == _LOOKUP_VALUE_FUNCTION_NAME:
                local_col_sql = node.expressions[0].sql(dialect=dialect)
                join_schema, join_table, join_key_col, target_col = (arg.this for arg in node.expressions[1:])
                key = (join_schema, join_table, join_key_col, local_col_sql)
                targets = targets_by_key.setdefault(key, [])
                if key not in order:
                    order.append(key)
                if target_col not in targets:
                    targets.append(target_col)

    alias_by_key = {key: f"_lookup_{i}" for i, key in enumerate(order)}
    joins = [
        LookupJoin(
            alias=alias_by_key[key],
            schema=key[0],
            table=key[1],
            join_key_col=key[2],
            local_col=key[3],
            target_cols=tuple(targets_by_key[key]),
        )
        for key in order
    ]

    def _expand(node: exp.Expression) -> exp.Expression:
        if not isinstance(node, exp.Anonymous):
            return node
        name = (node.name or "").strip().lower()
        if name == _WORKDAY_DIFF_FUNCTION_NAME:
            return _expand_workdays_between(node, dialect=dialect)
        if name == _LOOKUP_VALUE_FUNCTION_NAME:
            local_col_sql = node.expressions[0].sql(dialect=dialect)
            join_schema, join_table, join_key_col, target_col = (arg.this for arg in node.expressions[1:])
            alias = alias_by_key[(join_schema, join_table, join_key_col, local_col_sql)]
            return cast(
                exp.Expression,
                sqlglot.parse_one(f"{quote_ident(alias)}.{quote_ident(target_col)}", read=dialect),
            )
        return node

    def _qualify_bare_columns(node: exp.Expression) -> exp.Expression:
        # Run as a SEPARATE pass, strictly after _expand has already turned
        # every lookup_value(...) call into an alias-qualified column
        # reference — a lookup_value call's own local-key argument (e.g. the
        # bare `batch_num` in `lookup_value(batch_num, ...)`) must stay bare
        # while _expand still needs to read its plain name; qualifying
        # columns in the same pass would corrupt that.
        if isinstance(node, exp.Column) and not node.table:
            node.set("table", exp.to_identifier(OUTER_ROW_ALIAS))
        return node

    rewritten = []
    for parsed in parsed_exprs:
        expanded = parsed.transform(_expand)
        if joins:
            expanded = expanded.transform(_qualify_bare_columns)
        rewritten.append(expanded.sql(dialect=dialect))
    return joins, rewritten


def extract_lookup_value_targets(sql_text: str) -> list[tuple[str, str, str, str]]:
    """Every ``lookup_value(...)`` call's ``(join_schema, join_table,
    join_key_col, target_col)`` literal arguments in an ALREADY-VALIDATED
    scalar-aggregate SQL string (i.e. the ``.sql`` a prior
    ``validate_scalar_aggregate`` call returned).

    ``validate_scalar_aggregate`` only checked the *shape* (one column, four
    string literals) — it has no DB access, so it can't know whether the
    named schema/table/columns are even real. Callers (``propose_measure_sql``)
    use this to pull those literal values back out and check each one via
    ``introspection.describe_table`` (which also enforces the schema
    allow-list) before a proposal is ever shown to a human."""
    parsed = sqlglot.parse_one(sql_text, read=DIALECT)
    targets: list[tuple[str, str, str, str]] = []
    for node in parsed.walk():
        if isinstance(node, exp.Anonymous) and (node.name or "").strip().lower() == _LOOKUP_VALUE_FUNCTION_NAME:
            _local, schema_lit, table_lit, key_lit, target_lit = node.expressions
            targets.append((schema_lit.this, table_lit.this, key_lit.this, target_lit.this))
    return targets


# Numeric-only — a cast is allowed strictly to coerce a text-typed source
# column for aggregation (the same role DAX's own `VALUE(...)` plays), never
# to reinterpret data as something it isn't (e.g. no casting to `bytea`).
_ALLOWED_CAST_TYPES: frozenset[str] = frozenset(
    {"int", "integer", "bigint", "smallint", "numeric", "decimal", "double precision", "real", "float"}
)

# Comparison/logical shapes disallowed inside a `FILTER (WHERE ...)` clause —
# deliberately narrow scope (equality/inequality/`IN`, optionally combined
# with AND): no `OR` (widens rather than narrows scope), no pattern
# operators, nothing beyond what DAX's own `CALCULATE(<agg>, Table[Column] =
# "literal", ...)` shape needs. Denylist style (matching this module's
# existing `_DENYLISTED_FUNCTIONS` convention) since sqlglot's `exp.Condition`
# base class is too broad to allowlist directly — it also covers columns,
# literals, and the aggregate function itself, which are validated
# separately below.
#
# `GT`/`LT`/`GTE`/`LTE` are NOT denylisted here — a real session needed one
# (excluding stock-transfer-order rows from a numeric `po_num` range mixed
# into the same event table as genuine purchase orders — a real SAP
# number-range document-type split, not a hardcoded single-row pin) and no
# equality/IN shape can express "which of two disjoint numeric bands". They
# are validated separately, just below the main walk, restricted to exactly
# `column OP numeric_literal` — never column-vs-column, and never a string
# literal (which would reopen a `LIKE`/date-range-style backdoor).
_FORBIDDEN_FILTER_CONDITION_TYPES: tuple[type[exp.Expression], ...] = (
    exp.Or,
    exp.Like,
    exp.ILike,
    exp.RegexpLike,
    exp.Between,
)

_RANGE_COMPARISON_TYPES: tuple[type[exp.Expression], ...] = (exp.GT, exp.LT, exp.GTE, exp.LTE)


def validate_scalar_aggregate(sql_text: str, *, allowed_columns: Sequence[str]) -> ValidationResult:
    """Validate that ``sql_text`` is a single bare aggregate expression —
    e.g. ``MAX(days_late_power_bi::numeric)`` — not a full statement.

    This is the safety gate between an agent-proposed SQL translation of a
    DAX measure (``propose_measure_sql``) and a human being asked to trust
    it: the agent supplies only the aggregate fragment (no ``FROM``, since
    the table is already fixed — the one the field itself resolved to), and
    this function rejects anything beyond a bare aggregate over
    ``allowed_columns`` (the confirmed table's real, described columns) —
    subqueries, other tables, disallowed functions, more than one expression.
    Passing validation only means the *shape* is safe; the caller still
    composes the real wrapping query (``SELECT ... FROM schema.table ...``)
    separately and re-validates that whole statement with ``validate()``
    before ever executing it — belt and suspenders, not a substitute.

    A single ``FILTER (WHERE ...)`` clause is allowed on the aggregate,
    restricted to equality/``IN`` comparisons (optionally ANDed) between an
    allowed column and a literal — the SQL equivalent of ``CALCULATE(<agg>,
    Table[Column] = "literal")``. A numeric ``CAST``/``::`` is allowed
    strictly to coerce a text-typed column for aggregation (the same role
    DAX's own ``VALUE(...)`` plays) — never to reinterpret data as something
    it isn't.
    """
    if not isinstance(sql_text, str) or not sql_text.strip():
        return ValidationResult(ok=False, reason="an aggregate expression is required")

    try:
        wrapped = sqlglot.parse_one(f"SELECT {sql_text}", read=DIALECT)
    except (ParseError, TokenError) as error:
        return ValidationResult(ok=False, reason=f"unparsable aggregate expression: {error}")

    if not isinstance(wrapped, exp.Select) or len(wrapped.expressions) != 1:
        return ValidationResult(ok=False, reason="exactly one aggregate expression is required")

    root = wrapped.expressions[0]
    if isinstance(root, exp.Alias):
        root = root.this

    allowed = {c.lower() for c in allowed_columns}
    found_aggregate = False

    # Populated below whenever a lookup_value(...) call's own local join-key
    # column is found — checked once more after the main walk (see the
    # "self-filtering" check just below the loop).
    lookup_value_local_columns: set[str] = set()

    # A single top-level `.walk()` already reaches every descendant node,
    # including whatever sits inside a `FILTER (WHERE ...)` clause (verified
    # against sqlglot's actual parse tree, not assumed) — so every check
    # below applies uniformly regardless of where in the expression a node
    # appears; no separate nested traversal is needed for the FILTER clause.
    for node in root.walk():
        if isinstance(node, (exp.Select, exp.Subquery)):
            return ValidationResult(ok=False, reason="subqueries are not allowed in an aggregate expression")
        if isinstance(node, exp.Table):
            return ValidationResult(ok=False, reason="table references are not allowed in an aggregate expression")
        if isinstance(node, _FORBIDDEN_NODE_TYPES):
            return ValidationResult(ok=False, reason=f"disallowed construct: {type(node).__name__}")
        if isinstance(node, _FORBIDDEN_FILTER_CONDITION_TYPES):
            return ValidationResult(
                ok=False, reason=f"disallowed construct in FILTER (WHERE ...): {type(node).__name__}"
            )
        if isinstance(node, _RANGE_COMPARISON_TYPES):
            left, right = node.this, node.expression
            column, literal = (left, right) if isinstance(left, exp.Column) else (right, left)
            if not isinstance(column, exp.Column) or not isinstance(literal, exp.Literal) or literal.is_string:
                return ValidationResult(
                    ok=False,
                    reason=(
                        f"disallowed construct in FILTER (WHERE ...): {type(node).__name__} is only allowed as "
                        "a column compared to a bare numeric literal, e.g. po_num > 1000000000 — never two "
                        "columns, and never a string/date literal"
                    ),
                )
        if isinstance(node, exp.Cast):
            cast_type = str(node.to).strip().lower()
            if cast_type not in _ALLOWED_CAST_TYPES:
                return ValidationResult(ok=False, reason=f"disallowed CAST target type: {cast_type}")
        elif isinstance(node, exp.Func) and not isinstance(node, exp.And):
            # `exp.And` (allowed, for ANDed FILTER conditions) is itself a
            # sqlglot Func subclass — confirmed empirically, not assumed —
            # so it's excluded here rather than mistaken for a disallowed
            # zero-argument function.
            name = (node.name or "").strip().lower()
            if name in _DENYLISTED_FUNCTIONS:
                return ValidationResult(ok=False, reason=f"disallowed function: {name}")
            if name == _WORKDAY_DIFF_FUNCTION_NAME:
                # Narrow shape only: exactly two bare, unqualified, allowed
                # columns — no literals, casts, or nested expressions as
                # operands. The columns themselves still get the standard
                # exp.Column check below (this loop reaches them too, being
                # descendants of this node); this only constrains the
                # *shape* of workdays_between's own arguments.
                args = node.expressions
                if len(args) != 2 or not all(isinstance(arg, exp.Column) for arg in args):
                    return ValidationResult(
                        ok=False,
                        reason=f"{_WORKDAY_DIFF_FUNCTION_NAME}(...) takes exactly two plain column arguments",
                    )
            elif name == _LOOKUP_VALUE_FUNCTION_NAME:
                # Shape only: one bare column (the local join key — still
                # gets the standard exp.Column check below) followed by
                # exactly four string literals naming the join target.
                # Whether that target actually exists is NOT this function's
                # job — see extract_lookup_value_targets/propose_measure_sql.
                args = node.expressions
                if (
                    len(args) != 5
                    or not isinstance(args[0], exp.Column)
                    or not all(isinstance(arg, exp.Literal) and arg.is_string for arg in args[1:])
                ):
                    return ValidationResult(
                        ok=False,
                        reason=(
                            f"{_LOOKUP_VALUE_FUNCTION_NAME}(...) takes exactly one plain column followed by "
                            "four string literals: (local_key_column, 'join_schema', 'join_table', "
                            "'join_key_column', 'target_column')"
                        ),
                    )
                lookup_value_local_columns.add((args[0].name or "").lower())
            elif isinstance(node, exp.Coalesce):
                # Plain columns only — enough for the requested-date fallback
                # (COALESCE(po_req_upd_dlvr_dt, po_req_orig_dlvr_dt), the
                # client's own blank-updated-date rule), without opening
                # nested expressions or literals inside it. Matched by node
                # type: sqlglot's exp.Coalesce reports an empty ``.name``.
                args = [a for a in (node.this, *(node.expressions or [])) if a is not None]
                if not args or not all(isinstance(arg, exp.Column) for arg in args):
                    return ValidationResult(ok=False, reason="coalesce(...) takes plain column arguments only")
            elif isinstance(node, _ALLOWED_AGGREGATE_NODE_TYPES):
                found_aggregate = True
            else:
                return ValidationResult(ok=False, reason=f"disallowed function: {name}")
        if isinstance(node, exp.Column):
            if node.table:
                return ValidationResult(
                    ok=False, reason=f"qualified column reference {node.sql(dialect=DIALECT)!r} is not allowed"
                )
            if (node.name or "").lower() not in allowed:
                return ValidationResult(ok=False, reason=f"column {node.name!r} is not a confirmed column")

    if not found_aggregate:
        return ValidationResult(
            ok=False, reason="expression must contain exactly one aggregate function (SUM/AVG/MAX/MIN/COUNT)"
        )

    # A real session made this exact mistake repeatedly: lookup_value's own
    # local join-key column (e.g. batch_num) also appeared in a FILTER
    # equality/IN pinned to one specific literal value — e.g.
    # ``MAX(lookup_value(batch_num, ...)) FILTER (WHERE batch_num = '12899249')``.
    # That isn't a real category filter; it's the ONE row the agent happened
    # to verify against, baked in as if it were a general rule — confirmed
    # this way, the widget would show that single batch's value for every
    # row on the live dashboard, never a real per-row lookup. Filtering the
    # exact column you're joining on to a fixed value is never correct here,
    # so this has no false positives worth guarding against.
    if lookup_value_local_columns:
        for node in root.walk():
            if isinstance(node, (exp.EQ, exp.In)):
                left = node.this
                if isinstance(left, exp.Column) and (left.name or "").lower() in lookup_value_local_columns:
                    return ValidationResult(
                        ok=False,
                        reason=(
                            f"disallowed: FILTER pins lookup_value's own join column {left.name!r} to a "
                            "specific value — that's the one row you verified against, not a real category "
                            "filter; remove it so the lookup applies to every row"
                        ),
                    )

    # Deliberately NOT expanded here: this ``.sql`` is what gets stored as the
    # human-reviewed mapping (``mappings.propose_measure_sql`` -> a person
    # approves exactly this text in ``MeasureMappingChat``) — a human can
    # meaningfully judge "does workdays_between(expected, actual) make sense
    # for Days Late", never the ~1KB GREATEST/LEAST/EXTRACT/SIGN expansion
    # that formula turns into, or lookup_value's join. Only
    # ``plan_lookup_joins`` (called right before actual execution — see
    # ``bridge/routes.py``'s dashboard fetch route) turns a validated
    # ``workdays_between(...)``/``lookup_value(...)`` call into real,
    # executable Postgres, since Postgres itself has no such functions.
    return ValidationResult(ok=True, sql=root.sql(dialect=DIALECT))


def filter_equates_column(sql_text: str, column: str) -> bool:
    """True if an ALREADY-VALIDATED scalar-aggregate SQL string has a
    ``FILTER (WHERE ...)``/plain equality or ``IN`` condition pinning
    ``column`` to a specific literal.

    This exists to catch one specific, serious mistake a real Source Bridge
    session made repeatedly: ``confirm_lookup_binding`` verifies a join by
    checking ONE real row (e.g. ``batch_num = '12899249'``), and the agent
    then embedded THAT SAME row's identifying value into the "confirmed"
    SQL's own FILTER clause — e.g.
    ``MAX(lookup_value(batch_num, 'po_adh', 'ref_po_dtl_glbl', 'batch_num',
    'plant_id')) FILTER (WHERE batch_num = '12899249')`` — instead of a
    real category condition that holds for every row (like
    ``event_nm = 'material_delivered'``). Confirmed with this literal
    baked in, the resulting widget would show that ONE batch's plant for
    every row on the dashboard, not a live per-row lookup. Callers
    (``confirm_lookup_binding``) know ``column`` is the local join key
    used for THIS call, so this check has no false positives — filtering
    the exact column you're joining on to a fixed value is never correct
    for a mapping meant to work for every row."""
    parsed = sqlglot.parse_one(sql_text, read=DIALECT)
    target = column.strip().lower()
    for node in parsed.walk():
        if isinstance(node, (exp.EQ, exp.In)):
            left = node.this
            if isinstance(left, exp.Column) and (left.name or "").strip().lower() == target:
                return True
    return False


def _cap_limit(root: exp.Expression, row_cap: int) -> exp.Expression:
    """Return a copy of ``root`` with its LIMIT clamped to ``row_cap``.

    Applies whether the query already has a (possibly larger) LIMIT or none
    at all — this is the server-side half of the row-cap guardrail; callers
    must still enforce the same cap when reading the cursor back, since a
    misbehaving or future transport should not rely on the AST edit alone.
    """
    capped = root.copy()
    existing = capped.args.get("limit")
    current_value: int | None = None
    if existing is not None and existing.expression is not None:
        try:
            current_value = int(existing.expression.this)
        except (TypeError, ValueError):
            current_value = None
    if current_value is None or current_value > row_cap:
        capped.set("limit", exp.Limit(expression=exp.Literal.number(row_cap)))
    return capped
