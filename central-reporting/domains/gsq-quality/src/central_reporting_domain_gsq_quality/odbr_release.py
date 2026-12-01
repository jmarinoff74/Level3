"""Release-risk exceptions from the live ODBR L3 tables, for the QC exception drill-down.

The at-risk population is the Central Reporting orchestrator's EX-02 rule: open
batches (usage decision not A or R, or none yet, and not excluded from ODBR) whose
OTIF target is past or within 20 days. Missed is Critical, 0-10 days High, 11-20
days Medium. Reads go through the Databricks MCP (``central_reporting_core.lakebase_mcp``),
the same service principal the orchestrator uses; nothing here opens a SQL connection.

Three datasets serve the page: ``release_exceptions`` (the list),
``release_exception_cards`` (one row per card line for a batch) and
``release_exception_summary`` (the headline, written by a model once per batch and load).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any, Protocol, cast

from pydantic import BaseModel

from central_reporting_agent.framework.datasets import DatasetInfo, QuerySpec, QuerySpecError, ResultSet
from central_reporting_core import lakebase_mcp
from central_reporting_core.query_cache import query_cache

LOGGER = logging.getLogger(__name__)

TOWER = "l3_qc_odbr_batch_control_tower_v1"
DEVIATIONS = "l3_qc_odbr_deviation_detail_v1"
LABWARE = "l3_qc_odbr_labware_detail_v1"
SHIPMENTS = "l3_qc_odbr_shipment_detail_v1"

WINDOW_DAYS = 20
_MCP_PAGE_SIZE = 200
_RELEASE_LIST_LIMIT = 1000
_READ_TTL_SECONDS = 600
_SUMMARY_TTL_SECONDS = 6 * 3600
_SUMMARY_TIMEOUT_SECONDS = 45

DESCRIPTIONS = {
    "release_exceptions": (
        "Live ODBR batches at release risk (orchestrator rule EX-02): usage decision not A/R or none, "
        "OTIF target past or within 20 days. Batch ID, Product, Stage, Material, Usage Decision, OTIF Target, "
        "Days To Target (negative = past), Band (Missed/Red/Amber), Severity, Open Deviations, Open Samples, "
        "QA Ready, Loaded At."
    ),
    "release_exception_cards": (
        "Exception cards for one batch (filter Batch ID): release gates, open deviations, open QC tests and "
        "dependent shipments. One row per card line: Card, Card Title, Card Severity, Card Summary, Headers, "
        "Element, Current, Expected, Variation, State."
    ),
    "release_exception_summary": (
        "Headline for one batch (filter Batch ID): Title, Summary, Basis (model or rule), Sources, Loaded At."
    ),
}

_UD_LABELS = {"A": "Approved", "R": "Rejected"}
_TOWER_COLUMNS = [
    "batch_id",
    "product",
    "product_stage",
    "material_id",
    "material_description",
    "usage_decision_status",
    "date_otif_target",
    "date_qc_target",
    "date_deviation_target",
    "qc_approved_date",
    "qc_reason",
    "deviation_reason",
    "labware_open_sample_count",
    "open_deviation_count",
    "not_dispositioned_deviation_count",
    "all_deviations_closed_date",
    "component_batch_count",
    "non_accepted_component_batch_count",
    "genealogy_all_components_accepted",
    "mab_column_release_status",
    "moq_column_release_status",
    "sos_column_release_status",
    "is_qa_ready",
    "usage_decision_deadline",
    "planned_ship_date",
    "shipment_type",
    "AUD_LD_DTS",
]


class Client(Protocol):
    async def call(self, tool: str, arguments: Mapping[str, Any]) -> Any: ...


def _day(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _fmt(value: date | None) -> str:
    return value.strftime("%d %b %Y") if value else "—"


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _join(items: Sequence[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}" if items else ""


def _days(n: int) -> str:
    return f"{n} day" if abs(n) == 1 else f"{n} days"


def band(days_to_target: int) -> tuple[str, str]:
    """The report's colour bands, as (band, severity)."""
    if days_to_target < 0:
        return "Missed", "Critical"
    if days_to_target <= 10:
        return "Red", "High"
    return "Amber", "Medium"


