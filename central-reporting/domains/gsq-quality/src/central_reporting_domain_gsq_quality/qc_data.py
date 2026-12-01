"""A connected QC walkthrough. Invented records, fixed as of 26 October 2026.

Separate from the existing Quality/Leadership fixtures: changing this demo
cannot change those pages. IDs are the join keys for every UI and agent query.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

AS_OF = "2026-10-26T08:00:00Z"


@lru_cache(maxsize=1)
def build() -> dict[str, list[dict[str, Any]]]:
    exceptions = [
        {
            "Exception ID": "QC-001", "Title": "Assay below specification", "Site": "Rieti",
            "Product": "ENTYVIO", "Lot Number": "RIE-26-0417", "Severity": "Critical",
            "Kind": "Exception", "Status": "Investigation open", "Owner": "Elena Rossi",
            "Metric": "Assay", "Actual": 96.1, "Lower Limit": 98.0, "Upper Limit": 102.0,
            "Unit": "%", "Decision Due": "2026-10-27", "Days of Cover": 12,
            "Days to Release": 19, "Shortfall Days": 7, "Prior Occurrences": 2,
            "Summary": "Lot RIE-26-0417 returned 96.1% against the 98.0–102.0% assay specification. Phase I found no assignable laboratory cause; the investigation remains open.",
            "Impact": "The EU supply plan has 12 days of cover. The current release estimate is 19 days, leaving a projected 7-day gap.",
            "Rule": "Raise when assay is outside 98.0–102.0%. Supply gap = days to release − days of cover.",
            "Recommendation": "Keep the lot on hold. Prioritise the Phase II investigation and assess qualified alternate supply in parallel.",
            "Uncertainty": "The mixing-speed excursion is a supported observation, not an established root cause. Alternate supply and the release date require confirmation.",
            "Source Record": "OOS-2026-0417", "As Of": AS_OF,
        },
        {
            "Exception ID": "QC-002", "Title": "Repeat environmental excursion", "Site": "Pisa",
            "Product": "GAMMAGARD", "Lot Number": "PIS-26-0821", "Severity": "High",
            "Kind": "Exception", "Status": "Containment in progress", "Owner": "Marco Bianchi",
            "Metric": "Environmental monitoring", "Actual": 8.0, "Lower Limit": 0.0,
            "Upper Limit": 5.0, "Unit": "CFU", "Decision Due": "2026-10-28",
            "Days of Cover": 25, "Days to Release": 16, "Shortfall Days": -9,
            "Prior Occurrences": 3,
            "Summary": "Suite B monitoring recorded 8 CFU against a 5 CFU action limit. Three related occurrences are linked to an effectiveness check that failed.",
            "Impact": "Two lots remain on hold. Current cover exceeds the release estimate by 9 days; the repeat pattern still requires investigation.",
            "Rule": "Raise when viable monitoring exceeds 5 CFU. Escalate repeated excursions when the linked CAPA effectiveness check failed.",
            "Recommendation": "Review containment, trend the linked locations and reassess the failed CAPA with the microbiology lead.",
            "Uncertainty": "A common organism or source has not been established. A recurring pattern does not prove the same root cause.",
            "Source Record": "EM-2026-0821", "As Of": AS_OF,
        },
        {
            "Exception ID": "QC-003", "Title": "Release review at risk", "Site": "Vienna",
            "Product": "TAKHZYRO", "Lot Number": "VIE-26-1092", "Severity": "Medium",
            "Kind": "Forecast", "Status": "Evidence pending", "Owner": "Sofia Weber",
            "Metric": "Evidence completeness", "Actual": 80.0, "Lower Limit": 100.0,
            "Upper Limit": 100.0, "Unit": "%", "Decision Due": "2026-10-30",
            "Days of Cover": 30, "Days to Release": 9, "Shortfall Days": -21,
            "Prior Occurrences": 0,
            "Summary": "One of five release-pack items is awaiting an approved calibration certificate. The release review is planned for 30 October.",
            "Impact": "No projected supply gap at the current estimate. The missing certificate could delay the review if it is not verified.",
            "Rule": "Flag a planned review when its evidence pack is incomplete. This is a schedule risk, not an OOS result.",
            "Recommendation": "Request the approved certificate from Engineering and verify it before the scheduled release review.",
            "Uncertainty": "The certificate may already exist but has not been verified in the pack. No failure of the instrument is implied.",
            "Source Record": "PACK-2026-1092", "As Of": AS_OF,
        },
    ]
    signals = []
    specs = [
        ("QC-001", "Assay result", 96.1, "98.0–102.0%", "−1.9 pts below lower limit", "Supported", "GLIMS", "OOS-2026-0417"),
        ("QC-001", "Mixing speed", 184.0, "190–205 rpm", "−6 rpm below lower limit", "Supported", "MES", "CPP-0417-08"),
        ("QC-001", "System suitability RSD", 1.8, "≤2.0% method limit", "Within method limit", "Supported", "GLIMS", "SST-0417-02"),
        ("QC-001", "Preparation to injection", 112.0, "75 min historical median", "+37 min; review required", "Under review", "GLIMS", "SEQ-0417-01"),
        ("QC-002", "Suite B viable count", 8.0, "≤5 CFU action limit", "+3 CFU above action limit", "Supported", "MODA", "EM-2026-0821"),
        ("QC-002", "Related prior occurrences", 3.0, "No recurring excursion", "3 in the last 24 months", "Supported", "TrackWise", "DEV-2026-0821"),
        ("QC-003", "Evidence completeness", 80.0, "100% at release review", "1 of 5 items pending", "Supported", "Release pack", "PACK-2026-1092"),
    ]
    for ex, element, value, expected, variation, state, system, record in specs:
        signals.append({"Exception ID": ex, "Element": element, "Current Value": value,
                        "Expected Value": expected, "Variation": variation, "Evidence State": state,
                        "Source System": system, "Source Record": record, "As Of": AS_OF})
    trends = []
    for case, values in [
        (exceptions[0], [100.2, 100.0, 99.9, 99.6, 99.8, 99.3, 99.2, 98.9, 98.5, 98.3, 97.8, 96.1]),
        (exceptions[1], [1, 1, 2, 1, 3, 2, 6, 2, 4, 7, 3, 8]),
        (exceptions[2], [100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 80]),
    ]:
        for i, actual in enumerate(values):
            trends.append({"Exception ID": case["Exception ID"], "Site": case["Site"],
                           "Period": f"2026-10-{i * 2 + 3:02}", "Actual": actual,
                           "Lower Limit": case["Lower Limit"], "Upper Limit": case["Upper Limit"],
                           "Unit": case["Unit"], "Source Record": f"{case['Source Record']}-OBS-{i + 1:02}"})
    evidence = []
    items = [("Analytical result", "GLIMS"), ("Executed batch record", "MES"),
             ("Investigation record", "TrackWise"), ("Calibration certificate", "Maximo"),
             ("Analyst qualification", "LMS")]
    for case in exceptions:
        for i, (item, system) in enumerate(items):
            pending = (case["Exception ID"] == "QC-003" and i == 3) or (case["Exception ID"] == "QC-001" and i == 2)
            evidence.append({"Exception ID": case["Exception ID"], "Lot Number": case["Lot Number"],
                             "Evidence Item": item, "Source System": system,
                             "Source Record": f"{case['Source Record']}-E{i + 1}",
                             "Status": "Pending" if pending else "Verified",
                             "Owner": "Engineering" if i == 3 else case["Owner"],
                             "Verified At": "Not yet verified" if pending else "2026-10-26 07:30 UTC",
                             "Finding": "Awaiting approved investigation conclusion" if pending and i == 2 else
                             "Approved certificate not yet attached" if pending else "Record available and reviewed"})
    decisions = []
    for case in exceptions:
        for n, (question, detail) in enumerate([
            ("Why this surfaced", case["Rule"]), ("What is known", case["Summary"]),
            ("What remains uncertain", case["Uncertainty"]), ("Operational impact", case["Impact"]),
            ("Recommended next step", case["Recommendation"]),
        ]):
            decisions.append({"Exception ID": case["Exception ID"], "Sequence": n + 1,
                              "Question": question, "Detail": detail, "Basis": case["Source Record"],
                              "Accountable Owner": case["Owner"], "As Of": AS_OF})
    options = [
        {"Exception ID": "QC-001", "Option": "Prioritise investigation", "Trade-off": "Maintains the quality hold; may shorten the investigation path but does not guarantee release.", "Owner": "Elena Rossi", "Recommended": True},
        {"Exception ID": "QC-001", "Option": "Assess alternate supply", "Trade-off": "May protect EU supply; availability, qualification and market approval must be checked.", "Owner": "Supply Planning", "Recommended": True},
        {"Exception ID": "QC-001", "Option": "Retain current plan", "Trade-off": "No resource change; retains the modelled 7-day supply gap.", "Owner": "Site Quality", "Recommended": False},
        {"Exception ID": "QC-002", "Option": "Reassess failed CAPA", "Trade-off": "Requires microbiology and manufacturing review; avoids repeating an unproven intervention.", "Owner": "Marco Bianchi", "Recommended": True},
        {"Exception ID": "QC-003", "Option": "Retrieve and verify certificate", "Trade-off": "Engineering must verify the approved record before the review; no instrument failure is inferred.", "Owner": "Sofia Weber", "Recommended": True},
    ]
    history = [
        {"Exception ID": "QC-001", "Date": "2026-03-14", "Record": "OOS-2026-0128", "Finding": "Related low assay; mixing variability investigated", "Outcome": "CAPA implemented; effectiveness not established for this lot"},
        {"Exception ID": "QC-001", "Date": "2026-07-22", "Record": "OOS-2026-0296", "Finding": "Second related low-assay observation", "Outcome": "Investigation closed; recurrence review now required"},
        {"Exception ID": "QC-002", "Date": "2026-09-18", "Record": "CAPA-2026-0204", "Finding": "Cleaning intervention effectiveness check", "Outcome": "Failed; repeat excursions remain under investigation"},
        {"Exception ID": "QC-003", "Date": "2026-10-25", "Record": "PACK-2026-1092", "Finding": "Release-pack review", "Outcome": "Calibration evidence requested from Engineering"},
    ]
    return {"exceptions": exceptions, "signals": signals, "observations": trends,
            "evidence": evidence, "decision_context": decisions, "decision_options": options, "history": history}


def table(name: str) -> list[dict[str, Any]]:
    from central_reporting_domain_gsq_quality import qc_analytics

    datasets = {**build(), **qc_analytics.build()}
    if name not in datasets:
        raise ValueError(f"unknown QC showcase dataset: {name}")
    return [dict(row) for row in datasets[name]]
