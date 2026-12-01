"""Deterministic mock portfolio data for the GSQ Leadership demo.

DEMO DATA — every figure here is invented. Nothing is read from a Takeda
system. The *shape* is real: table and column names are lifted from the
``Portfolio Dashboard`` Power BI semantic model (source
``powerbi://api.powerbi.com/v1.0/myorg/SPOT-AGORA``), so the demo shows the
consumption layer we would reverse-engineer from existing report semantics
rather than an invented schema.

Seeded, so every run of the demo shows the same numbers and a walkthrough can
be rehearsed.
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from functools import lru_cache
from typing import Any

_SEED = 20260904
_TODAY = date(2026, 9, 4)

# Sites carrying their own ``Local Attributes - <Site>`` table in the real model.
SITES: tuple[tuple[str, str], ...] = (
    ("Neuchatel", "Small Molecules"),
    ("Rieti", "Small Molecules"),
    ("Pisa", "Small Molecules"),
    ("Vienna", "Biologics"),
    ("Los Angeles", "Plasma"),
    ("Singen", "Small Molecules"),
    ("Grange Castle", "Biologics"),
    ("Covington", "Plasma"),
)

# Sites genuinely differ; a flat distribution makes the demo look synthetic and
# gives a leader nothing to react to. Weak sites carry the story.
SITE_PROFILE: dict[str, str] = {
    "Rieti": "strong",
    "Singen": "strong",
    "Vienna": "normal",
    "Covington": "normal",
    "Los Angeles": "normal",
    "Neuchatel": "weak",
    "Pisa": "weak",
    "Grange Castle": "normal",
}
_PROFILE_STATUS_WEIGHTS = {
    "strong": (0.84, 0.14, 0.02),
    "normal": (0.64, 0.26, 0.10),
    "weak": (0.36, 0.34, 0.30),
}
_PROFILE_ATTAIN = {
    "strong": (1.02, 1.16),
    "normal": (0.93, 1.05),
    "weak": (0.72, 0.90),
}

_PROJECT_TYPES = ("Operational Excellence", "Tech Transfer", "CAPEX", "Digital & Technology", "Quality Systems")
_OE_TYPES = ("Zero Loss", "Golden Batch", "Lean Line", "Right First Time", "Cycle Time Reduction")
_THEME_BY_TYPE = {
    "Tech Transfer": ("Site-to-Site Transfer", "Second-Source Qualification", "Scale-Up to 2000L"),
    "CAPEX": ("Fill-Finish Line Upgrade", "Cold Chain Expansion", "Utilities Replacement"),
    "Digital & Technology": ("MES Rollout", "Paperless Batch Record", "Predictive Maintenance"),
    "Quality Systems": ("Veeva eQMS Migration", "Deviation Process Redesign", "Annual Product Review Automation"),
}
_KPI_BY_THEME = {
    "Zero Loss": "Cost of Production Savings",
    "Golden Batch": "Right First Time",
    "Lean Line": "Capacity Released",
    "Right First Time": "Right First Time",
    "Cycle Time Reduction": "Cycle Time Reduction",
    "Site-to-Site Transfer": "Capacity Released",
    "Second-Source Qualification": "Capacity Released",
    "Scale-Up to 2000L": "Capacity Released",
    "Fill-Finish Line Upgrade": "Capacity Released",
    "Cold Chain Expansion": "Cost of Production Savings",
    "Utilities Replacement": "Carbon Impact",
    "MES Rollout": "Cycle Time Reduction",
    "Paperless Batch Record": "Cycle Time Reduction",
    "Predictive Maintenance": "Cost of Production Savings",
    "Veeva eQMS Migration": "Deviation Closure On Time",
    "Deviation Process Redesign": "Deviation Closure On Time",
    "Annual Product Review Automation": "Deviation Closure On Time",
}

_EXECUTION_SCOPE = ("Site", "OpU", "Global")
_AGILE_WAVES = ("Wave 1", "Wave 2", "Wave 3")
_STATUS = ("On Track", "At Risk", "Off Track")
_STATUS_WEIGHTS = (0.62, 0.26, 0.12)

# Deliberately fictional. Real colleagues must never appear as the owner of an
# invented overdue risk or a failing project — least of all in a deck shown to
# them. Each person sits in exactly one function, so ownership reads correctly.
_PEOPLE: tuple[tuple[str, str], ...] = (
    ("M. Aaltonen", "Global Quality"),
    ("R. Okonkwo", "Global Quality"),
    ("S. Bandyopadhyay", "Global Engineering"),
    ("L. Fournier", "Global Engineering"),
    ("D. Hartmann", "Global Supply Chain"),
    ("P. Novotny", "Global Supply Chain"),
    ("C. Ferraro", "MS&T"),
    ("H. Lindqvist", "MS&T"),
    ("N. Sørensen", "PDT DD&T"),
    ("A. Delgado", "Site Operations"),
    ("T. Yamashita", "Site Operations"),
)
_OWNERS = tuple(name for name, _ in _PEOPLE)
_EXECS = ("J. Verhoeven", "K. Ashworth", "M. Rinaldi", "B. Okafor", "E. Solberg")

_FUNCTIONS = ("Global Quality", "Global Engineering", "Global Supply Chain", "MS&T", "PDT DD&T", "Site Operations")
_PRODUCTS = (
    "ENTYVIO",
    "TAKHZYRO",
    "ADYNOVATE",
    "VONVENDI",
    "ALUNBRIG",
    "NINLARO",
    "LIVTENCITY",
    "HYQVIA",
    "GAMMAGARD",
    "FLEXBUMIN",
)
_THERAPEUTIC_AREAS = ("Gastroenterology", "Rare Haematology", "Oncology", "Neuroscience", "Immunology")

_VC_METRICS = (
    ("Cost of Production Savings", "COP reduction delivered in the operating year", "Financial", "USD m"),
    ("Right First Time", "Batches released without deviation, first pass", "Quality", "%"),
    ("Cycle Time Reduction", "End-to-end batch cycle time versus baseline", "Operational", "days"),
    ("Deviation Closure On Time", "Deviations closed within target interval", "Quality", "%"),
    ("Capacity Released", "Additional annual capacity unlocked", "Operational", "kg"),
    ("Carbon Impact", "Annual CO2e avoided", "Planet", "tons"),
)

_RISK_TYPES = ("Resource", "Technical", "Supply", "Regulatory", "Schedule", "Quality")
_PROBABILITY = ("Low", "Medium", "High")
_IMPACT = ("Low", "Medium", "High", "Critical")
_MILESTONE_NAMES = (
    "Charter Approved",
    "Design Freeze",
    "Equipment Qualified",
    "Engineering Batch",
    "Validation Complete",
    "Regulatory Submission",
    "First Commercial Batch",
    "Benefit Realised",
)

_RISK_TEXT: dict[str, tuple[tuple[str, str], ...]] = {
    "Resource": (
        ("Key qualified operators are pulled onto launch support", "Validation slips a quarter"),
        ("The validation lead leaves before qualification completes", "Knowledge transfer adds six weeks"),
        ("Two sites compete for the same MS&T specialists", "One transfer is deprioritised"),
    ),
    "Technical": (
        ("Scale-up yield does not reproduce at 2000L", "Tech transfer restarts at pilot scale"),
        ("The new line cannot hold tolerance at target speed", "Throughput lands below the business case"),
        ("Method transfer fails comparability at the receiving lab", "Release testing stays at the sending site"),
    ),
    "Supply": (
        ("Single-source resin lead time extends beyond 20 weeks", "Engineering batch cannot be scheduled"),
        ("The filter supplier issues a change notification", "Requalification blocks commercial supply"),
        ("Cold chain capacity is short over the peak window", "Shipments are rescheduled into the next quarter"),
    ),
    "Regulatory": (
        ("Veeva migration changes the deviation record structure", "Reporting evidence must be rebuilt"),
        ("The agency requests additional stability data", "Submission moves to the following cycle"),
        ("A variation is required for the second source", "Approval gates the capacity increase"),
    ),
    "Schedule": (
        ("The shutdown window is shortened by maintenance overrun", "Installation moves to the next window"),
        ("Long-lead equipment arrives after the qualification slot", "Commissioning compresses into validation"),
        ("Design freeze slips while scope is still open", "Every downstream milestone moves with it"),
    ),
    "Quality": (
        ("Repeat microbiology excursion in the same clean room", "Batch disposition is put on hold"),
        ("Deviation backlog grows faster than closure capacity", "Right-first-time falls below target"),
        ("A CAPA from the last audit is not effective on check", "The finding is escalated at the next inspection"),
    ),
}

# Keyed to risk type: "pre-submission meeting with the agency" is a sensible
# answer to a Regulatory risk and nonsense against a Supply one. A reader who
# spots one mismatch stops trusting the rest of the table.
_MITIGATIONS_BY_TYPE: dict[str, tuple[str, ...]] = {
    "Resource": (
        "Additional contract resource approved through Q3",
        "Backfill agreed with the receiving site; start date confirmed",
        "Scope reduced to protect the critical path",
    ),
    "Technical": (
        "Dual-running the old process until the new one is proven",
        "Additional engineering runs scheduled before the validation slot",
        "Design review reopened with the technical authority",
    ),
    "Supply": (
        "Second source qualification started in parallel",
        "Buffer stock built ahead of the shutdown window",
        "External capacity secured as a bridge",
    ),
    "Regulatory": (
        "Pre-submission meeting requested with the agency",
        "Variation dossier brought forward to the current cycle",
        "Regulatory strategy reviewed with Global Quality",
    ),
    "Schedule": (
        "Milestone re-baselined with the steering committee",
        "Critical path resequenced to protect the launch date",
        "Escalated to the site leadership team; contingency plan drafted",
    ),
    "Quality": (
        "Escalated to the site leadership team; contingency plan drafted",
        "Additional closure capacity assigned to the deviation backlog",
        "Effectiveness check rescheduled with an independent reviewer",
    ),
}


def _rng() -> random.Random:
    return random.Random(_SEED)


def _iso(value: date) -> str:
    return value.isoformat()


@lru_cache(maxsize=1)
def _build() -> dict[str, tuple[dict[str, Any], ...]]:
    rng = _rng()
    projects: list[dict[str, Any]] = []
    value_creation: list[dict[str, Any]] = []
    risks: list[dict[str, Any]] = []
    milestones: list[dict[str, Any]] = []

    for index in range(1, 61):
        site, opu = SITES[index % len(SITES)]
        profile = SITE_PROFILE.get(site, "normal")
        status = rng.choices(_STATUS, weights=_PROFILE_STATUS_WEIGHTS[profile], k=1)[0]
        ptype = rng.choice(_PROJECT_TYPES)
        project_id = f"SPOT-{4200 + index}"
        product = rng.choice(_PRODUCTS)
        completion = _TODAY + timedelta(days=rng.randint(-120, 480))

        # Sub-indicators agree with the overall status often but not always —
        # that disagreement is what a leader actually asks about.
        def sub() -> str:
            if status == "On Track":
                return rng.choices(_STATUS, weights=(0.86, 0.12, 0.02), k=1)[0]
            if status == "At Risk":
                return rng.choices(_STATUS, weights=(0.34, 0.53, 0.13), k=1)[0]
            return rng.choices(_STATUS, weights=(0.16, 0.34, 0.50), k=1)[0]

        # Name, type and primary KPI have to agree — a project called "Golden
        # Batch" typed "Digital & Technology" is the detail that makes a
        # reader stop trusting the whole page.
        theme = (
            _OE_TYPES[index % len(_OE_TYPES)]
            if ptype == "Operational Excellence"
            else _THEME_BY_TYPE[ptype][index % len(_THEME_BY_TYPE[ptype])]
        )
        projects.append(
            {
                "Project ID": project_id,
                "Project Name": f"{theme} — {site} ({product})",
                "Project Type": ptype,
                "Operational Excellence Project Type": theme if ptype == "Operational Excellence" else None,
                "Site": site,
                "Product OpU": opu,
                "Primary Product": product,
                "Therapeutic Area": _THERAPEUTIC_AREAS[index % len(_THERAPEUTIC_AREAS)],
                "Portfolio Owner": rng.choice(_EXECS),
                "Project Sponsor": rng.choice(_EXECS),
                "Project Manager": rng.choice(_OWNERS),
                "Execution Scope": rng.choice(_EXECUTION_SCOPE),
                "Planned Project Completion Date": _iso(completion),
                "Overall Status": status,
                "Budget Indicator": sub(),
                "Milestone Indicator": sub(),
                "Risk Issue Indicator": sub(),
                "Spend Indicator": sub(),
                "Strategic Rationale": f"Protect supply of {product} while reducing cost of production at {site}.",
                "AGILE Wave": rng.choice(_AGILE_WAVES),
                "Primary KPI": _KPI_BY_THEME.get(theme, "Cost of Production Savings"),
                "Target End State": "Sustained performance held for two consecutive quarters",
                "Is CAPEX Project": ptype == "CAPEX",
                "SPOT ID": project_id,
            }
        )

        # ---- value creation: 1-3 metrics per project
        # COP savings is always present so every site has a comparable
        # financial number; the rest vary.
        chosen = [_VC_METRICS[0], *rng.sample(_VC_METRICS[1:], rng.randint(1, 2))]
        for metric, description, category, unit in chosen:
            target = round(rng.uniform(1.5, 18.0), 1) if unit == "USD m" else round(rng.uniform(40, 99), 1)
            lo, hi = _PROFILE_ATTAIN[profile]
            nudge = {"On Track": 0.04, "At Risk": -0.03, "Off Track": -0.12}[status]
            attain = min(max(rng.uniform(lo, hi) + nudge, 0.35), 1.25)
            actual = round(target * attain, 1)
            vc_status = (
                "Achieved" if actual >= target else ("Partially Achieved" if actual >= target * 0.85 else "Missed")
            )
            value_creation.append(
                {
                    "Project ID": project_id,
                    "Project Name": projects[-1]["Project Name"],
                    "Site": site,
                    "Product OpU": opu,
                    "Value Creation Metric": metric,
                    "Metric Description": description,
                    "Value Creation Metric Category": category,
                    "Value Creation Metric Level": rng.choice(("Site", "OpU", "Global")),
                    "Value Creation Baseline Plan Value (OY)": round(target * rng.uniform(0.88, 1.0), 1),
                    "Value Creation Current Plan Value (OY)": target,
                    "Value Creation Target Value (OY)": target,
                    "Value Creation Actual Value (OY)": actual,
                    "Value Creation Unit": unit,
                    "Value Creation Status": vc_status,
                    "Value Creation Status Indicator": status,
                }
            )

        # ---- risks: more of them, and worse, on the unhealthy projects
        for _ in range(rng.randint(0, 3) + (2 if status == "Off Track" else 0)):
            rtype = rng.choice(_RISK_TYPES)
            if status == "Off Track":
                prob, impact = rng.choice(("High", "High")), rng.choice(("High", "Critical"))
            elif status == "At Risk":
                prob, impact = rng.choice(_PROBABILITY[1:]), rng.choice(_IMPACT[1:3])
            else:
                prob, impact = rng.choice(_PROBABILITY), rng.choice(_IMPACT[:3])
            owner_name, owner_function = rng.choice(_PEOPLE)
            due = _TODAY + timedelta(days=rng.randint(-45, 150))
            closed = rng.random() < 0.28
            happens, result = rng.choice(_RISK_TEXT[rtype])
            risks.append(
                {
                    "Project ID": project_id,
                    "Project Name": projects[-1]["Project Name"],
                    "Site": site,
                    "Product OpU": opu,
                    "Risk/Issue Type": rtype,
                    "Risk/Issue Log Date": _iso(_TODAY - timedelta(days=rng.randint(10, 400))),
                    "Risk/Issue If This Happens": happens,
                    "Risk/Issue Probability": prob,
                    "Risk/Issue This Is The Result": result,
                    "Risk/Issue Impact": impact,
                    "Risk/Issue Mitigation": rng.choice(_MITIGATIONS_BY_TYPE[rtype]),
                    "Risk/Issue Owner": owner_name,
                    "Risk/Issue Owning Function": owner_function,
                    "Risk/Issue Due Date": _iso(due),
                    "Risk/Issue Close Date": _iso(due - timedelta(days=rng.randint(1, 20))) if closed else None,
                    "Risk/Issue Indicator": "Closed" if closed else ("Overdue" if due < _TODAY else "Open"),
                    "Is Overdue": (not closed) and due < _TODAY,
                }
            )

        # ---- milestones: baseline vs current forecast, so slippage is visible
        for name in rng.sample(_MILESTONE_NAMES, rng.randint(3, 5)):
            baseline = _TODAY + timedelta(days=rng.randint(-300, 400))
            slip = {"On Track": rng.randint(-5, 12), "At Risk": rng.randint(10, 60), "Off Track": rng.randint(45, 160)}[
                status
            ]
            forecast = baseline + timedelta(days=slip)
            done = forecast < _TODAY and rng.random() < 0.7
            milestones.append(
                {
                    "Project ID": project_id,
                    "Project Name": projects[-1]["Project Name"],
                    "Site": site,
                    "Milestone Name": name,
                    "Baseline Date": _iso(baseline),
                    "Current Forecast Date": _iso(forecast),
                    "Actual Date": _iso(forecast) if done else None,
                    "Slippage (Days)": slip,
                    "Milestone Status": "Complete" if done else ("Late" if forecast < _TODAY else "Planned"),
                }
            )

    site_scorecard = _roll_up(projects, value_creation, risks, milestones)
    return {
        "attainment_trend": tuple(_trend(site_scorecard)),
        "value_creation_history": tuple(_history(site_scorecard)),
        "projects": tuple(projects),
        "value_creation": tuple(value_creation),
        "risks_issues": tuple(risks),
        "milestones": tuple(milestones),
        "site_scorecard": tuple(site_scorecard),
        "reporting_estate": tuple(_estate()),
    }


def _roll_up(projects, value_creation, risks, milestones) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for site, opu in SITES:
        sp = [p for p in projects if p["Site"] == site]
        sv = [v for v in value_creation if v["Site"] == site]
        sr = [r for r in risks if r["Site"] == site and r["Risk/Issue Close Date"] is None]
        sm = [m for m in milestones if m["Site"] == site and m["Slippage (Days)"] > 30]
        actual = round(sum(v["Value Creation Actual Value (OY)"] for v in sv if v["Value Creation Unit"] == "USD m"), 1)
        target = round(sum(v["Value Creation Target Value (OY)"] for v in sv if v["Value Creation Unit"] == "USD m"), 1)
        off = sum(1 for p in sp if p["Overall Status"] == "Off Track")
        at_risk = sum(1 for p in sp if p["Overall Status"] == "At Risk")
        attain = round(100 * actual / target, 1) if target else None
        high = sum(1 for r in sr if r["Risk/Issue Impact"] in ("High", "Critical"))
        overdue = sum(1 for r in sr if r["Is Overdue"])
        # An explicit, quotable rule. The agent is told this rule in its skill,
        # so "why is this site amber?" gets the same answer every time.
        if attain is not None and attain < 88:
            overall, driver = "Off Track", f"value attainment {attain}% is below the 88% floor"
        elif off >= 3:
            overall, driver = "Off Track", f"{off} projects are off track"
        elif attain is not None and attain < 97:
            overall, driver = "At Risk", f"value attainment {attain}% is short of the 97% expectation"
        elif off >= 1:
            overall, driver = "At Risk", f"{off} project{'s' if off != 1 else ''} off track"
        elif high >= 8 or overdue >= 4:
            overall, driver = "At Risk", f"{high} high/critical risks open and {overdue} risks past their due date"
        else:
            overall, driver = "On Track", "attainment on plan and no off-track projects"
        rows.append(
            {
                "Site": site,
                "Product OpU": opu,
                "Projects": len(sp),
                "On Track": len(sp) - at_risk - off,
                "At Risk": at_risk,
                "Off Track": off,
                "Value Creation Actual (OY) USDm": actual,
                "Value Creation Target (OY) USDm": target,
                "Attainment %": attain,
                "Open Risks": len(sr),
                "High Risks": high,
                "Overdue Risks": overdue,
                "Milestones Slipped >30d": len(sm),
                "Overall Status": overall,
                "Status Driver": driver,
            }
        )
    return rows


FISCAL_YEARS = ("FY2023", "FY2024", "FY2025", "FY2026")


def _history(scorecard: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Target vs actual per site for four fiscal years, FY2026 being current.

    One year says whether a site missed; four say whether it keeps missing,
    which is a different and more useful conversation. FY2026 reconciles
    exactly with `site_scorecard` so the two never disagree.
    """
    rng = random.Random(_SEED + 3)
    rows: list[dict[str, Any]] = []
    for entry in scorecard:
        site = entry["Site"]
        target_now = entry["Value Creation Target (OY) USDm"]
        actual_now = entry["Value Creation Actual (OY) USDm"]
        if not target_now:
            continue
        profile = SITE_PROFILE.get(site, "normal")
        # Attainment four years ago, relative to today: weak sites have been
        # sliding, strong sites climbing, normal ones drifting.
        start_attainment = {
            "weak": rng.uniform(99.0, 106.0),
            "normal": rng.uniform(94.0, 100.0),
            "strong": rng.uniform(93.0, 99.0),
        }[profile]
        end_attainment = 100.0 * actual_now / target_now
        for index, year in enumerate(FISCAL_YEARS):
            share = index / (len(FISCAL_YEARS) - 1)
            if year == FISCAL_YEARS[-1]:
                target, actual = target_now, actual_now
            else:
                # Targets grow modestly year on year toward today's number.
                target = round(target_now * (0.82 + 0.18 * share) * rng.uniform(0.97, 1.03), 1)
                attainment = start_attainment + (end_attainment - start_attainment) * share
                actual = round(target * attainment / 100.0 * rng.uniform(0.985, 1.015), 1)
            attainment_pct = round(100.0 * actual / target, 1) if target else None
            rows.append(
                {
                    "Site": site,
                    "Product OpU": entry["Product OpU"],
                    "Fiscal Year": year,
                    "Value Creation Target USDm": target,
                    "Value Creation Actual USDm": actual,
                    "Attainment %": attainment_pct,
                    "Value Creation Status": (
                        "Achieved"
                        if attainment_pct is not None and attainment_pct >= 100
                        else "Partially Achieved"
                        if attainment_pct is not None and attainment_pct >= 88
                        else "Missed"
                    ),
                    "Is Current Year": year == FISCAL_YEARS[-1],
                }
            )
    return rows


