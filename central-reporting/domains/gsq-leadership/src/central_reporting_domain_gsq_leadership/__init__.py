"""GSQ Leadership demo domain — the executive portfolio view.

A self-contained demo surface for a GSQ leadership audience: portfolio health,
value creation, risk, milestone slippage and the reporting estate, over
deterministic synthetic data (``mock_data``). It stands up with no database,
no credential and no network, so the executive walkthrough is repeatable.

The schema is lifted from the real ``Portfolio Dashboard`` semantic model
(``SPOT-AGORA``) so the demo shows the consumption layer we would
reverse-engineer from existing report semantics — the values are invented, the
shape is not.
"""

from central_reporting_agent.framework import DataDomain
from central_reporting_domain_gsq_leadership.datasets import GsqLeadershipDatasets
from central_reporting_domain_gsq_leadership.skill import SKILL_CONTENT

_STEERING = (
    "The user selected the GSQ Leadership assistant: answer from the gsq_leadership demo "
    "datasets (site_scorecard, projects, value_creation, value_creation_history, risks_issues, milestones, "
    "reporting_estate) and nothing else — never the metric warehouse or the PO adherence "
    "data. Use the canvas as context for follow-ups ('these', 'that table', 'the third one') "
    "— that is correct — but never as a limit on what exists: if a figure is not on screen, "
    "query for it. Never say a value is 'not available in the current canvas data context' "
    "and never ask the user to load or provide data. Never "
    "the metric warehouse either: do not call discover_metrics and do not "
    "use trend/kpi/gauge/sparkline/metrics/entities/heatmap/forecast/compare/multiTrend/"
    "dbx*/bridge* section kinds — those read other datasets entirely. A warehouse metric "
    "like CORE OPERATING PROFIT says nothing about this demo's site status; never offer one "
    "as the reason a site is off track. 'Why is <site> off track' = site_scorecard Status "
    "Driver, then attainment_trend, then value_creation, then projects/risks_issues. "
    "To look a value up call query_domain_dataset(domain='gsq_leadership', dataset=...), "
    "which returns the rows to you as text — always do that before saying anything is "
    "unavailable. To DISPLAY data use update_canvas/append_canvas sections of kind dataTable, "
    'dataChart or dataCard, each carrying "domain": "gsq_leadership" and a query '
    "object, e.g. {kind: 'dataTable', domain: 'gsq_leadership', query: {dataset: "
    "'site_scorecard', order: ['Attainment %']}}. This domain has no MCP server and no SQL "
    "path — those three section kinds are the only way to read it, and they work, so never "
    "report the data as unavailable without using them. The audience is a GSQ leadership team member who already knows the KPIs, so "
    "lead with the answer and name specific sites, projects, owners and numbers. Start "
    "from site_scorecard for any 'how are we doing' question and quote its Status Driver "
    "when explaining a colour. Only sum value-creation values where Value Creation Unit "
    "is 'USD m'. This is synthetic demo data — say so if asked, and never imply it is live."
)


_ASSISTANT = {
    "id": "gsq_leadership",
    "label": "GSQ Leadership",
    "shortLabel": "Leadership",
    "icon": "lucide:presentation",
    "placeholder": "Ask about portfolio health, value creation, risks, sites…",
    "greeting": (
        "GSQ Leadership demo — ask about portfolio health, value creation against target, "
        "risks that need a decision, or how a specific site is doing. All figures here are "
        "synthetic demo data."
    ),
    "prompts": [
        {
            "label": "How are we doing?",
            "prompt": (
                "Give me the portfolio position across all sites, worst first: value attainment "
                "against target, how many projects are off track, and the reason each site has "
                "the status it has. Then tell me the two that need me and why."
            ),
            "icon": "lucide:gauge",
        },
        {
            "label": "Better or worse?",
            "prompt": (
                "Chart value attainment over the last twelve months for the sites that are off "
                "track, and tell me when the decline actually started and whether it is still "
                "getting worse."
            ),
            "icon": "lucide:trending-down",
        },
        {
            "label": "Is this a new problem?",
            "prompt": (
                "For the sites that are off track, show target versus actual value creation for "
                "each of the last four fiscal years, and tell me whether this is a new miss or a "
                "pattern we have been living with."
            ),
            "icon": "lucide:history",
        },
        {
            "label": "Will we make the year?",
            "prompt": (
                "Based on where value attainment is now and how it has moved over the last twelve "
                "months, which sites will land short of target this operating year, and by roughly "
                "how much in USD m?"
            ),
            "icon": "lucide:target",
        },
        {
            "label": "What needs my decision?",
            "prompt": (
                "Show the open risks with high or critical impact that are past their due date, "
                "with the owner and owning function, worst first. Tell me which three I should "
                "raise this week and with whom."
            ),
            "icon": "lucide:alert-triangle",
        },
        {
            "label": "Prepare me for a site visit",
            "prompt": (
                "I am visiting Grange Castle. Prepare me: the site's status and why, its "
                "off-track projects, and any milestone slipping more than 30 days."
            ),
            "icon": "lucide:plane",
        },
        {
            "label": "Brief for the leadership meeting",
            "prompt": (
                "Write me a short readout for the GSQ leadership meeting: where the portfolio "
                "stands, the two sites that need a decision, what I am asking the team for, and "
                "the one number I should open with. Keep it to what I can say in two minutes."
            ),
            "icon": "lucide:presentation",
        },
        {
            "label": "What is the estate costing us?",
            "prompt": (
                "Show reports, active usage and estimated annual cost by site, and tell me where "
                "the biggest gap between what we pay for and what people actually use is."
            ),
            "icon": "lucide:database",
        },
    ],
}

DOMAIN = DataDomain(
    id="gsq_leadership",
    label="GSQ Leadership (executive portfolio demo)",
    order=30,
    skill=SKILL_CONTENT,
    steering=_STEERING,
    assistant=_ASSISTANT,
    app={
        "id": "gsq_leadership",
        "label": "GSQ Leadership",
        "shortLabel": "LD",
        "home": "/leadership",
        "assistantId": "gsq_leadership",
    },
    datasets=GsqLeadershipDatasets(),
)
