"""PO / Order Adherence domain — purchase-order milestone adherence.

Deliveries, QA usage decisions, batches and lateness over the ``po_adh``
schema, served by the Order Adherence MCP and by the curated adherence packs.
The packs and the canvas section kinds move here as those capabilities are
generalized; this package currently owns the agent-facing half.
"""

from central_reporting_agent.framework import DataDomain, McpEndpoint
from central_reporting_domain_po_adh.datasets import PoAdherenceDatasets
from central_reporting_domain_po_adh.skill import SKILL_CONTENT

_STEERING = (
    "The user selected the Order Adherence assistant: questions are about the PO Adherence "
    "data (schema po_adh). For what is on the page, call inspect_workspace and read "
    "adherenceContext (view, filters, cards, charts); the canvas is a separate panel and "
    "its state is irrelevant to the page. All lateness/on-time figures come from the curated packs "
    "(po_adh_measure_pack or query_adherence_pack), never from your own aggregate. "
    "The homepage cards map to packs, so a question about a card figure is a drill-down "
    "you can answer live: Urgent markets = fg_urgent_markets_summary, explained and broken "
    "down by fg_urgent_markets_breakdown (summary equals the card; by_brand, by_market, "
    "materials; optional brand); Avg days late delivery = md_primary_avg_days_late_breakdown "
    "and QA release = ud_primary_avg_days_late_breakdown (weighted average of value by n, "
    "months_back=12 for the page default); the PRED Signals view = pred_signals; "
    "SDN/watchlist (SDN/WL) gap questions = pred_signals_sdn_gaps, one row per urgent "
    "material number and market without an SDN/WL link (bind canvas tables to it, never "
    "to pred_signals, whose rows are nested); weekly SDN/WL coverage questions (SDNs created "
    "per week, cumulative SDN coverage trend) = pred_signals_sdn_weekly with date_start/date_end "
    "(YYYY-MM-DD; default the trailing 26 weeks), one flat row per ISO week — bind canvas charts "
    "to it with week_start on the x axis. For a "
    "drill-down, state the formula in one or two sentences, give the headline numbers, and "
    "show at most 10 rows as an inline markdown table; offer the full list on the canvas "
    "only if it is longer. Figures are live, so they can differ slightly from a screenshot "
    "taken earlier; say so if the user quotes a different number."
)


_ASSISTANT = {
    "id": "po_adherence",
    "label": "Order Adherence",
    "shortLabel": "Adherence",
    "icon": "lucide:package-check",
    "placeholder": "Ask about deliveries, QA releases, batches, days late…",
    "greeting": (
        "Order Adherence assistant — ask about the ingested PO adherence report: "
        "deliveries, QA releases, batches, and days late."
    ),
    "prompts": [
        {
            "label": "Avg days late (release)",
            "prompt": (
                "From the ingested PO Adherence data, add a card on the canvas showing the average "
                "days late in workdays for QA usage decisions, and interpret the number briefly."
            ),
            "icon": "lucide:clock",
        },
        {
            "label": "Worst late deliveries",
            "prompt": (
                "From the ingested PO Adherence data, show the top 15 batches by workdays late for "
                "material deliveries as a table with batch and PO numbers."
            ),
            "icon": "lucide:alert-triangle",
        },
        {
            "label": "Release vs delivery lateness",
            "prompt": (
                "From the ingested PO Adherence data, compare the average workdays late for QA "
                "usage decisions versus material deliveries, and explain what the difference means."
            ),
            "icon": "lucide:git-compare",
        },
        {
            "label": "Days late chart",
            "prompt": (
                "From the ingested PO Adherence data, chart the days late per batch for QA usage "
                "decisions on the canvas, ordered by the worst first, and call out the extremes."
            ),
            "icon": "lucide:bar-chart-3",
        },
        {
            "label": "What data is available?",
            "prompt": (
                "Describe the ingested PO Adherence dataset: which milestones it tracks, what date "
                "columns it carries, and what kinds of questions I can ask against it."
            ),
            "icon": "lucide:database",
        },
    ],
}

DOMAIN = DataDomain(
    id="po_adh",
    label="PO Adherence (po_adh schema)",
    order=20,
    mcp=McpEndpoint(
        server_name="order-adherence-mcp",
        default_url="http://127.0.0.1:8002/mcp",
        url_env=("MCP_PO_ADH_URL",),
        server_ref="central_reporting_mcp.po_adherence_server:mcp",
    ),
    skill=SKILL_CONTENT,
    steering=_STEERING,
    assistant=_ASSISTANT,
    # The frontend app id stays ``po_adherence`` (its routes and stored
    # preference) while the domain id remains ``po_adh``.
    app={"id": "po_adherence", "label": "Order Adherence", "shortLabel": "OA", "home": "/adherence"},
    datasets=PoAdherenceDatasets(),
)
