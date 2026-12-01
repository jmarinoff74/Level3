"""An isolated QC showcase passenger on the existing domain/query contracts."""

from __future__ import annotations

import asyncio
import os

from central_reporting_agent.framework import DataDomain
from central_reporting_agent.framework.datasets import Column, DatasetInfo, QuerySpec, QuerySpecError, ResultSet
from central_reporting_core import memory_datasets as mem
from central_reporting_core.demo_fixture import DemoFixture
from central_reporting_domain_gsq_quality import odbr_release, qc_data
from central_reporting_domain_gsq_quality.datasets import _aggregate, _project

DESCRIPTIONS = {
    "exceptions": "QC-001 assay OOS, QC-002 repeat EM excursion, QC-003 incomplete release pack. Includes rule, impact, uncertainty, recommendation and accountable owner.",
    "signals": "The measured signals behind each Exception ID: actual, expected, variation, evidence state and source record.",
    "observations": "Twelve observations per exception, by Period, Actual and lower/upper specification limits. These are observations, not a forecast or monthly aggregates.",
    "evidence": "Five evidence records per exception: source system, record ID, verification status, owner and finding.",
    "decision_context": "Ordered explanation: why raised, known facts, uncertainty, operational impact and recommended next step.",
    "decision_options": "Available decision options and trade-offs. Nothing is approved or executed by this demo.",
    "history": "Related earlier observations and CAPA outcomes. A related record is not proof of the same root cause.",
    "lab_tests": "One row per lab test across 6 sites, Nov 2025–25 Oct 2026. Test ID, Lot Number, Site, Product, Month, Test Type, Department, Shift, Status, Outcome, Turnaround Hours, Target Hours, On Time, Overdue, Right First Time, Instrument ID, Analyst ID, optional Exception ID. Count tests, not distinct lots. Open tests have null turnaround, not zero.",
    "quality_monthly": "Derived from lab_tests at Site × Month grain: completed/open/overdue, on-time/late, OOS/OOT and RFT counts. On Time % and RFT % denominators are Completed Tests. Never sum or average percentages across sites: sum their numerator/denominator counts. October is partial through 25 Oct.",
    "network_monthly": "12 network-wide monthly rows. Counts sum the site-level lab_tests summaries; On Time % and RFT % are recomputed using the combined Completed Tests denominator. Use for network trends instead of averaging site percentages.",
    "turnaround_monthly": "Derived at Site × Month × Test Type grain: test counts, completed/open/overdue, Total Turnaround Hours, Average Turnaround Hours, Target Hours, On Time Tests. Weight averages with completed-test counts; open tests excluded from turnaround.",
    "em_readings": "52 weeks × 6 sites × 4 rooms × 2 sample types plus the QC-002 linked reading. CFU counts, illustrative alert/action limits, excursion Status. Compare only the same Sample Type. Count readings or excursions; missing results are not zero.",
    "capa_actions": "180 CAPAs with Site, Root Cause Category, Opened/Due dates, Month, Status, Days Overdue, Effectiveness Outcome and Owner. Failed effectiveness is a recurrence signal, not a proven cause. QC-002 links to a failed Pisa CAPA.",
    "instruments": "48 qualified instrument/workstation records linked to lab_tests and instrument_monthly through Instrument ID. Site, Department, Instrument Type, Calibration Due, Owner, Certificate State. Pending certificate verification does not imply equipment failure.",
    "instrument_monthly": "576 instrument × month capacity records: Planned Hours = Downtime Hours + Available Hours; Availability %. Aggregate hours before deriving network availability. October planned capacity is partial.",
}


