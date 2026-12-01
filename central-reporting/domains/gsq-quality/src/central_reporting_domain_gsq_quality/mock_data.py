"""Deterministic mock inspection-readiness data for the GSQ Quality demo.

DEMO DATA — every value here is invented. Nothing is read from TrackWise,
GLIMS, MODA, SAP or any other Takeda system. The *shape* follows the real
quality estate: lots, deviations, laboratory investigations, CAPA with
effectiveness checks, and the evidence a site must produce for an inspector.

The point of the dataset is one question an executive cannot answer today:
for a given lot, can we assemble the complete evidence chain, and how long
does it take? Evidence lives across six systems, so nobody owns the answer.

Seeded, so the walkthrough is identical every run.
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from functools import lru_cache
from typing import Any

_SEED = 20260909
_TODAY = date(2026, 9, 9)

SITES: tuple[tuple[str, str], ...] = (
    ("Rieti", "Small Molecules"),
    ("Pisa", "Small Molecules"),
    ("Neuchatel", "Small Molecules"),
    ("Vienna", "Biologics"),
    ("Los Angeles", "Plasma"),
    ("Singen", "Small Molecules"),
)

# Weak sites carry the story; a flat distribution gives a leader nothing to react to.
SITE_PROFILE = {
    "Rieti": "weak",
    "Pisa": "weak",
    "Neuchatel": "normal",
    "Vienna": "strong",
    "Los Angeles": "normal",
    "Singen": "strong",
}

_PRODUCTS = ("ENTYVIO", "TAKHZYRO", "ADYNOVATE", "ALUNBRIG", "NINLARO", "GAMMAGARD")
_MARKETS = ("EU", "US", "Japan", "EU + US", "Global")

# Evidence an inspector asks for, and the system it actually lives in today.
# Six systems is the whole argument: no one place can answer the question.
_EVIDENCE_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("Executed batch record", "Batch Record", "MES"),
    ("Deviation record and investigation", "Deviation", "TrackWise"),
    ("Release testing results", "Analytical", "GLIMS"),
    ("Environmental monitoring for the suite", "Environmental Monitoring", "MODA"),
    ("Equipment qualification status", "Equipment", "Maximo"),
    ("Equipment cleaning record", "Cleaning", "MES"),
    ("Instrument calibration certificate", "Calibration", "Maximo"),
    ("Analyst training records", "Training", "LMS"),
    ("Material certificates of analysis", "Materials", "SAP"),
    ("Stability data to date", "Analytical", "GLIMS"),
)

_ROOT_CAUSE = (
    "Cleaning effectiveness",
    "Operator technique",
    "Equipment performance",
    "Material variability",
    "Method robustness",
    "Environmental control",
)
_ORGANISMS = ("Bacillus subtilis", "Aspergillus niger", "Staphylococcus epidermidis", "None detected")
_TESTS = ("TAMC", "TYMC", "Bioburden", "Endotoxin", "Sterility")
_PEOPLE = (
    ("M. Aaltonen", "Site Quality"),
    ("R. Okonkwo", "Site Quality"),
    ("C. Ferraro", "MS&T"),
    ("H. Lindqvist", "QC Laboratory"),
    ("D. Hartmann", "Manufacturing"),
    ("A. Delgado", "Engineering"),
    ("T. Yamashita", "QA Compliance"),
)

# ---------------------------------------------------------------- hero lot
# One lot carries the whole narrative: a microbiology excursion whose
# laboratory phase found no assignable cause, so it escalated; the deviation
# is the third of its kind at the site; the CAPA raised after the previous
# occurrence failed its effectiveness check; and two evidence items cannot be
# produced. That is precisely the pattern an inspector writes up.
HERO_LOT = "RIE-24-0417"

# Lot -> the deviation record an alert cites, so provenance points somewhere real.
_DEVIATION_FOR_LOT: dict[str, str] = {HERO_LOT: "DEV-2026-1184"}
# Target closure of the deviation blocking each lot, so the supply clock and the
# compliance clock can be shown side by side.
_DEVIATION_CLOSURE: dict[str, str] = {HERO_LOT: "2026-09-30"}


@lru_cache(maxsize=1)
def _build() -> dict[str, tuple[dict[str, Any], ...]]:
    rng = random.Random(_SEED)
    lots: list[dict[str, Any]] = []
    deviations: list[dict[str, Any]] = []
    investigations: list[dict[str, Any]] = []
    capas: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []

    def iso(value: date) -> str:
        return value.isoformat()

    # ---- hero lot, written explicitly so the story never drifts with the seed
    lots.append(
        {
            "Lot Number": HERO_LOT,
            "Product": "ENTYVIO",
            "Site": "Rieti",
            "Product OpU": "Small Molecules",
            "Lot Status": "On Hold",
            "Hold Reason": "Microbiology excursion — TYMC 52 CFU/g against a 50 CFU/g action limit",
            "Manufacture Date": iso(_TODAY - timedelta(days=34)),
            "Target Release Date": iso(_TODAY - timedelta(days=9)),
            "Actual Release Date": None,
            "Days Held": 9,
            "Market": "EU + US",
            "Days of Cover Remaining": 6,
            "Batch Value USD": 1_840_000,
            "Evidence Complete": False,
            "QP Certification": "Not certified — blocked pending DEV-2026-1184 closure",
            "Qualified Person": "R. Okonkwo",
            "Minimum Cover Policy Days": 30,
        }
    )
    deviations.append(
        {
            "Deviation ID": "DEV-2026-1184",
            "Lot Number": HERO_LOT,
            "Site": "Rieti",
            "Title": "TYMC 52 CFU/g against a 50 CFU/g action limit, filling suite 3",
            "Classification": "Major",
            "Opened Date": iso(_TODAY - timedelta(days=9)),
            "Target Closure Date": iso(_TODAY + timedelta(days=21)),
            "Closed Date": None,
            "Days Open": 9,
            "Is Overdue": False,
            "Root Cause Category": "Cleaning effectiveness",
            "Owner": "M. Aaltonen",
            "Owning Function": "Site Quality",
            "Status": "Under Investigation",
            "Prior Occurrences (24m)": 2,
            "Prior Occurrence Dates": "2025-03-14, 2025-11-02",
            "Recurrence Note": "Third occurrence in filling suite 3, same organism",
        }
    )
    investigations.append(
        {
            "Investigation ID": "LIR-2026-0912",
            "Lot Number": HERO_LOT,
            "Site": "Rieti",
            "Type": "Phase I Laboratory",
            "Trigger": "Out of Limit",
            "Test": "TYMC",
            "Organism": "Aspergillus niger",
            "Assignable Laboratory Cause": "No",
            "Opened Date": iso(_TODAY - timedelta(days=9)),
            "Closed Date": iso(_TODAY - timedelta(days=6)),
            "Days Open": 3,
            "Analyst": "H. Lindqvist",
            "Outcome": "No laboratory error found — escalated to Phase II",
        }
    )
    investigations.append(
        {
            "Investigation ID": "LIR-2026-0918",
            "Lot Number": HERO_LOT,
            "Site": "Rieti",
            "Type": "Phase II Full",
            "Trigger": "Escalation from Phase I",
            "Test": "TYMC",
            "Organism": "Aspergillus niger",
            "Assignable Laboratory Cause": "No",
            "Opened Date": iso(_TODAY - timedelta(days=6)),
            "Closed Date": None,
            "Days Open": 6,
            "Analyst": "C. Ferraro",
            "Outcome": "Open — manufacturing root cause under review",
        }
    )
    capas.append(
        {
            "CAPA ID": "CAPA-2025-0663",
            "Source Deviation ID": "DEV-2025-0904",
            "Lot Number": None,
            "Site": "Rieti",
            "Title": "Revise cleaning validation for filling suite 3",
            "Owner": "A. Delgado",
            "Owning Function": "Engineering",
            "Due Date": iso(_TODAY - timedelta(days=140)),
            "Status": "Closed",
            "Days Overdue": 0,
            "Effectiveness Check Due": iso(_TODAY - timedelta(days=32)),
            "Effectiveness Outcome": "Fail",
            "Effectiveness Note": "Same failure mode recurred within the check window",
        }
    )
    hero_evidence = {
        "Environmental monitoring for the suite": ("Expired", "Last verified outside the retention window"),
        "Equipment cleaning record": ("Missing", "Record not located for the 12 Aug changeover"),
    }
    for item, category, system in _EVIDENCE_ITEMS:
        status, note = hero_evidence.get(item, ("Complete", None))
        evidence.append(
            {
                "Lot Number": HERO_LOT,
                "Evidence Item": item,
                "Category": category,
                "Source System": system,
                "Status": status,
                "Last Verified": iso(_TODAY - timedelta(days=rng.randint(2, 40))) if status == "Complete" else None,
                "Owner": rng.choice(_PEOPLE)[0],
                "Days To Retrieve Today": rng.choice((1, 2, 3)) if status == "Complete" else 5,
                "Note": note,
            }
        )

    # ---- the rest of the estate
    for index in range(1, 28):
        site, opu = SITES[index % len(SITES)]
        profile = SITE_PROFILE[site]
        weights = {"strong": (0.88, 0.08, 0.04), "normal": (0.74, 0.18, 0.08), "weak": (0.55, 0.30, 0.15)}[profile]
        status = rng.choices(("Released", "On Hold", "Under Investigation"), weights=weights, k=1)[0]
        lot = f"{site[:3].upper()}-24-{400 + index:04d}"
        product = rng.choice(_PRODUCTS)
        made = _TODAY - timedelta(days=rng.randint(12, 90))
        target = made + timedelta(days=25)
        released = status == "Released"
        held = 0 if released else max((_TODAY - target).days, 1)
        complete = rng.random() > {"strong": 0.08, "normal": 0.20, "weak": 0.38}[profile]
        lots.append(
            {
                "Lot Number": lot,
                "Product": product,
                "Site": site,
                "Product OpU": opu,
                "Lot Status": status,
                "Hold Reason": None
                if released
                else rng.choice(
                    (
                        "Microbiology excursion — TYMC above action limit",
                        "Out-of-specification assay result",
                        "Deviation under investigation",
                        "Supplier material non-conformance",
                        "Documentation error in batch record",
                    )
                ),
                "Manufacture Date": iso(made),
                "Target Release Date": iso(target),
                "Actual Release Date": iso(target + timedelta(days=rng.randint(-3, 6))) if released else None,
                "Days Held": held,
                "Market": rng.choice(_MARKETS),
                "Days of Cover Remaining": rng.randint(4, 95),
                "Batch Value USD": rng.randint(320, 2_400) * 1_000,
                "Evidence Complete": complete,
            }
        )

        if not released or rng.random() < 0.35:
            dev_open = _TODAY - timedelta(days=rng.randint(4, 120))
            dev_target = dev_open + timedelta(days=30)
            closed = rng.random() < 0.55
            prior = rng.choices((0, 1, 2, 3), weights=(0.55, 0.25, 0.13, 0.07), k=1)[0]
            owner, function = rng.choice(_PEOPLE)
            deviations.append(
                {
                    "Deviation ID": f"DEV-2026-{1000 + index * 7}",
                    "Lot Number": lot,
                    "Site": site,
                    "Title": rng.choice(
                        (
                            "Environmental monitoring excursion",
                            "Batch record entry error",
                            "Equipment stoppage during filling",
                            "Out-of-specification assay result",
                            "Temperature excursion in storage",
                        )
                    ),
                    "Classification": rng.choices(("Minor", "Major", "Critical"), weights=(0.5, 0.4, 0.1), k=1)[0],
                    "Opened Date": iso(dev_open),
                    "Target Closure Date": iso(dev_target),
                    "Closed Date": iso(dev_target - timedelta(days=rng.randint(1, 12))) if closed else None,
                    "Days Open": (_TODAY - dev_open).days if not closed else (dev_target - dev_open).days,
                    "Is Overdue": (not closed) and dev_target < _TODAY,
                    "Root Cause Category": rng.choice(_ROOT_CAUSE),
                    "Owner": owner,
                    "Owning Function": function,
                    "Status": "Closed" if closed else "Under Investigation",
                    "Prior Occurrences (24m)": prior,
                }
            )

        if status == "Under Investigation" or rng.random() < 0.25:
            inv_open = _TODAY - timedelta(days=rng.randint(2, 45))
            assignable = rng.random() < 0.45
            investigations.append(
                {
                    "Investigation ID": f"LIR-2026-{800 + index * 5}",
                    "Lot Number": lot,
                    "Site": site,
                    "Type": "Phase I Laboratory" if assignable else rng.choice(("Phase I Laboratory", "Phase II Full")),
                    "Trigger": rng.choice(("Out of Specification", "Out of Limit", "Excursion")),
                    "Test": rng.choice(_TESTS),
                    "Organism": rng.choice(_ORGANISMS),
                    "Assignable Laboratory Cause": "Yes" if assignable else "No",
                    "Opened Date": iso(inv_open),
                    "Closed Date": iso(inv_open + timedelta(days=rng.randint(2, 9))) if rng.random() < 0.6 else None,
                    "Days Open": rng.randint(2, 28),
                    "Analyst": rng.choice(_PEOPLE)[0],
                    "Outcome": "Laboratory error confirmed — result invalidated"
                    if assignable
                    else "No laboratory error found — escalated to Phase II",
                }
            )

        for item, category, system in _EVIDENCE_ITEMS:
            gap = (not complete) and rng.random() < 0.22
            state = rng.choice(("Missing", "Expired", "Pending")) if gap else "Complete"
            evidence.append(
                {
                    "Lot Number": lot,
                    "Evidence Item": item,
                    "Category": category,
                    "Source System": system,
                    "Status": state,
                    "Last Verified": iso(_TODAY - timedelta(days=rng.randint(2, 60))) if state == "Complete" else None,
                    "Owner": rng.choice(_PEOPLE)[0],
                    "Days To Retrieve Today": rng.choice((1, 2, 3)) if state == "Complete" else 5,
                    "Note": None,
                }
            )

    for index in range(1, 15):
        site = SITES[index % len(SITES)][0]
        due = _TODAY + timedelta(days=rng.randint(-90, 120))
        closed = due < _TODAY and rng.random() < 0.7
        eff_due = due + timedelta(days=90)
        owner, function = rng.choice(_PEOPLE)
        capas.append(
            {
                "CAPA ID": f"CAPA-2026-{600 + index * 3}",
                "Source Deviation ID": f"DEV-2026-{1000 + index * 7}",
                "Lot Number": None,
                "Site": site,
                "Title": rng.choice(
                    (
                        "Retrain operators on aseptic technique",
                        "Revise cleaning validation protocol",
                        "Replace filling line seal assembly",
                        "Update batch record to remove ambiguity",
                        "Requalify environmental monitoring locations",
                    )
                ),
                "Owner": owner,
                "Owning Function": function,
                "Due Date": iso(due),
                "Status": "Closed" if closed else ("Overdue" if due < _TODAY else "Open"),
                "Days Overdue": max((_TODAY - due).days, 0) if not closed else 0,
                "Effectiveness Check Due": iso(eff_due),
                "Effectiveness Outcome": ("Pass" if rng.random() < 0.75 else "Fail")
                if eff_due < _TODAY
                else "Not Yet Due",
                "Effectiveness Note": None,
            }
        )

    alerts = _supply_alerts(lots, rng)
    return {
        "lots": tuple(lots),
        "deviations": tuple(deviations),
        "investigations": tuple(investigations),
        "capa": tuple(capas),
        "evidence_chain": tuple(evidence),
        "inspection_readiness": tuple(_readiness(lots, evidence, deviations, capas)),
        "supply_alerts": tuple(alerts),
        "supply_exposure": tuple(_exposure(alerts)),
        "right_first_time": tuple(_right_first_time()),
    }


# How long each investigation route typically takes before a lot can move.
# The gap between that and the cover remaining is the whole alert.
_RELEASE_ROUTE = {
    "Microbiology excursion — TYMC 52 CFU/g against a 50 CFU/g action limit": (
        "Phase II manufacturing investigation",
        21,
    ),
    "Microbiology excursion — TYMC above action limit": ("Phase II manufacturing investigation", 21),
    "Out-of-specification assay result": ("Phase II manufacturing investigation", 18),
    "Deviation under investigation": ("Deviation closure and QA disposition", 14),
    "Supplier material non-conformance": ("Supplier response and re-test", 25),
    "Documentation error in batch record": ("Batch record correction and QA review", 5),
}


def _supply_alerts(lots: list[dict[str, Any]], rng: random.Random) -> list[dict[str, Any]]:
    """Supply exposure caused by our own quality holds.

    This is the proactive surface: nobody asks for it, it arrives. A lot on
    hold is only a quality problem until the cover runs out — then it is a
    supply problem, and the two live in different systems, so today nobody
    joins them. Severity is the arithmetic: cover remaining minus how long the
    release route actually takes.
    """
    alerts: list[dict[str, Any]] = []
    for lot in lots:
        if lot["Lot Status"] == "Released":
            continue
        reason = lot["Hold Reason"] or "Deviation under investigation"
        route, route_days = _RELEASE_ROUTE.get(reason, ("Deviation closure and QA disposition", 14))
        cover = int(lot["Days of Cover Remaining"])
        # Days the lot is projected to still be held, given the route it is on.
        remaining = max(route_days - int(lot["Days Held"]), 1)
        shortfall = remaining - cover
        if shortfall <= -20:
            continue  # comfortable cover; not an alert
        severity = "Critical" if shortfall >= 0 else ("High" if shortfall >= -7 else "Medium")
        alerts.append(
            {
                "Alert ID": f"SUP-{2600 + len(alerts)}",
                "Raised": f"{_TODAY.isoformat()}T06:12:00",
                "Severity": severity,
                "Site": lot["Site"],
                "Product": lot["Product"],
                "Market": lot["Market"],
                "Lot Number": lot["Lot Number"],
                "Hold Reason": reason,
                "Release Route": route,
                "Days of Cover Remaining": cover,
                "Minimum Cover Policy Days": 30,
                "Days To Minimum Cover Breach": cover,
                "Projected Days To Release": remaining,
                "Shortfall Days": shortfall,
                "Batch Value USD": lot["Batch Value USD"],
                "Why You Are Seeing This": (
                    f"{route} typically runs {route_days} days; {remaining} remain, against {cover} days "
                    f"before cover falls through the 30-day minimum."
                    if shortfall >= 0
                    else f"Cover holds, but only {abs(shortfall)} days of margin remain."
                ),
                "Recommended Action": (
                    "Expedite the investigation, or qualify supply from an alternate site"
                    if shortfall >= 0
                    else "Monitor; escalate if the investigation extends"
                ),
                "Decision Needed By": (_TODAY + timedelta(days=max(cover - 3, 1))).isoformat(),
                # The compliance clock and the supply clock disagree, and today
                # nobody owns the gap between them. Stating both is the point.
                "Deviation Target Closure": _DEVIATION_CLOSURE.get(lot["Lot Number"]),
                "Clock Conflict": (
                    "Deviation closure is not due until "
                    f"{_DEVIATION_CLOSURE.get(lot['Lot Number'], 'n/a')}, after cover is breached"
                    if _DEVIATION_CLOSURE.get(lot["Lot Number"])
                    else None
                ),
                "Owner": "M. Aaltonen" if lot["Site"] == "Rieti" else rng.choice(_PEOPLE)[0],
                # Provenance: every figure here is traceable to a record someone
                # can open. An executive who cannot verify a number will not act
                # on it, so the source travels with the alert.
                "Source Records": (
                    f"TrackWise {_DEVIATION_FOR_LOT.get(lot['Lot Number'], 'DEV-2026-????')} · "
                    f"GLIMS lot {lot['Lot Number']} · planning cover as of 06:00"
                ),
                "Source Systems": "TrackWise, GLIMS, Planning",
                "Data As Of": f"{_TODAY.isoformat()}T06:00:00",
                "Notified Via": "Teams and email",
                "Notified At": f"{_TODAY.isoformat()}T06:12:00",
                "Alert Status": "New",
            }
        )
    alerts.extend(_alert_history())
    order = {"Critical": 0, "High": 1, "Medium": 2}
    alerts.sort(key=lambda a: (a["Alert Status"] != "New", order[a["Severity"]], -a["Shortfall Days"]))
    return alerts


def _alert_history() -> list[dict[str, Any]]:
    """Alerts that already fired and were dealt with.

    One live alert looks like a designed tile. A history with times, channels
    and outcomes looks like something that has been running whether or not
    anyone was watching — which is the claim being made.
    """
    history = (
        (
            "SUP-2591",
            6,
            "High",
            "Vienna",
            "ADYNOVATE",
            "EU",
            "VIE-24-0408",
            "Deviation under investigation",
            "Resolved",
            "Investigation closed in 4 days; lot released ahead of cover running out",
        ),
        (
            "SUP-2588",
            11,
            "Critical",
            "Pisa",
            "TAKHZYRO",
            "Japan",
            "PIS-24-0402",
            "Out-of-specification assay result",
            "Resolved",
            "Alternate site qualified; no market impact",
        ),
        (
            "SUP-2584",
            18,
            "Medium",
            "Los Angeles",
            "GAMMAGARD",
            "US",
            "LOS-24-0405",
            "Supplier material non-conformance",
            "Resolved",
            "Supplier re-test passed; cover never fell below 20 days",
        ),
        (
            "SUP-2579",
            25,
            "High",
            "Neuchatel",
            "NINLARO",
            "EU + US",
            "NEU-24-0403",
            "Documentation error in batch record",
            "Acknowledged",
            "Batch record corrected; QA disposition outstanding",
        ),
    )
    rows: list[dict[str, Any]] = []
    for alert_id, days_ago, severity, site, product, market, lot, reason, status, outcome in history:
        raised = _TODAY - timedelta(days=days_ago)
        rows.append(
            {
                "Alert ID": alert_id,
                "Raised": f"{raised.isoformat()}T06:12:00",
                "Severity": severity,
                "Site": site,
                "Product": product,
                "Market": market,
                "Lot Number": lot,
                "Hold Reason": reason,
                "Release Route": "Closed",
                "Days of Cover Remaining": 0,
                "Projected Days To Release": 0,
                "Shortfall Days": -99,
                "Batch Value USD": 0,
                "Why You Are Seeing This": outcome,
                "Recommended Action": "No action — closed",
                "Decision Needed By": raised.isoformat(),
                "Owner": "—",
                "Source Records": f"TrackWise · GLIMS lot {lot}",
                "Source Systems": "TrackWise, GLIMS, Planning",
                "Data As Of": f"{raised.isoformat()}T06:00:00",
                "Notified Via": "Teams and email",
                "Notified At": f"{raised.isoformat()}T06:12:00",
                "Alert Status": status,
            }
        )
    return rows


MONTHS = (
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


def _right_first_time() -> list[dict[str, Any]]:
    """Batches released with no deviation, rework or investigation, monthly.

    Her own phrase, and the leading indicator: released-on-time tells you about
    last month, right-first-time tells you what next month will cost.
    """
    rng = random.Random(_SEED + 2)
    # Where each site ends up, and which way it has been travelling.
    landing = {
        "Rieti": (81.4, -7.0),
        "Pisa": (78.9, -9.5),
        "Neuchatel": (88.2, -3.0),
        "Vienna": (95.1, 4.0),
        "Los Angeles": (90.6, 1.5),
        "Singen": (96.3, 3.5),
    }
    rows: list[dict[str, Any]] = []
    for site, opu in SITES:
        end, travel = landing[site]
        start = end - travel
        for index, month in enumerate(MONTHS):
            share = index / (len(MONTHS) - 1)
            value = start + (end - start) * share + rng.uniform(-1.1, 1.1)
            if index == len(MONTHS) - 1:
                value = end
            batches = rng.randint(28, 74)
            rows.append(
                {
                    "Site": site,
                    "Product OpU": opu,
                    "Month": month,
                    "Right First Time %": round(value, 1),
                    "Batches": batches,
                    "Batches With Deviation": round(batches * (100 - value) / 100),
                    "Direction": "improving" if travel > 0 else "declining",
                }
            )
    return rows


def _exposure(alerts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Supply exposure aggregated to product and market.

    An executive does not manage a batch; she manages whether a market is
    supplied. Same facts as supply_alerts, one level up.
    """
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for alert in alerts:
        if alert["Alert Status"] != "New":
            continue  # history belongs in the feed, not in current exposure
        grouped.setdefault((alert["Product"], alert["Market"]), []).append(alert)

    rows: list[dict[str, Any]] = []
    for (product, market), items in grouped.items():
        worst = max(items, key=lambda a: a["Shortfall Days"])
        rows.append(
            {
                "Product": product,
                "Market": market,
                "Lots Held": len(items),
                "Sites Involved": len({a["Site"] for a in items}),
                "Days To Shortfall": min(a["Days of Cover Remaining"] for a in items),
                "Worst Shortfall Days": worst["Shortfall Days"],
                "Exposure": "Shortfall projected" if worst["Shortfall Days"] >= 0 else "Cover holds",
                "Earliest Decision Date": min(a["Decision Needed By"] for a in items),
                "Primary Cause": worst["Hold Reason"],
                "Owner": worst["Owner"],
            }
        )
    rows.sort(key=lambda r: -r["Worst Shortfall Days"])
    return rows