def _late(target: date | None, today: date) -> tuple[str, str]:
    """Variation text and its tone for an incomplete step against its target."""
    if target is None:
        return "No target", "neutral"
    gap = (today - target).days
    if gap > 0:
        return f"{_days(gap)} late", "bad"
    return f"due in {_days(-gap)}", "warn" if -gap <= 10 else "neutral"


class ReleaseRisk:
    """Reads and shapes the ODBR release-risk datasets. ``today`` and the client are injectable for tests."""

    def __init__(
        self,
        client: Callable[[], Client | None] = lakebase_mcp.client,
        today: Callable[[], date] = lambda: datetime.now(UTC).date(),
        summarize: Callable[[Mapping[str, Any]], Awaitable[dict[str, str] | None]] | None = None,
    ) -> None:
        self._client = client
        self._today = today
        self._summarize = summarize or write_summary

    def available(self) -> bool:
        try:
            return self._client() is not None
        except lakebase_mcp.LakebaseError:
            return False

    async def _query(self, arguments: dict[str, Any]) -> list[dict[str, Any]]:
        client = self._client()
        if client is None:
            raise QuerySpecError("The ODBR release data is not configured here.")

        async def read() -> list[dict[str, Any]]:
            result = await client.call("query_table", arguments)
            return list((result or {}).get("rows", []))

        return cast(
            list[dict[str, Any]],
            await query_cache.get_or_set("qc_odbr_release", arguments, read, ttl_seconds=_READ_TTL_SECONDS),
        )

    async def at_risk(self) -> list[dict[str, Any]]:
        today = self._today()
        last = date.fromordinal(today.toordinal() + WINDOW_DAYS).isoformat()
        arguments = {
            "table_name": TOWER,
            "filters": [
                {"column": "qa_exclude_from_odbr", "op": "is_null"},
                {"column": "usage_decision_status", "op": "not_in_or_null", "value": ["A", "R"]},
                {"column": "date_otif_target", "op": "lte", "value": last},
            ],
            "columns": _TOWER_COLUMNS,
            "order_by": ["date_otif_target", "batch_id"],
        }
        rows = []
        for offset in range(0, _RELEASE_LIST_LIMIT, _MCP_PAGE_SIZE):
            page = await self._query({**arguments, "limit": _MCP_PAGE_SIZE, "offset": offset})
            rows.extend(page)
            if len(page) < _MCP_PAGE_SIZE:
                break
        listed = [self._list_row(row, today) for row in rows if _day(row.get("date_otif_target"))]
        return sorted(listed, key=lambda r: (r["Days To Target"], r["Batch ID"]))

    @staticmethod
    def _list_row(row: Mapping[str, Any], today: date) -> dict[str, Any]:
        target = cast(date, _day(row.get("date_otif_target")))
        days = (target - today).days
        name, severity = band(days)
        decision = row.get("usage_decision_status")
        return {
            "Batch ID": str(row.get("batch_id")),
            "Product": row.get("product") or "—",
            "Stage": row.get("product_stage") or "—",
            "Material": row.get("material_description") or row.get("material_id") or "—",
            "Usage Decision": _UD_LABELS.get(decision, decision) if decision else "None yet",
            "OTIF Target": target.isoformat(),
            "Days To Target": days,
            "Band": name,
            "Severity": severity,
            "Open Deviations": _int(row.get("open_deviation_count")),
            "Open Samples": _int(row.get("labware_open_sample_count")),
            "QA Ready": bool(row.get("is_qa_ready")),
            "Loaded At": str(row.get("AUD_LD_DTS") or "")[:19],
        }

    async def _batch(self, batch: str) -> dict[str, Any]:
        tower, deviations, tests, shipments = await asyncio.gather(
            self._query(
                {
                    "table_name": TOWER,
                    "filters": [{"column": "batch_id", "op": "eq", "value": batch}],
                    "columns": _TOWER_COLUMNS,
                    "limit": 1,
                }
            ),
            self._query(
                {
                    "table_name": DEVIATIONS,
                    "filters": [
                        {"column": "batch_id", "op": "eq", "value": batch},
                        {"column": "is_open", "op": "eq", "value": True},
                    ],
                    "columns": [
                        "deviation_id",
                        "deviation_description",
                        "deviation_status",
                        "risk_classification",
                        "opened_date",
                        "is_dispositioned_to_proceed",
                        "owning_department",
                    ],
                    "order_by": "opened_date",
                    "limit": 50,
                }
            ),
            self._query(
                {
                    "table_name": LABWARE,
                    "filters": [
                        {"column": "batch_id", "op": "eq", "value": batch},
                        {"column": "is_sample_complete", "op": "eq", "value": False},
                    ],
                    "aggregations": [
                        {"function": "count_distinct", "column": "sample_number", "alias": "samples"},
                        {"function": "min", "column": "test_received_timestamp", "alias": "oldest"},
                    ],
                    "group_by": ["analysis", "sample_status_meaning"],
                    "limit": 200,
                }
            ),
            self._query(
                {
                    "table_name": SHIPMENTS,
                    "filters": [{"column": "batch_id", "op": "eq", "value": batch}],
                    "columns": ["shipment_type", "planned_ship_date", "usage_decision_deadline"],
                    "order_by": "planned_ship_date",
                    "limit": 50,
                }
            ),
        )
        if not tower:
            raise QuerySpecError(f"Batch {batch} is not in the ODBR control tower.")
        return {"tower": tower[0], "deviations": deviations, "tests": tests, "shipments": shipments}

    async def cards(self, batch: str) -> list[dict[str, Any]]:
        return build_cards(await self._batch(batch), self._today())

    async def summary(self, batch: str) -> dict[str, Any]:
        data = await self._batch(batch)
        today = self._today()
        cards = build_cards(data, today)
        row = self._list_row(data["tower"], today) if _day(data["tower"].get("date_otif_target")) else None
        facts = {"batch": row or {"Batch ID": batch}, "cards": _card_facts(cards), "today": today.isoformat()}
        fallback = rule_summary(row, cards)
        written: dict[str, str] | None = None
        try:
            written = cast(
                dict[str, str] | None,
                await query_cache.get_or_set(
                    "qc_odbr_release_summary", facts, lambda: self._summarize(facts), ttl_seconds=_SUMMARY_TTL_SECONDS
                ),
            )
        except Exception as error:  # the rule headline stands in
            LOGGER.warning("release headline for %s fell back to the rule text: %s", batch, error)
        sources = sum(1 for part in ("tower", "deviations", "tests", "shipments") if data[part])
        return {
            "Batch ID": batch,
            "Title": (written or {}).get("title") or fallback["title"],
            "Summary": (written or {}).get("summary") or fallback["summary"],
            "Basis": "model" if written else "rule",
            "Sources": sources,
            "Loaded At": str(data["tower"].get("AUD_LD_DTS") or "")[:19],
        }


