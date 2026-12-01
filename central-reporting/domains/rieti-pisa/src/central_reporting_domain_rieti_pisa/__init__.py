"""Data Office Rieti/Pisa sample domain — Process Automation Monitoring.

Mirrors the takOS Data Office Rieti/Pisa page: the PptG and FracV process data sheets
and their I-MR control charts with limits per process change, over deterministic
synthetic data ported value for value from takOS (``mock_data``). It stands up with no
database, credential or network, so the walkthrough is repeatable.
"""

from central_reporting_agent.framework import DataDomain
from central_reporting_domain_rieti_pisa.datasets import DOMAIN_ID, RietiPisaDatasets
from central_reporting_domain_rieti_pisa.skill import SKILL_CONTENT

_STEERING = (
    "The user selected the Data Office Rieti/Pisa assistant: answer from the rieti_pisa sample "
    "datasets (control_chart_points, control_chart_stage_summary, process_changes, "
    "control_chart_parameters, process_lots_pptg, process_lots_fracv, process_columns) and nothing "
    "else — never the metric warehouse, the PO adherence data or the GSQ demos. Do not call "
    "discover_metrics and do not use trend/kpi/gauge/sparkline/metrics/entities/heatmap/forecast/"
    "compare/multiTrend/dbx*/bridge* section kinds — those read other datasets. When the user is on "
    "/rieti-pisa, call inspect_workspace first: it returns the product, parameter, limit mode, tiles, "
    "flagged lots and insights exactly as shown. To look a value up call "
    "query_domain_dataset(domain='rieti_pisa', dataset=...) and always filter by Product ('pptg' or "
    "'fracv'); for control charts also filter by Parameter Key. Never say a value is unavailable "
    "before querying. To DISPLAY data use update_canvas/append_canvas sections of kind dataTable, "
    'dataChart or dataCard, each carrying "domain": "rieti_pisa" and a query object, e.g. '
    "{kind: 'dataTable', domain: 'rieti_pisa', query: {dataset: 'control_chart_points', filters: "
    "[{column: 'Product', op: 'eq', value: 'pptg'}, {column: 'Out Of Control', op: 'eq', value: "
    "'Yes'}]}}. This domain has no MCP server and no SQL path. Name lots, the test each breaks and "
    "the process change it falls in; quote limits with their unit. The control charts are generated "
    "sample data. The process sheets (process_lots_pptg, process_lots_fracv, process_lots_atd) are "
    "live DEV data only when a result's meta has demo=false; ATD has no sample, so it is empty when "
    "not connected. Say which one you are quoting if asked, and draw no release or compliance "
    "conclusions from either."
)

_ASSISTANT = {
    "id": DOMAIN_ID,
    "label": "Data Office Rieti/Pisa",
    "shortLabel": "Rieti/Pisa",
    "icon": "lucide:activity",
    "placeholder": "Ask about PptG and FracV lots, control charts, process changes…",
    "greeting": (
        "Data Office Rieti/Pisa — ask about the PptG and Fraction V control charts: out-of-control "
        "lots, what changed after a process change, or where variation is highest. All figures are "
        "generated sample data, the same as in takOS."
    ),
    "prompts": [
        {
            "label": "Which lots are out of control?",
            "prompt": (
                "For PptG, list every lot that breaks a control-chart test, across all three "
                "parameters, with the value, the test it breaks and the process change it falls in. "
                "Worst first."
            ),
            "icon": "lucide:siren",
        },
        {
            "label": "What changed after the cassette change?",
            "prompt": (
                "Compare the cassette change stage with the cleaning improvement stage for each PptG "
                "parameter: mean, sigma and control limits, and tell me whether the process moved."
            ),
            "icon": "lucide:git-compare",
        },
        {
            "label": "Where is variation highest?",
            "prompt": (
                "For Fraction V, which process-change stage has the highest sigma for each parameter, "
                "and how does it compare with the most stable stage?"
            ),
            "icon": "lucide:activity",
        },
        {
            "label": "Explain this chart",
            "prompt": (
                "Explain the control chart I am looking at: the current limits, which lots are flagged "
                "and why, and anything I should check next."
            ),
            "icon": "lucide:line-chart",
        },
    ],
}

DOMAIN = DataDomain(
    id=DOMAIN_ID,
    label="Data Office Rieti/Pisa (process automation sample)",
    order=50,
    skill=SKILL_CONTENT,
    steering=_STEERING,
    assistant=_ASSISTANT,
    app={
        "id": DOMAIN_ID,
        "label": "Data Office Rieti/Pisa",
        "shortLabel": "RP",
        "home": "/rieti-pisa",
        "assistantId": DOMAIN_ID,
    },
    datasets=RietiPisaDatasets(),
)
