"""Built-in domain knowledge, auto-attached to a Source Bridge session the
moment its PBIX looks like it belongs to a known recurring report family.

Context docs (see ``context_docs.py``) already let a human attach tribal
knowledge (a spreadsheet, a README) that explains a column with no DAX/M
equivalent — the gap is that nothing offers it automatically, so the same
"Days Late"/"On Time" style measures get manually re-explained, and manually
re-patched after every fresh BYOP retrace of the same report family. This
module closes that gap: it fingerprints the parsed report against a small set
of curated domain packs, and — on a match — attaches the pack's markdown as a
context *note* (``sessions.create_context_note``), going through the exact
same ``list_context_docs``/``read_context_doc`` tool path already used for a
human-uploaded document, with zero changes needed to prompt-building code.

A pack is a lead, never a shortcut around verification — every pack's content
below explicitly tells the agent to confirm against real sample rows, the
same discipline ``orchestrator.start_session``'s own prompt already demands.
Getting this wrong (attaching stale or incorrect domain knowledge) is worse
than attaching nothing, so keep pack content narrow and, where a past
heuristic was checked against real data and found unreliable, say so plainly
instead of re-encoding it as fact.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from central_reporting_agent.app_config import ROOT
from central_reporting_agent.bridge import context_docs, sessions
from central_reporting_agent.bridge.pbix.layout_parser import ParsedLayout
from central_reporting_agent.bridge.pbix.parser import ParsedReport

LOGGER = logging.getLogger(__name__)

_MIN_SIGNAL_MATCHES = 2

# Standing context library: drop a source-of-truth document (the client's
# Excel extract, a logic spec, ...) into context_library/<pack_id>/ and every
# future session that matches that pack gets its extracted text attached as
# context automatically — the "attach this workbook every time" ask, without
# a human re-uploading it per session. Deliberately pack-scoped: a PO
# adherence workbook has no business inside an unrelated report's trace.
CONTEXT_LIBRARY_ROOT = ROOT / "context_library"


@dataclass(frozen=True)
class DomainPack:
    id: str
    marker: str
    signal_terms: frozenset[str]
    content: str


_PO_ADHERENCE_CONTENT = """<!-- domain-pack:po_adherence:v3 -->
## Domain notes: PO / Order Adherence reporting (verified crosswalk)

This report's vocabulary ("Days Late", "On Time", "Usage Decision", "PO
Adherence", "Material Delivered", "Safety Stock", "Weeks of Coverage") matches
a known recurring report family at this org, tracking whether purchase-order
batches hit their delivery/release milestones on schedule. The crosswalk
below was verified against real warehouse batches AND the report family's own
DAX/Power Query definitions — treat it as a strong lead: confirm each item
against one real sample row (fast), then record it with
`confirm_measure_sql`/`confirm_column_binding`/`confirm_lookup_binding`.
**Do not decline these measures as "too complex"** — each one listed here has
a known simple-aggregate translation.