def _line(
    card: dict[str, Any], element: str, current: str, expected: str, variation: str, tone: str, state: str
) -> dict[str, Any]:
    return {
        **card,
        "Element": element,
        "Current": current,
        "Expected": expected,
        "Variation": variation,
        "Variation Tone": tone,
        "State": state,
    }


def _gates(tower: Mapping[str, Any], today: date) -> list[tuple[str, str, str, str, str, str, bool]]:
    """(element, current, expected, variation, tone, state, complete) per release gate the batch carries."""
    gates = []
    qc_target = _day(tower.get("date_qc_target"))
    approved = _day(tower.get("qc_approved_date"))
    open_samples = _int(tower.get("labware_open_sample_count"))
    if approved:
        gap = (approved - qc_target).days if qc_target else 0
        gates.append(
            (
                "QC testing",
                f"Approved {_fmt(approved)}",
                f"Approved by {_fmt(qc_target)}",
                f"{_days(gap)} late" if gap > 0 else "On time",
                "bad" if gap > 0 else "good",
                "Complete",
                True,
            )
        )
    else:
        variation, tone = _late(qc_target, today)
        gates.append(
            (
                "QC testing",
                f"{open_samples} samples open" if open_samples else "Not approved",
                f"Approved by {_fmt(qc_target)}",
                variation,
                tone,
                "Overdue" if tone == "bad" else "Pending",
                False,
            )
        )
    open_devs = _int(tower.get("open_deviation_count"))
    undispositioned = _int(tower.get("not_dispositioned_deviation_count"))
    dev_target = _day(tower.get("date_deviation_target"))
    if open_devs:
        variation, tone = _late(dev_target, today)
        gates.append(
            (
                "Deviations",
                f"{open_devs} open · {undispositioned} not dispositioned",
                f"Closed by {_fmt(dev_target)}",
                variation,
                tone,
                "Blocked" if undispositioned else "Pending",
                False,
            )
        )
    elif dev_target:
        closed = _day(tower.get("all_deviations_closed_date"))
        gates.append(
            (
                "Deviations",
                f"All closed {_fmt(closed)}" if closed else "None open",
                f"Closed by {_fmt(dev_target)}",
                "—",
                "neutral",
                "Complete",
                True,
            )
        )
    total = _int(tower.get("component_batch_count"))
    if total:
        refused = _int(tower.get("non_accepted_component_batch_count"))
        gates.append(
            (
                "Component batches",
                f"{total - refused} of {total} accepted",
                "All accepted",
                f"{refused} outstanding" if refused else "—",
                "bad" if refused else "neutral",
                "Incomplete" if refused else "Complete",
                not refused,
            )
        )
    columns = {
        name: tower.get(f"{key}_column_release_status")
        for key, name in (("mab", "MAb"), ("moq", "MOQ"), ("sos", "SOS"))
    }
    if any(columns.values()):
        released = [name for name, status in columns.items() if str(status or "").strip().lower() == "oui"]
        missing = [name for name in columns if name not in released]
        gates.append(
            (
                "Column release",
                f"{len(released)} of 3 released",
                "MAb, MOQ and SOS released",
                f"{', '.join(missing)} pending" if missing else "—",
                "warn" if missing else "neutral",
                "Pending" if missing else "Complete",
                not missing,
            )
        )
    if tower.get("is_qa_ready") is not None:
        ready = bool(tower.get("is_qa_ready"))
        gates.append(
            (
                "QA readiness",
                "Ready" if ready else "Not ready",
                "Ready for QA release",
                "—",
                "neutral",
                "Complete" if ready else "Not started",
                ready,
            )
        )
    decision = tower.get("usage_decision_status")
    otif = _day(tower.get("date_otif_target"))
    variation, tone = _late(otif, today)
    gates.append(
        (
            "Usage decision",
            _UD_LABELS.get(decision, f"{decision} (not final)") if decision else "None yet",
            f"Approved by {_fmt(otif)}",
            variation,
            tone,
            "Overdue" if tone == "bad" else "Pending",
            False,
        )
    )
    return gates


