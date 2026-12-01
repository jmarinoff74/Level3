"""GSQ Quality demo data as a queryable dataset.

Answers the platform's ``QuerySpec`` from synthetic rows via
``central_reporting_core.memory_datasets``, so the generic canvas kinds and the
read-only agent tools work here exactly as they do against a warehouse.
``DEMO_DATA_STORAGE=sqlite`` reads an ignored, startup-generated fixture;
memory is the default.
"""

from __future__ import annotations

import asyncio
from typing import Any

from central_reporting_core.demo_fixture import DemoFixture

from central_reporting_agent.framework.datasets import Column, DatasetInfo, QuerySpec, ResultSet
from central_reporting_core import memory_datasets as mem

from central_reporting_domain_gsq_quality import mock_data

SOURCE = "gsq_quality_demo (synthetic)"

DATASETS: dict[str, str] = {
    "supply_alerts": (
        "PROACTIVE. Supply exposure caused by our own quality holds — a lot on hold is only a "
        "quality problem until the cover runs out. Severity is the arithmetic: Shortfall Days = "
        "Projected Days To Release minus Days of Cover Remaining. Positive means we run short "
        "BEFORE the lot can release. Carries Why You Are Seeing This, Recommended Action, "
        "Decision Needed By and Owner. Use for 'what is urgent', 'what is at risk', 'what needs "
        "me now'."
    ),
    "supply_exposure": (
        "Supply exposure aggregated to PRODUCT and MARKET — the executive view of supply_alerts. "
        "Lots Held, Sites Involved, Days To Shortfall, Worst Shortfall Days, Exposure "
        "(Shortfall projected / Cover holds), Earliest Decision Date, Primary Cause, Owner. "
        "Use this, not supply_alerts, when the question is about markets or products rather "
        "than a specific lot."
    ),
    "right_first_time": (
        "Monthly right-first-time per site for the last 12 months: batches released with no "
        "deviation, rework or investigation. Right First Time %, Batches, Batches With "
        "Deviation, Direction (improving/declining). THE leading indicator — use it for "
        "'better or worse', trend, or momentum questions."
    ),
    "inspection_readiness": (
        "One row per site: evidence completeness, missing/expired items, repeat deviations, "
        "failed CAPA effectiveness checks, days to assemble an inspection pack, and a quotable "
        "Status Driver. START HERE for 'are we inspection ready'."
    ),
    "evidence_chain": (
        "Every evidence item an inspector asks for, per lot — batch record, deviation, release "
        "testing, environmental monitoring, equipment qualification, cleaning, calibration, "
        "training, material CoA, stability — with the SOURCE SYSTEM it lives in and whether it "
        "can actually be produced. Use for 'can we evidence lot X'."
    ),
    "lots": "Lots with status, hold reason, days held, market, days of cover and batch value.",
    "deviations": (
        "Deviation log: classification, root cause category, owner, owning function, days open, "
        "overdue flag, and Prior Occurrences (24m) — the repeat-finding signal."
    ),
    "investigations": (
        "Laboratory investigations: Phase I (laboratory) vs Phase II (full), trigger, test, "
        "organism, whether an assignable laboratory cause was found, and the outcome."
    ),
    "capa": (
        "CAPA with owner, due date, overdue days, and — critically — the effectiveness check "
        "outcome (Pass / Fail / Not Yet Due). A failed check means the fix did not hold."
    ),
}


class GsqQualityDatasets:
    """``DatasetProvider`` over the deterministic inspection-readiness demo."""

    def __init__(self) -> None:
        # Bump when the generator's data or schema changes.
        self.fixture = DemoFixture("gsq_quality", "1", tuple(DATASETS), mock_data.table)

    def initialize(self) -> None:
        self.fixture.initialize()

    async def list_datasets(self) -> list[DatasetInfo]:
        out: list[DatasetInfo] = []
        for name, description in DATASETS.items():
            rows = await asyncio.to_thread(self.fixture.table, name)
            columns = tuple(
                Column(name=key, type=mem.infer_type(rows, key)) for key in (rows[0].keys() if rows else ())
            )
            out.append(
                DatasetInfo(
                    name=name,
                    label=name.replace("_", " ").title(),
                    description=description,
                    columns=columns,
                )
            )
        return out

    async def query(self, spec: QuerySpec) -> ResultSet:
        rows = list(await asyncio.to_thread(self.fixture.table, spec.dataset))
        if not rows and spec.dataset not in DATASETS:
            raise ValueError(f"unknown dataset {spec.dataset!r}; available: {', '.join(sorted(DATASETS))}")

        rows = [row for row in rows if all(mem.matches(row, f.column, f.op, f.value) for f in spec.filters)]
        aggregating = spec.measures and any(measure.agg != "none" for measure in spec.measures)
        rows = _aggregate(rows, spec) if aggregating else _project(rows, spec)
        rows = mem.order_rows(rows, spec.order)[: spec.limit]
        return ResultSet.from_rows(
            rows,
            meta={
                "domain": "gsq_quality",
                "dataset": spec.dataset,
                "source": SOURCE,
                "demo": True,
                "note": "Synthetic demo data. Shape follows the real quality estate; values are invented.",
            },
        )

    def cache_tables(self, spec: QuerySpec) -> tuple[str, ...]:
        return ()


def _project(rows: list[dict[str, Any]], spec: QuerySpec) -> list[dict[str, Any]]:
    columns = [*spec.dimensions, *[m.column for m in spec.measures if m.agg == "none"]]
    if not columns:
        return rows
    return [{key: row.get(key) for key in columns} for row in rows]


def _aggregate(rows: list[dict[str, Any]], spec: QuerySpec) -> list[dict[str, Any]]:
    measures = [measure for measure in spec.measures if measure.agg != "none"]
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(tuple(row.get(dim) for dim in spec.dimensions), []).append(row)

    out: list[dict[str, Any]] = []
    for key, bucket in groups.items():
        entry: dict[str, Any] = dict(zip(spec.dimensions, key))
        for measure in measures:
            label = measure.label or (
                f"{measure.agg}_{measure.column}" if spec.dimensions or len(measures) > 1 else measure.column
            )
            entry[label] = mem.apply_aggregate(measure.agg, [r.get(measure.column) for r in bucket])
        out.append(entry)
    return out
