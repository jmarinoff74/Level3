"""Deterministic synthetic QC operations, reconciled from test-level records.

One row in lab_tests is one test, not a lot. The last calendar month is
partial through 25 October 2026. These invented patterns support a demo,
not conclusions about the real sites or products named here.
"""

from __future__ import annotations

import calendar
import random
from collections import defaultdict
from datetime import date, timedelta
from functools import lru_cache
from typing import Any

TODAY = date(2026, 10, 26)
SITES = ("Rieti", "Pisa", "Vienna", "Neuchatel", "Singen", "Los Angeles")
PRODUCTS = ("ENTYVIO", "GAMMAGARD", "TAKHZYRO", "ADYNOVATE", "NINLARO", "ALUNBRIG")
TESTS = (("Assay", "Chemistry", 48), ("Dissolution", "Chemistry", 36),
         ("Bioburden", "Microbiology", 96), ("Endotoxin", "Microbiology", 24))
MONTHS = tuple(f"{2025 + (10 + i) // 12}-{(10 + i) % 12 + 1:02}" for i in range(12))


def _rate(numerator: int, denominator: int) -> float | None:
    return round(100 * numerator / denominator, 2) if denominator else None


@lru_cache(maxsize=1)
def build() -> dict[str, list[dict[str, Any]]]:
    rng = random.Random(20261026)
    tests: list[dict[str, Any]] = []
    instruments: list[dict[str, Any]] = []
    for site_index, site in enumerate(SITES):
        for month_index, month in enumerate(MONTHS):
            year, month_number = map(int, month.split("-"))
            last_day = 25 if month == "2026-10" else calendar.monthrange(year, month_number)[1]
            # Rieti deteriorates in Q3; Pisa has recurrent microbiology pressure;
            # Vienna recovers after spring. Unequal volume makes weighting matter.
            pressure = (0.06 + max(0, month_index - 6) * 0.045 if site == "Rieti" else
                        0.13 if site == "Pisa" else max(0.025, 0.13 - month_index * 0.012)
                        if site == "Vienna" else 0.035 + site_index * 0.004)
            for lot_index in range(22 + site_index * 3 + (month_index % 3) * 2):
                sample_day = 1 + lot_index % last_day
                sampled = date(year, month_number, sample_day)
                lot = f"{site[:3].upper()}-{year % 100}-{month_number:02}{lot_index + 1:03}"
                for test_index, (test_type, department, target) in enumerate(TESTS):
                    test_id = f"TEST-{site_index + 1}-{month.replace('-', '')}-{lot_index + 1:03}-{test_index + 1}"
                    elapsed = round(target * rng.uniform(0.38, 1.05 + pressure * 5), 1)
                    hold = month_index >= 10 and rng.random() < pressure * 0.7
                    finish = sampled + timedelta(days=max(1, int(elapsed / 24 + 0.999)))
                    complete = finish < TODAY and not hold
                    status = "Completed" if complete else rng.choice(("In progress", "Awaiting review", "On hold"))
                    oos = complete and rng.random() < pressure * (0.6 if test_type in ("Assay", "Bioburden") else 0.3)
                    oot = complete and not oos and rng.random() < pressure * 0.5
                    age_hours = (TODAY - sampled).days * 24
                    tests.append({
                        "Test ID": test_id, "Lot Number": lot, "Site": site, "Product": PRODUCTS[site_index],
                        "Month": month, "Sample Date": sampled.isoformat(), "Test Type": test_type,
                        "Department": department, "Shift": rng.choice(("Day", "Evening", "Night")),
                        "Status": status, "Outcome": "OOS" if oos else "OOT" if oot else "Within specification" if complete else "Pending",
                        "Lot Status": "Quality hold" if oos or status == "On hold" else "Awaiting disposition" if complete else "Testing",
                        "Completed Date": finish.isoformat() if complete else None,
                        "Turnaround Hours": elapsed if complete else None, "Target Hours": target,
                        "Age Hours": age_hours if not complete else None,
                        "On Time": complete and elapsed <= target,
                        "Overdue": not complete and age_hours > target,
                        "Right First Time": complete and not (oos or oot) and rng.random() > pressure,
                        "Instrument ID": f"{site[:3].upper()}-{'HPLC' if department == 'Chemistry' else 'MIC'}-{lot_index % 4 + 1:02}",
                        "Analyst ID": f"AN-{site_index + 1}-{lot_index % 9 + 1:02}",
                        "Exception ID": None,
                    })
        for department, prefix in (("Chemistry", "HPLC"), ("Microbiology", "MIC")):
            for index in range(1, 5):
                instruments.append({
                    "Instrument ID": f"{site[:3].upper()}-{prefix}-{index:02}", "Site": site,
                    "Department": department, "Instrument Type": "HPLC" if prefix == "HPLC" else "Microbiology workstation",
                    "Calibration Due": (TODAY + timedelta(days=index * 13 - (20 if site == "Pisa" else 0))).isoformat(),
                    "Owner": f"{site} Engineering", "Qualification": "Qualified",
                    "Certificate State": "Pending verification" if site == "Vienna" and index == 2 and prefix == "HPLC" else "Verified",
                })

    # Explicit links from operational tests to the existing exception cases.
    for case_id, site, lot, test_type, outcome, status, instrument in [
        ("QC-001", "Rieti", "RIE-26-0417", "Assay", "OOS", "Completed", "RIE-HPLC-01"),
        ("QC-002", "Pisa", "PIS-26-0821", "Bioburden", "Pending", "On hold", "PIS-MIC-02"),
        ("QC-003", "Vienna", "VIE-26-1092", "Assay", "Within specification", "Completed", "VIE-HPLC-02"),
    ]:
        tests.append({
            "Test ID": f"TEST-{case_id}", "Lot Number": lot, "Site": site,
            "Product": PRODUCTS[SITES.index(site)], "Month": "2026-10", "Sample Date": "2026-10-23",
            "Test Type": test_type, "Department": "Microbiology" if test_type == "Bioburden" else "Chemistry",
            "Shift": "Day", "Status": status, "Outcome": outcome,
            "Lot Status": "Awaiting disposition" if case_id == "QC-003" else "Quality hold",
            "Completed Date": "2026-10-25" if case_id == "QC-001" else "2026-10-24" if status == "Completed" else None,
            "Turnaround Hours": 56.0 if case_id == "QC-001" else 30.0 if status == "Completed" else None,
            "Target Hours": 48 if test_type == "Assay" else 96,
            "Age Hours": None if status == "Completed" else 72, "On Time": case_id == "QC-003",
            "Overdue": status != "Completed" and test_type == "Assay", "Right First Time": case_id == "QC-003",
            "Instrument ID": instrument, "Analyst ID": f"AN-{SITES.index(site) + 1}-01", "Exception ID": case_id,
        })

    # Lot disposition is shared by its tests; a passing assay cannot clear
    # a sibling test's hold or unfinished testing.
    lots: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for test in tests:
        lots[(test["Site"], test["Lot Number"])].append(test)
    for lot_tests in lots.values():
        disposition = ("Quality hold" if any(r["Lot Status"] == "Quality hold" for r in lot_tests)
                       else "Awaiting disposition" if all(r["Status"] == "Completed" for r in lot_tests)
                       else "Testing")
        for test in lot_tests:
            test["Lot Status"] = disposition

    monthly: list[dict[str, Any]] = []
    turnaround: list[dict[str, Any]] = []
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for test in tests:
        groups[(test["Site"], test["Month"])].append(test)
    for (site, month), bucket in groups.items():
        complete = [r for r in bucket if r["Status"] == "Completed"]
        on_time = sum(r["On Time"] for r in complete)
        rft = sum(r["Right First Time"] for r in complete)
        monthly.append({
            "Site": site, "Month": month, "Tests": len(bucket), "Completed Tests": len(complete),
            "Open Tests": len(bucket) - len(complete), "Overdue Tests": sum(r["Overdue"] for r in bucket),
            "On Time Tests": on_time, "Late Completed Tests": len(complete) - on_time,
            "OOS Tests": sum(r["Outcome"] == "OOS" for r in bucket),
            "OOT Tests": sum(r["Outcome"] == "OOT" for r in bucket),
            "RFT Tests": rft, "On Time %": _rate(on_time, len(complete)), "RFT %": _rate(rft, len(complete)),
            "Period State": "Partial through 25 Oct" if month == "2026-10" else "Complete month",
        })
        for test_type, department, target in TESTS:
            rows = [r for r in bucket if r["Test Type"] == test_type]
            done = [r for r in rows if r["Status"] == "Completed"]
            hours = [r["Turnaround Hours"] for r in done]
            turnaround.append({
                "Site": site, "Month": month, "Test Type": test_type, "Department": department,
                "Tests": len(rows), "Completed Tests": len(done), "Open Tests": len(rows) - len(done),
                "Overdue Tests": sum(r["Overdue"] for r in rows),
                "Total Turnaround Hours": round(sum(hours), 1),
                "Average Turnaround Hours": round(sum(hours) / len(hours), 2) if hours else None,
                "Target Hours": target, "On Time Tests": sum(r["On Time"] for r in done),
            })

    em = []
    for site_index, site in enumerate(SITES):
        for week in range(52):
            sampled = TODAY - timedelta(days=1 + (51 - week) * 7)
            for room_index, room in enumerate(("Suite A", "Suite B", "Filling", "Preparation")):
                for sample_type in ("Active air", "Surface"):
                    pressure = site == "Pisa" and room == "Suite B" and week >= 36
                    count = rng.randint(4, 10) if pressure and week % 3 == 0 else rng.choices([0, 1, 2, 3, 4, 6], [35, 28, 18, 10, 7, 2])[0]
                    em.append({
                        "Reading ID": f"EM-{site_index + 1}-{week + 1:02}-{room_index + 1}-{sample_type[0]}",
                        "Site": site, "Room": room, "Sample Type": sample_type, "Sample Date": sampled.isoformat(),
                        "Week": sampled.isoformat(), "Month": sampled.strftime("%Y-%m"),
                        "CFU": count, "Alert Limit": 3, "Action Limit": 5,
                        "Excursions": int(count > 5), "Alerts": int(3 < count <= 5),
                        "Status": "Action excursion" if count > 5 else "Alert" if count > 3 else "Within limits",
                        "Organism": "Identification pending" if count > 5 else "Not identified" if count else "No growth",
                        "Exception ID": None, "Limit Basis": "Illustrative site limits; not a regulatory standard",
                    })
    em.append({**em[0], "Reading ID": "EM-2026-0821", "Site": "Pisa", "Room": "Suite B",
               "Sample Type": "Active air", "Sample Date": "2026-10-25", "Week": "2026-10-25", "Month": "2026-10",
               "CFU": 8, "Status": "Action excursion", "Organism": "Identification pending", "Exception ID": "QC-002"})
    em[-1].update({"Excursions": 1, "Alerts": 0})

    capa = []
    for site_index, site in enumerate(SITES):
        for index in range(30):
            opened = TODAY - timedelta(days=30 + index * 10)
            due = opened + timedelta(days=45)
            closed = index % 5 not in (0, 1) or index > 8
            capa.append({
                "CAPA ID": "CAPA-2026-0204" if site == "Pisa" and index == 7 else f"CAPA-{site[:3].upper()}-2026-{index + 1:03}", "Site": site,
                "Root Cause Category": "Environmental control" if site == "Pisa" and index == 7 else
                    ("Method robustness", "Environmental control", "Training", "Equipment", "Documentation")[index % 5],
                "Opened Date": opened.isoformat(), "Month": opened.strftime("%Y-%m"), "Due Date": due.isoformat(),
                "Status": "Closed" if closed else "Implementation" if index % 2 else "Effectiveness review",
                "Days Overdue": max(0, (TODAY - due).days) if not closed else 0,
                "Effectiveness Outcome": "Fail" if closed and site in ("Rieti", "Pisa") and index % 7 == 0 else "Pass" if closed else "Not yet assessed",
                "Owner": f"{site} Quality", "Exception ID": "QC-002" if site == "Pisa" and index == 7 else None,
            })

    uptime = []
    for instrument in instruments:
        for index, month in enumerate(MONTHS):
            planned = 144 if month == "2026-10" else 176
            lost = rng.randint(0, 9) + (24 if instrument["Site"] == "Rieti" and index >= 9 else 0)
            uptime.append({
                "Instrument ID": instrument["Instrument ID"], "Site": instrument["Site"],
                "Department": instrument["Department"], "Month": month,
                "Planned Hours": planned, "Downtime Hours": lost, "Available Hours": planned - lost,
                "Availability %": round(100 * (planned - lost) / planned, 2),
                "Primary Downtime Reason": "Unplanned maintenance" if lost > 12 else "Calibration" if lost else "None",
            })
    network = []
    for month in MONTHS:
        rows = [r for r in monthly if r["Month"] == month]
        counts = {key: sum(r[key] for r in rows) for key in (
            "Tests", "Completed Tests", "Open Tests", "Overdue Tests", "On Time Tests",
            "Late Completed Tests", "OOS Tests", "OOT Tests", "RFT Tests")}
        network.append({"Month": month, **counts,
                        "On Time %": _rate(counts["On Time Tests"], counts["Completed Tests"]),
                        "RFT %": _rate(counts["RFT Tests"], counts["Completed Tests"]),
                        "Period State": rows[0]["Period State"]})
    return {"lab_tests": tests, "quality_monthly": monthly, "network_monthly": network, "turnaround_monthly": turnaround,
            "em_readings": em, "capa_actions": capa, "instruments": instruments, "instrument_monthly": uptime}