def build_cards(data: Mapping[str, Any], today: date) -> list[dict[str, Any]]:
    """The batch's exception cards, flattened to one row per card line, in display order."""
    tower = data["tower"]
    batch = str(tower.get("batch_id"))
    otif = _day(tower.get("date_otif_target"))
    severity = band((otif - today).days)[1] if otif else "Medium"
    rows: list[dict[str, Any]] = []

    gates = _gates(tower, today)
    incomplete = [g for g in gates if not g[6]]
    # Lower-case the first word for the sentence, but keep acronyms such as QA.
    waiting = _join([g[0] if g[0][1:2].isupper() else g[0][0].lower() + g[0][1:] for g in incomplete])
    card = {
        "Batch ID": batch,
        "Card": "gates",
        "Card Order": 1,
        "Card Severity": severity,
        "Card Title": f"Lot on hold: {len(incomplete)} of {len(gates)} release gates incomplete",
        "Card Summary": f"Batch {batch} is waiting on {waiting}; its OTIF target is {_fmt(otif)}."
        if waiting
        else f"Every release gate is complete for batch {batch}.",
        "Headers": "Element|Current state|Required state|Variation|Release impact",
    }
    rows += [_line(card, *gate[:6]) for gate in gates]

    deviations = data.get("deviations") or []
    if deviations:
        risk = {"High": "Critical", "Medium": "High"}
        worst = min(
            (risk.get(str(d.get("risk_classification")), "Medium") for d in deviations),
            key=["Critical", "High", "Medium"].index,
        )
        undecided = sum(1 for d in deviations if not d.get("is_dispositioned_to_proceed"))
        card = {
            "Batch ID": batch,
            "Card": "deviations",
            "Card Order": 2,
            "Card Severity": worst,
            "Card Title": f"{len(deviations)} open deviation{'s affect' if len(deviations) > 1 else ' affects'} this release",
            "Card Summary": f"{undecided} of {len(deviations)} {'have' if len(deviations) > 1 else 'has'} no disposition to "
            "proceed yet; the batch cannot be finally released until they close.",
            "Headers": "Element|Current state|Required state|Open for|Risk",
        }
        for d in deviations:
            opened = _day(d.get("opened_date"))
            description = str(d.get("deviation_description") or "").strip()
            rows.append(
                _line(
                    card,
                    f"{d.get('deviation_id')} · {description[:70]}{'…' if len(description) > 70 else ''}",
                    str(d.get("deviation_status") or "Open"),
                    "Closed" if d.get("is_dispositioned_to_proceed") else "Dispositioned to proceed",
                    _days((today - opened).days) if opened else "—",
                    "bad" if not d.get("is_dispositioned_to_proceed") else "warn",
                    str(d.get("risk_classification") or "Unclassified"),
                )
            )

    # Once QC is approved, the samples still open do not hold the release.
    tests = [] if tower.get("qc_approved_date") else data.get("tests") or []
    if tests:
        qc_target = _day(tower.get("date_qc_target"))
        variation, tone = _late(qc_target, today)
        samples = sum(_int(t.get("samples")) for t in tests)
        card = {
            "Batch ID": batch,
            "Card": "tests",
            "Card Order": 3,
            "Card Severity": "High" if tone == "bad" else "Medium",
            "Card Title": f"{samples} QC sample{'s' if samples != 1 else ''} not complete",
            "Card Summary": f"Open samples across {len(tests)} analysis line{'s' if len(tests) != 1 else ''}; "
            f"QC approval is due {_fmt(qc_target)}.",
            "Headers": "Analysis|Samples open|Required state|Variation|Sample status",
        }
        for t in sorted(tests, key=lambda t: -_int(t.get("samples"))):
            rows.append(
                _line(
                    card,
                    str(t.get("analysis") or "—"),
                    str(_int(t.get("samples"))),
                    f"Approved by {_fmt(qc_target)}",
                    variation,
                    tone,
                    str(t.get("sample_status_meaning") or "Open"),
                )
            )

    shipments = data.get("shipments") or []
    if shipments:
        card = {
            "Batch ID": batch,
            "Card": "shipments",
            "Card Order": 4,
            "Card Severity": severity,
            "Card Title": f"Impact on planned shipments: {len(shipments)} depend on this batch",
            "Card Summary": "Shipments planned against this batch, with the usage decision each one needs.",
            "Headers": "Shipment|Dependent on|Decision needed by|Time to impact|Planned ship",
        }
        for s in shipments:
            deadline = _day(s.get("usage_decision_deadline")) or _day(s.get("planned_ship_date"))
            gap = (deadline - today).days if deadline else None
            rows.append(
                _line(
                    card,
                    str(s.get("shipment_type") or "Shipment"),
                    f"Batch {batch}",
                    _fmt(deadline),
                    "Passed" if gap is not None and gap < 0 else (_days(gap) if gap is not None else "—"),
                    "bad" if gap is not None and gap < 0 else "warn" if gap is not None and gap <= 10 else "neutral",
                    _fmt(_day(s.get("planned_ship_date"))),
                )
            )
    for index, row in enumerate(rows):
        row["Line"] = index
    return rows