class QcShowcaseDatasets:
    def __init__(self) -> None:
        self.fixture = DemoFixture("qc_showcase", "2", tuple(DESCRIPTIONS), qc_data.table)
        self.release = odbr_release.ReleaseRisk()

    def initialize(self) -> None:
        self.fixture.initialize()

    async def list_datasets(self) -> list[DatasetInfo]:
        result = []
        for name, description in DESCRIPTIONS.items():
            rows = await asyncio.to_thread(self.fixture.table, name)
            result.append(
                DatasetInfo(
                    name=name,
                    label=name.replace("_", " ").title(),
                    description=description,
                    columns=tuple(Column(name=c, type=mem.infer_type(rows, c)) for c in rows[0]),
                )
            )
        # Live ODBR release risk sits beside the fixture only where the Databricks MCP is configured.
        return result + (odbr_release.infos() if self.release.available() else [])

    async def query(self, spec: QuerySpec) -> ResultSet:
        if spec.dataset in odbr_release.DESCRIPTIONS:
            return await odbr_release.query(self.release, spec)
        rows = list(await asyncio.to_thread(self.fixture.table, spec.dataset))
        columns = set(rows[0])
        requested = {*spec.dimensions, *(m.column for m in spec.measures), *(f.column for f in spec.filters)}
        if spec.time and spec.time.column:
            requested.add(spec.time.column)
        if requested - columns:
            raise QuerySpecError(f"Unknown columns: {sorted(requested - columns)}")
        rows = [r for r in rows if all(mem.matches(r, f.column, f.op, f.value) for f in spec.filters)]
        if spec.time:
            if spec.time.grain:
                raise QuerySpecError("Use Period observations directly; time grain is not supported")
            if not spec.time.column:
                raise QuerySpecError("time.column is required")
            rows = [
                r
                for r in rows
                if (not spec.time.start or str(r[spec.time.column]) >= spec.time.start)
                and (not spec.time.end or str(r[spec.time.column]) <= spec.time.end)
            ]
        rows = _aggregate(rows, spec) if any(m.agg != "none" for m in spec.measures) else _project(rows, spec)
        result_columns = set(rows[0]) if rows else columns | {m.label for m in spec.measures if m.label}
        if {o.lstrip("-") for o in spec.order} - result_columns:
            raise QuerySpecError("Order must name a returned column")
        total_rows = len(rows)
        return ResultSet.from_rows(
            mem.order_rows(rows, spec.order)[: spec.limit],
            meta={
                "domain": "qc_showcase",
                "dataset": spec.dataset,
                "demo": True,
                "source": "QC showcase synthetic fixture",
                "as_of": qc_data.AS_OF,
                "matched_rows": total_rows,
                "returned_rows": min(total_rows, spec.limit),
                "truncated": total_rows > spec.limit,
                "note": "Invented capability-demo records. Not connected to a quality system. No action is executed.",
            },
        )

    def cache_tables(self, spec: QuerySpec) -> tuple[str, ...]:
        return ()