**Source tables** (schema commonly named `po_adh`):
- Event/milestone table `txn_event_dtl_glbl` — one row per
  `(batch_num, po_num, event_nm)`. `event_nm` values: `po_issued`,
  `po_confirmation`, `material_delivered`, `qa_inspection_start`,
  `qa_usage_decision`, `material_shipped`, `lims_inspection_start/_end`,
  `packaging_start/_end`, `release_dt`. Each row: `event_actual_dt` (null
  until it happens) and `event_theor_dt` (expected date; for pending events
  it is rolled forward, so it's never in the past). `po_req_orig_dlvr_dt` /
  `po_req_upd_dlvr_dt` (original/updated requested delivery date) ride on
  every event row of the PO line.
- PO/plant/lane table `ref_po_dtl_glbl` —
  `plant_id`/`plant_nm`/`plant_rnk` per `(po_num, batch_num)`. Lane order:
  `plant_rnk = 1` is the ORIGIN/manufacturing lane (MFCT/CMO sites); the
  highest rank is the final LOC warehouse. A report attributing batches to a
  plant almost always means the **rank-1 lane** (join
  `ON p.po_num = e.po_num AND p.batch_num = e.batch_num AND p.plant_rnk = 1`).
- Batch master `ref_batch_dtl_glbl` — `glbl_brand_nm` (Brand), `mat_id`
  (Material Number), `mat_desc` (Material Description), `batch_stg_cd`
  (Stage: 'S' = Finished Goods, 'B' = Bulk), `batch_ext_flg`
  ('Internal'/'External' supply). Join on `batch_num`
  (`confirm_lookup_binding`/`lookup_value`).
- Weekly coverage `ref_woc_dtl_glbl` — `wk_of_cvrg_val` (Weeks of Coverage),
  `pln_sfty_stck_wk_val` (planned safety stock weeks).

**Verified label → SQL crosswalk** (all verified against real batches):
- "Requested delivery date" / "Req Del Date" → `po_req_orig_dlvr_dt`.
- "Actual delivered date" → `MAX(event_actual_dt) FILTER (WHERE event_nm =
  'material_delivered')`.
- Delivery "Days Late" (CALENDAR days — the client's verified logic
  supersedes the source report's own workday column) →
  `MAX(event_actual_dt - po_req_orig_dlvr_dt) FILTER (WHERE event_nm =
  'material_delivered')`. Full logic (per-batch measuring leg, N/A rule,
  orig/upd basis) lives in the curated adherence packs — prefer them.
- "Usage Decision Start Date" → `MAX(event_actual_dt) FILTER (WHERE event_nm
  = 'qa_inspection_start')` (inspection start opens the UD window — NOT the
  material-delivered date, even though the two often coincide).
- "Usage Decision Expected End Date" → `MAX(event_theor_dt) FILTER (WHERE
  event_nm = 'qa_usage_decision')`.
- "QA Usage Decision Actual Date" → `MAX(event_actual_dt) FILTER (WHERE
  event_nm = 'qa_usage_decision')`.
- UD/release "Days Late" (workdays) → `MAX(workdays_between(event_theor_dt,
  event_actual_dt)) FILTER (WHERE event_nm = 'qa_usage_decision')`. Confirmed
  against the client's own source workbook: "Days Late Power BI" is the
  WORKDAY count expected→actual (a sibling calendar-day "Days Late" column
  also exists there); "Target Days" = expected end − UD start in calendar
  days; "Actual Days Power BI" = workdays UD start→actual.
- "Stage" → this report family labels it 'Drug Product'/'Bulk' (source:
  material master), nearest warehouse column `ref_batch_dtl_glbl.batch_stg_cd`
  ('S'/'B').
- Upstream lineage (per the source workbook's own header row): Brand/Stage/
  Plant/Material come from `gms_us_hub.ref_materialmstr_*`, batch + requested
  delivery date from `corp_us_hub.txn_purchasingscheduleline_*`, UD dates
  from `corp_us_hub.txn_qmusagedecision_*` — po_adh is the curated downstream
  of these.
- "Batch number" → `batch_num` (plain column). "PO Number" → `po_num`.
- "Brand" / "Material Number" / "Material Description" →
  `lookup_value(batch_num, 'po_adh', 'ref_batch_dtl_glbl', 'batch_num',
  'glbl_brand_nm' / 'mat_id' / 'mat_desc')`.
- "Plant Name" / "Plant ID" / "Manufacturing Site" → the rank-1 lane's
  `plant_nm`/`plant_id` on `ref_po_dtl_glbl` (lookup join via `po_num` or
  `batch_num`).
- "Month Year" — the delivery page buckets by month of the REQUESTED date
  (`po_req_orig_dlvr_dt`); the usage-decision page buckets by month of the
  EXPECTED END (`qa_usage_decision`'s `event_theor_dt`); "Actual Release
  Month Year" buckets by the UD actual date.
- "Status" → 'Complete' when the milestone's `event_actual_dt` is present,
  'Pending' when null. This family's count measures default to
  Status = Complete unless a slicer says otherwise.
- Composite report keys: "Batch PO Delivery Key" =
  `(batch_num, po_num, requested date)`; "UD Unique Key" =
  `(batch_num, plant_id, expected end)`. When a single column must stand in
  for one of these, `batch_num` is the standard reduction.
- "Weeks of Coverage" / "WOC" → `wk_of_cvrg_val`. "Safety Stock" / "PSS" →
  `pln_sfty_stck_wk_val` / a safety-stock-level date column.

**Verified WHOLE-MEASURE translations (pre-checked against the client's own
source workbook — after confirming ONE real sample value, record these with
`confirm_measure_sql`, do NOT route them to human review):**
- DAX `MAXX('On Time', IFERROR(VALUE([Days Late Power BI]), BLANK()))` (any
  "Days Late Measure" naming/version) →
  `MAX(event_actual_dt - po_req_orig_dlvr_dt) FILTER (WHERE
  event_nm = 'material_delivered')` — CALENDAR days: the client's verified
  logic supersedes the report's own workday column, so the SQL value may
  legitimately differ from the report's precomputed sample.
- DAX `ROUND(AVERAGE('On Time'[Days Late Power BI]), 0)` ("Avg Days Late
  Per Batch") → `AVG(event_actual_dt - po_req_orig_dlvr_dt)
  FILTER (WHERE event_nm = 'material_delivered')` — WITHOUT the ROUND,
  calendar days as above.
- DAX `CALCULATE(DISTINCTCOUNT(UD[Batch number]), NOT ISBLANK(UD[QA Usage
  Decision Actual Date]))` ("Released Batches") →
  `COUNT(DISTINCT batch_num) FILTER (WHERE event_nm = 'qa_usage_decision'
  AND event_actual_dt IS NOT NULL)`. The `AND event_actual_dt IS NOT NULL`
  is MANDATORY — it is the DAX's NOT ISBLANK (completed-only). Omitting it
  counts every batch that merely HAS a usage-decision milestone row,
  overcounting by the whole Pending population.
- Same pattern for delivered counts: "Delivered/Received Batches" →
  `COUNT(DISTINCT batch_num) FILTER (WHERE event_nm = 'material_delivered'
  AND event_actual_dt IS NOT NULL)`.

**DAX → SQL translation rules for this family (apply silently):**
- `NOT ISBLANK(<actual date column>)`, or any Status = "Complete" scoping →
  append `AND <mapped column> IS NOT NULL` inside the FILTER. Multi-condition
  FILTERs (equality + IS NOT NULL) are supported by the validator.
- `IFERROR(VALUE(x), BLANK())` is text→number coercion only — no SQL
  counterpart needed; the BLANK rows are NULL rows and SQL aggregates skip
  NULLs exactly like DAX AVERAGE/MAXX skip BLANKs.
- `ROUND(x, 0)` on a card/measure → DROP it. This platform deliberately
  shows real 2-decimal values (whole-day rounding once made a real card
  read "0" while the chart showed variation).
- `SELECTEDVALUE(<month/period column>)` and `IF(ISBLANK(_MonthInContext),
  BLANK(), ...)` guards are the VISUAL's group-by context — the widget's own
  group-by supplies that; never translate them into the FILTER.

**`po_actl_flg` polarity (verified against real data — the intuitive reading
is WRONG):** `po_actl_flg = true` marks a **dummy/synthetic PO** the ETL
generated (dummy `po_num` range 5,000,000,000–6,000,000,000) — NOT a real
SAP PO. Every synthetic-flagged `material_delivered` row has NULL dates, so
**never filter a days-late/on-time measure by `po_actl_flg`** — the FILTER
would exclude every row with a real date and the widget silently shows
nothing.

**Do NOT use a numeric `po_num` magnitude cutoff to exclude synthetic/
stock-transfer-order rows** (e.g. "po_num > 1,000,000,000"): real and
synthetic POs occupy overlapping, non-contiguous ranges that vary by
plant/lane; no threshold reliably separates them. If an exclusion is
genuinely needed, propose it for human review via `propose_measure_sql`
with the caveat stated, rather than encoding a guessed numeric filter.
"""

_PACKS: tuple[DomainPack, ...] = (
    DomainPack(
        id="po_adherence",
        marker="<!-- domain-pack:po_adherence:v3 -->",
        signal_terms=frozenset(
            {
                "days late",
                "on time",
                "usage decision",
                "po adherence",
                "order adherence",
                "material delivered",
                "requested delivery",
                "actual delivered",
                "batch po",
                "safety stock",
                "weeks of coverage",
                "stock transfer order",
                "qa usage decision",
            }
        ),
        content=_PO_ADHERENCE_CONTENT,
    ),
)


def _report_haystack(report: ParsedReport, layout: ParsedLayout | None) -> str:
    parts: list[str] = []
    for table in report.tables:
        parts.append(table.name)
        parts.extend(column.name for column in table.columns)
    for measure in report.measures:
        parts.append(measure.name)
        parts.append(measure.expression)
    if layout is not None:
        for page in layout.pages:
            parts.append(page.display_name)
            for visual in page.visuals:
                if visual.title:
                    parts.append(visual.title)
                parts.extend(binding.display_name for binding in visual.bindings)
    return " \n ".join(parts).lower()


def _matches(pack: DomainPack, haystack: str) -> bool:
    hits = sum(1 for term in pack.signal_terms if term in haystack)
    return hits >= _MIN_SIGNAL_MATCHES


def matching_pack_ids(report: ParsedReport, layout: ParsedLayout | None) -> list[str]:
    """Which domain packs this report matches — same fingerprint used by
    inject_matching_packs, exposed for callers that need the match WITHOUT
    the attach side effect (e.g. the crosswalk pre-seed fast path)."""
    haystack = _report_haystack(report, layout)
    return [pack.id for pack in _PACKS if _matches(pack, haystack)]


def _library_documents(pack_id: str) -> list[tuple[str, str]]:
    """(marker, note text) for every extractable file in this pack's library
    folder. Extraction failures are logged and skipped — a corrupt library
    file must never block a trace."""
    folder = CONTEXT_LIBRARY_ROOT / pack_id
    if not folder.is_dir():
        return []
    notes: list[tuple[str, str]] = []
    for path in sorted(p for p in folder.iterdir() if p.is_file() and not p.name.startswith(".")):
        marker = f"<!-- domain-pack-library:{pack_id}:{path.name} -->"
        try:
            text = context_docs.extract_text(path, path.suffix.lstrip(".").lower())
        except Exception as error:  # noqa: BLE001 — library docs are best-effort context
            LOGGER.warning("context library extraction failed for %s: %s", path, error)
            continue
        if not (text or "").strip():
            continue
        notes.append(
            (
                marker,
                f"{marker}\n## Standing reference document: {path.name} "
                f"(auto-attached for the {pack_id} report family)\n\n{text}",
            )
        )
    return notes


async def inject_matching_packs(
    *, owner_id: str, session_id: str, report: ParsedReport, layout: ParsedLayout | None
) -> list[str]:
    """Attach every not-yet-attached domain pack whose signals match this
    report — the pack's own markdown plus any standing documents in its
    context-library folder — as context notes. Idempotent across repeated
    calls (e.g. a resumed session): each note's stable marker line is checked
    against existing context docs first, so nothing is attached twice."""
    haystack = _report_haystack(report, layout)
    matching = [pack for pack in _PACKS if _matches(pack, haystack)]
    if not matching:
        return []

    existing_docs = await sessions.list_context_docs(session_id)
    existing_texts = [(doc.get("extracted_text") or "") for doc in existing_docs]

    def attached(marker: str) -> bool:
        return any(text.startswith(marker) for text in existing_texts)

    injected: list[str] = []
    for pack in matching:
        if not attached(pack.marker):
            await sessions.create_context_note(owner_id=owner_id, session_id=session_id, text=pack.content)
            injected.append(pack.id)
        for marker, note in _library_documents(pack.id):
            if attached(marker):
                continue
            await sessions.create_context_note(owner_id=owner_id, session_id=session_id, text=note)
            injected.append(f"{pack.id}:{marker.split(':')[-1].rstrip(' ->')}")
    return injected
