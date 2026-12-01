"""GSQ Quality demo domain — inspection readiness and the evidence chain.

A second executive surface, aimed at a supply-and-quality audience rather than
a portfolio one. It answers a question no dashboard answers today: for a given
lot, can we produce the complete evidence chain a regulator would ask for, and
how long does it take — when that evidence is spread across MES, TrackWise,
GLIMS, MODA, Maximo, LMS and SAP.

Deterministic synthetic data; no database, credential or network required.
"""

from central_reporting_agent.framework import DataDomain
from central_reporting_domain_gsq_quality.datasets import GsqQualityDatasets
from central_reporting_domain_gsq_quality.skill import SKILL_CONTENT

_STEERING = (
    "The user selected the GSQ Quality assistant: answer only from the gsq_quality demo "
    "datasets (supply_alerts, supply_exposure, right_first_time, inspection_readiness, evidence_chain, lots, deviations, investigations, capa). "
    "Never the metric warehouse, DBX or Source Bridge, and never discover_metrics. "
    "To look a value up call query_domain_dataset(domain='gsq_quality', dataset=...) — always "
    "do that before saying anything is unavailable, and never ask the user to load or provide "
    "data. To display data use update_canvas/append_canvas sections of kind dataTable, "
    "dataChart or dataCard with domain 'gsq_quality'. The audience is a supply-and-quality "
    "executive: never explain what a deviation or CAPA is. Reason with the domain, do not just "
    "report it — a Phase I investigation with no assignable laboratory cause means the result "
    "may be real and escalates to Phase II; Prior Occurrences (24m) of 2+ is a repeat finding; "
    "a failed CAPA effectiveness check means the fix did not hold, and a repeat deviation "
    "alongside a failed check is the worst pattern here and must be called out. Quote the "
    "Status Driver when explaining a site's readiness. This is synthetic demo data."
)


_ASSISTANT = {
    "id": "gsq_quality",
    "label": "GSQ Quality",
    "shortLabel": "Quality",
    "icon": "lucide:shield-check",
    "placeholder": "Ask about lots, evidence, deviations, CAPA, inspection readiness…",
    "greeting": (
        "GSQ — ask whether a lot can be evidenced, what is on hold and why, whether a problem "
        "is recurring, or how ready a site is for inspection."
    ),
    "prompts": [
        {
            "label": "What needs me right now?",
            "prompt": (
                "Show the supply at risk from our own quality holds, most urgent first. For each: "
                "the product and market, how many days of cover are left, how long the lot still "
                "needs before it can release, and the shortfall. Tell me which one I have to "
                "decide on first and by when."
            ),
            "icon": "lucide:siren",
        },
        {
            "label": "Right-first-time — better or worse?",
            "prompt": (
                "Chart right-first-time over the last twelve months for the sites that are "
                "declining, and tell me when the decline started and whether it is still getting "
                "worse. Which site worries you most?"
            ),
            "icon": "lucide:trending-down",
        },
        {
            "label": "Are we inspection ready?",
            "prompt": (
                "Show inspection readiness by site, worst first: evidence completeness, items "
                "missing or expired, repeat deviations, failed CAPA effectiveness checks, and "
                "the reason each site has the status it has. Tell me which two need me."
            ),
            "icon": "lucide:shield-check",
        },
        {
            "label": "Evidence a lot",
            "prompt": (
                "For lot RIE-24-0417, show the full evidence chain a regulator would ask for: "
                "every item, the system it lives in, and whether we can actually produce it. "
                "Name each gap, who owns it, and what it would take to close."
            ),
            "icon": "lucide:file-search",
        },
        {
            "label": "Is this the same problem again?",
            "prompt": (
                "Which deviations are repeat occurrences, and for those, did the CAPA raised "
                "last time pass its effectiveness check? Tell me where a fix has already failed."
            ),
            "icon": "lucide:repeat",
        },
        {
            "label": "What is on hold, and what does it cost us?",
            "prompt": (
                "List the lots not yet released, with the hold reason, days held, days of cover "
                "remaining and batch value. Which of these puts supply at risk first?"
            ),
            "icon": "lucide:pause-octagon",
        },
        {
            "label": "Where does our evidence actually live?",
            "prompt": (
                "Break the evidence chain down by source system and show where the gaps "
                "concentrate. How many systems does one inspection pack touch?"
            ),
            "icon": "lucide:database",
        },
        {
            "label": "Brief me before the inspection",
            "prompt": (
                "Prepare me for an inspection at Rieti: readiness status and why, lots currently "
                "held, any repeat deviations, CAPA effectiveness failures, and every evidence "
                "item we cannot produce. Finish with the three questions I should expect."
            ),
            "icon": "lucide:clipboard-check",
        },
    ],
}

DOMAIN = DataDomain(
    id="gsq_quality",
    label="GSQ Quality (inspection readiness demo)",
    order=40,
    skill=SKILL_CONTENT,
    steering=_STEERING,
    assistant=_ASSISTANT,
    app={
        "id": "gsq_quality",
        "label": "GSQ Quality",
        "shortLabel": "QA",
        "home": "/quality",
        "assistantId": "gsq_quality",
    },
    datasets=GsqQualityDatasets(),
)