def _card_facts(cards: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for row in cards:
        card = grouped.setdefault(
            str(row["Card"]), {"title": row["Card Title"], "severity": row["Card Severity"], "lines": []}
        )
        card["lines"].append({k: row[k] for k in ("Element", "Current", "Expected", "Variation", "State")})
    return list(grouped.values())


def rule_summary(row: Mapping[str, Any] | None, cards: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """The headline without a model: what the facts say, plainly."""
    if not row:
        return {"title": "Release status", "summary": "This batch has no OTIF target in ODBR."}
    days = int(row["Days To Target"])
    title = {
        "Missed": "Lot release past its OTIF date",
        "Red": "Lot release at critical risk",
        "Amber": "Lot release due soon",
    }[row["Band"]]
    when = f"{_days(-days)} past its OTIF target" if days < 0 else f"due for release in {_days(days)}"
    titles = sorted({str(c["Card Title"]) for c in cards if c["Card"] != "gates"})
    blockers = "; ".join(t[0].lower() + t[1:] for t in titles)
    gate = next((str(c["Card Title"]) for c in cards if c["Card"] == "gates"), "")
    summary = (
        f"Batch {row['Batch ID']} ({row['Product']} {row['Stage']}) is {when}. {gate.split(': ', 1)[-1].capitalize()}"
    )
    return {"title": title, "summary": f"{summary}{'; ' + blockers if blockers else ''}."}


INSTRUCTIONS = """You write the headline of a QC release-risk page for a quality lead.
Use ONLY the JSON facts given. Return a title of at most 7 words that names the situation in sentence case,
without the batch number (for example "Lot release past its OTIF date"), and a summary of at most two
sentences (under 60 words) naming the batch, how far it is from its OTIF target and what holds it.
No probabilities, confidence figures, causes, predictions or recommendations to release.
Plain words, no marketing tone."""


class Headline(BaseModel):
    title: str
    summary: str


async def write_summary(facts: Mapping[str, Any]) -> dict[str, str] | None:
    """One model call; None when no model is configured or the call fails."""
    # The QC assistant's own model, so the headline and the chat agree in tone.
    model = os.getenv("QC_SUMMARY_MODEL") or os.getenv("QC_OPENAI_MODEL", "gpt-5.6-terra")
    from openai import AsyncOpenAI

    effort = (os.getenv("QC_SUMMARY_REASONING_EFFORT") or os.getenv("QC_OPENAI_REASONING_EFFORT") or "low").strip()
    try:
        response = await AsyncOpenAI(timeout=_SUMMARY_TIMEOUT_SECONDS).responses.parse(
            model=model,
            instructions=INSTRUCTIONS,
            input=json.dumps(facts, default=str),
            reasoning=cast(Any, {"effort": effort}),
            text_format=Headline,
        )
    except Exception as error:  # the rule headline stands in
        LOGGER.warning("release headline model call failed: %s", error)
        return None
    parsed = response.output_parsed
    return parsed.model_dump() if parsed else None


def _batch_filter(spec: QuerySpec) -> str:
    for f in spec.filters:
        if f.column == "Batch ID" and f.op == "eq" and f.value not in (None, ""):
            return str(f.value)
    raise QuerySpecError(f"{spec.dataset} needs a filter Batch ID eq <batch>.")


async def query(risk: ReleaseRisk, spec: QuerySpec) -> ResultSet:
    if spec.dataset == "release_exceptions":
        rows = await risk.at_risk()
        rows = [r for r in rows if all(r.get(f.column) == f.value for f in spec.filters if f.op == "eq")]
    elif spec.dataset == "release_exception_cards":
        rows = await risk.cards(_batch_filter(spec))
    elif spec.dataset == "release_exception_summary":
        rows = [await risk.summary(_batch_filter(spec))]
    else:
        raise QuerySpecError(f"Unknown dataset {spec.dataset}")
    return ResultSet.from_rows(
        rows[: spec.limit],
        meta={
            "domain": "qc_showcase",
            "dataset": spec.dataset,
            "demo": False,
            "source": "ODBR L3 via the Databricks MCP",
            "matched_rows": len(rows),
            "returned_rows": min(len(rows), spec.limit),
            "truncated": len(rows) > spec.limit,
        },
    )


def infos() -> list[DatasetInfo]:
    return [
        DatasetInfo(name=name, label=name.replace("_", " ").title(), description=text, columns=())
        for name, text in DESCRIPTIONS.items()
    ]