def _readiness(lots, evidence, deviations, capas) -> list[dict[str, Any]]:
    """Per-site roll-up, with a quotable reason for the status."""
    rng = random.Random(_SEED + 1)
    rows: list[dict[str, Any]] = []
    for site, opu in SITES:
        site_lots = [lot for lot in lots if lot["Site"] == site]
        site_ev = [e for e in evidence if e["Lot Number"] in {lot["Lot Number"] for lot in site_lots}]
        missing = sum(1 for e in site_ev if e["Status"] == "Missing")
        expired = sum(1 for e in site_ev if e["Status"] == "Expired")
        complete_pct = round(100 * sum(1 for e in site_ev if e["Status"] == "Complete") / len(site_ev), 1)
        held = sum(1 for lot in site_lots if lot["Lot Status"] != "Released")
        repeats = sum(1 for d in deviations if d["Site"] == site and d["Prior Occurrences (24m)"] >= 2)
        failed_eff = sum(1 for c in capas if c["Site"] == site and c["Effectiveness Outcome"] == "Fail")
        # Longest single retrieval on the critical path, not the sum.
        assemble_days = max((e["Days To Retrieve Today"] for e in site_ev), default=1) + (2 if missing else 0)

        if complete_pct < 90 or missing >= 4:
            status, driver = "Not Ready", f"{missing} evidence items cannot be produced ({complete_pct}% complete)"
        elif failed_eff:
            status, driver = "At Risk", f"{failed_eff} CAPA effectiveness check(s) failed"
        elif repeats >= 2:
            status, driver = "At Risk", f"{repeats} deviations are repeat occurrences"
        elif complete_pct < 97:
            status, driver = "At Risk", f"evidence {complete_pct}% complete, below the 97% expectation"
        else:
            status, driver = "Ready", "evidence complete and no repeat findings"

        rows.append(
            {
                "Site": site,
                "Product OpU": opu,
                "Lots In Scope": len(site_lots),
                "Lots Not Released": held,
                "Evidence Complete %": complete_pct,
                "Items Missing": missing,
                "Items Expired": expired,
                "Repeat Deviations": repeats,
                "Failed CAPA Effectiveness": failed_eff,
                "Days To Assemble Pack": assemble_days,
                "Open Inspection Commitments": (_open := rng.randint(0, 9)),
                "Overdue Inspection Commitments": rng.randint(0, max(_open - 4, 0)),
                "Last Inspection": f"{rng.choice(('2024', '2025', '2026'))}-{rng.randint(1, 12):02d}",
                "Readiness Status": status,
                "Status Driver": driver,
            }
        )
    return rows


def table(name: str) -> tuple[dict[str, Any], ...]:
    return _build().get(name, ())


def table_names() -> tuple[str, ...]:
    return tuple(_build().keys())
