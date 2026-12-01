"""Metric warehouse domain — the platform's first passenger.

KPI definitions and periodic observations (``ref_metric`` / ``txn_metric_dtl``)
behind the metric MCP server, with the canvas sections and note bindings that
read them. The warehouse's REST routes still live in the orchestrator and move
here when the home page is composed from domains.
"""

from central_reporting_agent.framework import DataDomain, McpEndpoint
from central_reporting_domain_metriqhub.bindings import MetricBindings
from central_reporting_domain_metriqhub.canvas import SECTION_KINDS, widget_to_section

_STEERING = (
    "The user selected the MetriqHub assistant: favor the metric-warehouse surface "
    "(metrics, entities, trends, definitions) unless they explicitly reference "
    "ingested report data."
)

_ASSISTANT = {
    "id": "metriqhub",
    "label": "MetriqHub",
    "shortLabel": "Metriq",
    "icon": "lucide:gauge",
    "placeholder": "Ask about metrics, OPUs, sites, brands, definitions…",
    "greeting": "MetriqHub assistant — ask about Metric Warehouse metrics, entities, trends, and definitions.",
    "prompts": [
        {
            "label": "KPI posture",
            "prompt": (
                "Summarize the latest KPI posture. Show which metrics have current actuals, which "
                "have targets, and the largest actual-vs-target gaps by category. Include a metric "
                "heatmap for visual perspective."
            ),
            "icon": "lucide:gauge",
        },
        {
            "label": "Trend any metric",
            "prompt": (
                "Give me a trend for any available metric. Pick a metric with live actuals, explain "
                "why you chose it, and show the OPU, site, brand, range, category, and entity "
                "context behind the chart."
            ),
            "icon": "lucide:line-chart",
        },
        {
            # Dropped automatically when no default metric resolves at runtime.
            "label": "{defaultMetric} trend",
            "prompt": (
                "Show me {defaultMetric} over time. Include the OPU, site, brand, range, category, "
                "entity, and whether the chart is aggregated or filtered."
            ),
            "icon": "lucide:line-chart",
        },
        {
            "label": "List metrics",
            "prompt": "List the available metrics by category, including range codes where available.",
            "icon": "lucide:list",
        },
    ],
}

DOMAIN = DataDomain(
    id="metriqhub",
    label="Metric Warehouse",
    order=10,
    mcp=McpEndpoint(
        server_name="takgen-metric-mcp",
        default_url="http://127.0.0.1:8001/mcp",
        url_env=("MCP_METRIC_URL", "MCP_URL"),
        server_ref="central_reporting_mcp.metric_server:mcp",
    ),
    steering=_STEERING,
    assistant=_ASSISTANT,
    app={"id": "metriqhub", "label": "MetriqHub", "shortLabel": "MH", "home": "/"},
    section_kinds=SECTION_KINDS,
    bindings=MetricBindings(),
    binding_sources=("metric",),
    widget_to_section=widget_to_section,
)