_MONTHS = (
    "2025-10",
    "2025-11",
    "2025-12",
    "2026-01",
    "2026-02",
    "2026-03",
    "2026-04",
    "2026-05",
    "2026-06",
    "2026-07",
    "2026-08",
    "2026-09",
)


def _trend(scorecard: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Twelve months of value attainment per site, landing on today's number.

    A leader's second question is always "better or worse than last month?".
    A single point cannot answer it, so the roll-up carries its own history:
    weak sites drift down into their current position, strong sites climb into
    theirs, and the final month reconciles exactly with `site_scorecard`.
    """
    rng = random.Random(_SEED + 2)
    rows: list[dict[str, Any]] = []
    for entry in scorecard:
        site = entry["Site"]
        current = entry["Attainment %"]
        if current is None:
            continue
        profile = SITE_PROFILE.get(site, "normal")
        # Where the site started, relative to where it ended up.
        drift = {"strong": -9.0, "normal": -2.0, "weak": 11.0}[profile]
        start = current + drift
        for index, month in enumerate(_MONTHS):
            share = index / (len(_MONTHS) - 1)
            value = start + (current - start) * share + rng.uniform(-1.6, 1.6)
            if index == len(_MONTHS) - 1:
                value = current  # last month must equal the scorecard
            rows.append(
                {
                    "Site": site,
                    "Product OpU": entry["Product OpU"],
                    "Month": month,
                    "Attainment %": round(value, 1),
                    "Direction": "improving" if current > start else "declining",
                }
            )
    return rows


def _estate() -> list[dict[str, Any]]:
    """Site-level cut of the reporting estate — the deck's own argument, on the
    same surface as the portfolio it pays for."""
    rng = random.Random(_SEED + 1)
    rows = []
    for site, opu in SITES:
        reports = rng.randint(95, 780)
        used = int(reports * rng.uniform(0.19, 0.35))
        rows.append(
            {
                "Site": site,
                "Product OpU": opu,
                "Reports": reports,
                "Actively Used": used,
                "Unused": reports - used,
                "Usage %": round(100 * used / reports, 1),
                "Separate Data Models": int(reports * rng.uniform(0.72, 0.94)),
                "Est. Annual Cost USD": int(reports * rng.uniform(180, 320)),
            }
        )
    return rows


def table(name: str) -> tuple[dict[str, Any], ...]:
    return _build().get(name, ())


def table_names() -> tuple[str, ...]:
    return tuple(_build().keys())