SKILL = """
QC Workspace is an isolated synthetic capability demo, fixed as of 26 October 2026.
Answer ONLY from query_domain_dataset(domain='qc_showcase', dataset=...). Never query
MetriqHub, PO Adherence, gsq_quality or gsq_leadership for this assistant.
Datasets: exceptions, signals, observations, evidence, decision_context, decision_options,
history, lab_tests, quality_monthly, turnaround_monthly, em_readings, capa_actions,
instruments, instrument_monthly, network_monthly. Case datasets join by Exception ID; analytics join by
Test ID, Lot Number, Instrument ID, Site and Month. Call list_domain_datasets
to inspect columns when needed. Start with exceptions and the named case.
For QC-001: assay 96.1% vs 98.0–102.0%, 12 days cover, 19 days to release, 7-day gap.
Phase I found no assignable lab cause. Mixing drift is an observation, not proven root cause.
QC-002 is an EM excursion with a failed CAPA; QC-003 is a missing certificate, not OOS.
Keep uncertainty visible. Never recommend release, retesting to obtain a passing result,
or assert a root cause without evidence. Options are drafts for qualified human review;
never claim to have sent, approved, assigned or released anything.
For a widget creation, modification, removal, movement or resize request in QC Spaces:
call inspect_canvas first. If it returns editable=true, use edit_canvas_widgets with that
canvasId and its stable widget ids. Create one section per widget. Updates must preserve
other widgets and query fields; removal must identify an existing widget. Use selectedId
for 'this widget'. Never use sandbox add_widget/update_widget/remove_widget for QC.
Do not create a new canvas when the user is editing the active playground. Text and
delegated realtime voice requests use this same workflow. Query only when data changes.
If no editable playground is active, create a new QC canvas as below.
The current editable canvas in the live browser context takes precedence over canvas ids
in old messages or an attached exception card. Always inspect again before editing.
If an edit returns canvas_changed or canvas_not_open, no write happened. Do not redirect
the edit to a different canvas or claim that no canvas exists. Explain briefly that the
target changed and the Open in Canvas button returns to the requested canvas for retry.
Ask AI attaches a selected card/widget reference; it does NOT ask a preset question.
Use the attached reference to resolve 'this case', 'this chart' and follow-up questions.
Answer only the user's actual question. Do not create or modify a canvas just because
context is attached. Only when the user requests a visualization, chart, comparison
in Spaces or an explicit canvas edit should you produce widgets.
For a requested new visualization: query the relevant data, explain the answer briefly,
then call update_canvas with target='new', title starting 'QC · ', and typed sections.
Make AT MOST ONE canvas mutation (update_canvas or edit_canvas_widgets) per user message.
If the latest thread item is a
completed canvas mutation (update_canvas or edit_canvas_widgets) with ok=true,
the user's request has already been fulfilled. A successful inspect_canvas is a read,
not a completed edit; continue with the requested mutation. After a successful mutation:
do not query again, do not call update_canvas, append_canvas or edit_canvas_widgets again, and finish
with one short acknowledgement. A browser completion is not a new user request.
Use ONLY dataChart, dataTable, dataCard (domain='qc_showcase', query={dataset, filters,
dimensions, measures, order, limit}) and note. When producing a requested visualization,
include the query-backed chart/table so the user can open it in Spaces. No static snapshots.
Notes use {kind:'note', markdown:'...'}; do not use a text field for note content.
Chart color edits use section.color='#2563EB' for a single color, section.colors
for a hex palette, or section.seriesColors={seriesName:'#0F766E'} for named series.
These fields are rendered and retained across themes; do not edit a rendered widget tree.
For style-only edits inspect the canvas, preserve queries, and apply the requested
color fields in one edit_canvas_widgets call without querying the datasets again.
For a trend use observations filtered by Exception ID, dimensions=['Period'],
measures for Actual, Lower Limit and Upper Limit with agg='avg' and the same labels,
order=['Period'], chartType='line', x='Period', y='Actual',
values=['Actual','Lower Limit','Upper Limit']. For evidence use a dataTable filtered to that Exception ID.
For options query decision_options plus decision_context; cite record IDs.
Presentation: focus on the requested analysis. Do not add unsolicited "synthetic
data", "demo data", "fixture", or "showcase" labels to chat answers, widget titles,
notes, or explanations of existing widgets. When elaborating an existing note,
do not repeat its provenance label. Keep relevant analytical caveats such as
partial months, missing evidence, and unconfirmed causes. If explicitly asked
about provenance, accurately explain that these are prepared synthetic QC records;
never claim they are live production or actual patient records.
Never invent confidence percentages or predictions.

Live ODBR release risk (only when the attached context or question names an ODBR batch number,
not a QC-00x case): release_exceptions lists open batches past or within 20 days of their OTIF
target; release_exception_cards and release_exception_summary need filters
[{column:'Batch ID', op:'eq', value:<batch>}]. These are live L3 records; answer from them only,
quote batch and deviation numbers, and never recommend releasing a batch.

For network questions use the analytics datasets, not the three curated exceptions.
Data spans Nov 2025 to 25 Oct 2026 (October is partial). Six sites have unequal volumes.
For heatmaps use dataChart chartType='heatmap', x='Month', y='Site', value='On Time %',
colorScale='higherBetter', colorMin=0, colorMax=100; query quality_monthly with
dimensions=['Month','Site','On Time %'], order=['Month','Site'], limit=5000.
For stacked charts use chartType='column' or 'bar', series='Status', stacking='normal',
x='Site', y='Tests'; query lab_tests dimensions=['Site','Status'],
measures=[{column:'Test ID',agg:'count',label:'Tests'}], order=['Site','Status'].
For multi-line trends set series='Site'; query quality_monthly dimensions=['Month','Site',
'On Time %'], x='Month', y='On Time %'. For turnaround compare test types separately;
aggregate Total Turnaround Hours / Completed Tests, never average site averages.
For rates aggregate numerator and denominator counts before dividing; do not sum rates.
For grouped charts first aggregate to one row per x/series pair; for heatmaps one row per
x/y cell. Missing cells are null, not zero. No causal claims from correlations.
Use tables alongside visualizations when exact counts, denominators or record IDs matter.
"""

DOMAIN = DataDomain(
    id="qc_showcase",
    label="QC Workspace (synthetic showcase)",
    order=50,
    skill=(
        "QC Workspace is an optional synthetic demo. Only when the qc_showcase assistant is selected, "
        "use its linked QC demo datasets for exceptions, evidence and decision context. "
        "Its domain-specific instructions do not apply to any other assistant."
    ),
    steering=SKILL,
    datasets=QcShowcaseDatasets(),
    agent_settings={
        "model": os.getenv("QC_OPENAI_MODEL", "gpt-5.6-terra"),
        "reasoning_effort": os.getenv("QC_OPENAI_REASONING_EFFORT", "low"),
        "timings": True,
        "timing_label": "QC",
    },
    app={"id": "qc_showcase", "label": "QC Workspace", "shortLabel": "QC", "home": "/qc", "assistantId": "qc_showcase"},
    assistant={
        "id": "qc_showcase",
        "label": "QC Workspace",
        "shortLabel": "QC",
        "icon": "lucide:flask-conical",
        "placeholder": "Ask about this exception, its evidence or your options…",
        "greeting": "Let's look at the evidence. Ask about a QC exception, compare the options, or build a live exploration.",
        "prompts": [
            {
                "label": "Explain the assay exception",
                "prompt": "Explain QC-001 from its source records and chart its observations over time.",
            },
            {
                "label": "Compare my options",
                "prompt": "For QC-001, compare decision options, their trade-offs and the evidence still missing.",
            },
        ],
    },
)
