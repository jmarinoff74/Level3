"""Bind an extracted PBIX to a domain's datasets: the BYOP mapping step.

A PBIX names its own tables, columns and measures. This decides which domain
dataset each table is, which dataset column each column is, and which governed
measure each measure is, then turns every visual into the query plan My Reports
runs. Rules follow the orchestrator's BYOP planner (before it stopped at the L3
check) and the reporting MCP playbook's chart table:

- A visual reads one dataset. A chart reads one category and optional series;
  combo charts keep separate column and line values. A card reads one value;
  a table keeps the fields that resolve and
  names the others.
- A visual type the chart table does not list gets no widget and is flagged.
- Report, page and visual filters become fixed filters where their condition is
  one the query contract can express; any other is listed, never dropped quietly.

The user's choices on the BYOP page (``overrides``) always win over the
automatic match.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from central_reporting_agent.reports import grid, measure_agent, measures, widgets
from central_reporting_agent.reports.pbir.report import is_auto_table

# The reporting MCP playbook's "Charts, one for one" table.
_WIDGETS: dict[str, tuple[str, str]] = {
    **{t: ("TABLE", "EXACT") for t in ("tableEx", "pivotTable", "table", "matrix")},
    **{t: ("KPI_CARD", "EXACT") for t in ("card", "cardVisual", "multiRowCard", "kpi")},
    **{t: ("BAR_CHART", "EXACT") for t in ("columnChart", "clusteredColumnChart")},
    **{t: ("BAR_CHART", "EXACT") for t in ("barChart", "clusteredBarChart")},
    **{
        t: ("STACKED_BAR_CHART", "EXACT")
        for t in (
            "stackedColumnChart",
            "hundredPercentStackedColumnChart",
            "stackedBarChart",
            "hundredPercentStackedBarChart",
        )
    },
    **{t: ("LINE_CHART", "EXACT") for t in ("lineChart", "areaChart", "stackedAreaChart")},
    **{t: ("PIE_CHART", "EXACT") for t in ("pieChart", "donutChart")},
    **{t: ("COMBO_CHART", "EXACT") for t in ("lineClusteredColumnComboChart", "lineStackedColumnComboChart")},
}
_HORIZONTAL = frozenset({"barChart", "clusteredBarChart", "stackedBarChart", "hundredPercentStackedBarChart"})
_SERIES_ROLES = frozenset({"Series", "Legend"})
_VALUE_ROLES = frozenset({"Y", "Y2", "Values", "Data", "Value", "Fields"})
_AGGREGATES = {
    "SUM": "sum",
    "AVG": "avg",
    "MIN": "min",
    "MAX": "max",
    "COUNT": "count",
    "COUNT_NON_NULL": "count",
    "DISTINCT_COUNT": "count_distinct",
}
_COMPARISONS = {"EQ": "eq", "GT": "gt", "GTE": "gte", "LT": "lt", "LTE": "lte"}
MIN_TABLE_SCORE = 0.5
TABLE_ROW_LIMIT = 200
CHART_GROUP_LIMIT = 200


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9%]", "", name.lower())


def field_key(table: str, name: str) -> str:
    return f"{table}.{name}"


@dataclass(frozen=True)
class Catalog:
    """What the domain offers: dataset columns (those loaded so far), every dataset
    name a table may map to, and the governed measures, when the domain has any."""

    columns: Mapping[str, Mapping[str, str]]
    measures: Sequence[Mapping[str, Any]]
    datasets: Sequence[str] = ()

    def names(self) -> Sequence[str]:
        return self.datasets or tuple(self.columns)

    def measure(self, measure_id: str | None) -> Mapping[str, Any] | None:
        if measure_id and measure_id.count("|") == 2:
            return column_measure(measure_id)
        return next((m for m in self.measures if m["id"] == measure_id), None)

    def column(self, dataset: str | None, name: str) -> str | None:
        wanted = norm(name)
        return next((c for c in self.columns.get(dataset or "", {}) if norm(c) == wanted), None)


def column_measure(measure_id: str) -> dict[str, Any] | None:
    """A measure the user built in BYOP from one column: ``agg|dataset|column`` (column ``*`` counts rows)."""
    agg, dataset, column = measure_id.split("|")
    if agg not in ("count", "sum", "avg", "min", "max") or not dataset or not column:
        return None
    label = "Count of rows" if column == "*" else f"{ {'avg': 'Average'}.get(agg, agg.title()) } of {column}"
    return {
        "id": measure_id,
        "label": label,
        "dataset": dataset,
        "kind": "simple",
        "column": column,
        "agg": agg,
        "format": "number",
    }


@dataclass
class FieldMapping:
    tables: dict[str, dict[str, Any]] = field(default_factory=dict)
    columns: dict[str, dict[str, Any]] = field(default_factory=dict)
    measures: dict[str, dict[str, Any]] = field(default_factory=dict)


def _data_visuals(extraction: Mapping[str, Any]) -> Iterable[tuple[dict[str, Any], dict[str, Any]]]:
    for page in extraction["pages"]:
        for visual in page["visuals"]:
            if visual["category"] in ("DATA", "FILTER") and not visual.get("hidden"):
                yield page, visual


def data_fields(visual: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The roles required to draw the visual. The renderer does not import Power BI tooltips."""
    return [field for field in visual["fields"] if str(field.get("role") or "").casefold() not in {"tooltip", "tooltips"}]


def filter_fields(extraction: Mapping[str, Any]) -> Iterable[dict[str, Any]]:
    groups = [extraction.get("filters", [])] + [p["filters"] for p in extraction["pages"]]
    groups += [v["filters"] for p in extraction["pages"] for v in p["visuals"]]
    for filters in groups:
        for item in filters:
            yield from _condition_fields(item.get("condition") or {})


def _condition_fields(condition: Mapping[str, Any]) -> Iterable[dict[str, Any]]:
    if isinstance(condition.get("field"), dict):
        yield condition["field"]
    for item in condition.get("fields") or []:
        if isinstance(item, dict):
            yield item
    of = condition.get("of")
    for child in of if isinstance(of, list) else [of] if isinstance(of, dict) else []:
        yield from _condition_fields(child)


def _snapshot_refresh_columns(extraction: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    labels: dict[str, dict[str, str]] = extraction.get("snapshot_refresh") or {}
    if not labels:
        return {}
    excluded = {ref["table"] for ref in filter_fields(extraction)}
    for rel in extraction.get("relationships") or []:
        if rel.get("active", True):
            excluded.update((rel.get("from_table"), rel.get("to_table")))
    for _page, visual in _data_visuals(extraction):
        fields = data_fields(visual)
        is_card = _WIDGETS.get(visual["type"], (None, "NONE"))[0] == "KPI_CARD"
        if is_card and len(fields) == 1 and fields[0].get("aggregation") in (None, "MIN", "MAX"):
            continue
        excluded.update(field["table"] for field in fields)
    return {table: columns for table, columns in labels.items() if table not in excluded}


def _match_measure(name: str, dataset: str | None, catalog: Catalog) -> str | None:
    wanted = norm(name)
    candidates = [
        m
        for m in catalog.measures
        if wanted in {norm(m["label"]), norm(m["id"]), *(norm(s) for s in m.get("synonyms", ()))}
    ]
    preferred = [m for m in candidates if m["dataset"] == dataset] or candidates
    return preferred[0]["id"] if preferred else None


def auto_map(
    extraction: Mapping[str, Any], catalog: Catalog, overrides: Mapping[str, Any] | None = None
) -> FieldMapping:
    """Match every table, column and measure the report uses; user overrides win.

    With a ``match`` (``match_report_to_l3``) in the extraction, tables follow its
    candidates and columns its matched pairs; otherwise both match by name and
    column overlap. Without governed measures, a measure is read from its DAX.
    """
    overrides = overrides or {}
    by_name = {m["name"]: m for m in extraction.get("measures") or []}
    used: dict[str, dict[str, set[str]]] = {}

    def use(table: str, kind: str, name: str) -> None:
        used.setdefault(table, {"COLUMN": set(), "MEASURE": set()})[kind].add(name)

    dax: dict[str, dict[str, Any] | None] = {}
    for _page, visual in _data_visuals(extraction):
        for f in data_fields(visual):
            use(f["table"], f["kind"], f["name"])
            if f["kind"] == "MEASURE" and not catalog.measures and f["name"] not in dax:
                spec = dax[f["name"]] = measures.read(f["name"], by_name)
                for table, column in measures.referenced_columns(spec):
                    use(table, "COLUMN", column)
                for table in measures.referenced_tables(spec):  # COUNTROWS reads a table with no column
                    used.setdefault(table, {"COLUMN": set(), "MEASURE": set()})
    for f in filter_fields(extraction):
        use(f["table"], f.get("kind") or "COLUMN", f["name"])

    match = extraction.get("match") or None
    readings = {r["name"]: r for r in extraction.get("measure_readings") or [] if r.get("name")}
    table_overrides = overrides.get("tables", {})
    calendars = {table for table in used if table_not_in_l3(extraction, table) == "it is a Power BI calendar column"}
    snapshots = _snapshot_refresh_columns(extraction)
    result = FieldMapping()
    for table, names in used.items():
        if table in snapshots and table not in table_overrides:
            result.tables[table] = {"dataset": None, "score": None, "source": "auto", "snapshot_refresh": True}
        elif table in calendars and table not in table_overrides:
            result.tables[table] = {"dataset": None, "score": None, "source": "auto"}
        elif match is not None:
            result.tables[table] = _table_from_match(table, match, catalog, table_overrides)
        else:
            result.tables[table] = _table_choice(table, names, catalog, table_overrides)
    for table, names in used.items():
        # A table only measures live in (Power BI's "_Measures") holds no data to map.
        result.tables[table]["columns_used"] = len(names["COLUMN"])
    resolved = extraction.get("table_readings") or {}
    for table, choice in result.tables.items():
        if table not in calendars and not choice.get("snapshot_refresh"):
            _apply_table_reading(choice, resolved.get(table), catalog)
    links = _links(extraction, result, catalog, match, set(table_overrides), resolved)
    for table, names in used.items():
        dataset = result.tables[table]["dataset"]
        paired = _matched_columns(table, dataset, match) if match is not None else {}
        reading = resolved.get(table) or {}
        # Column pairs count on the table the mapping settled on; an unsure column is null in the answer.
        agent_pairs = reading.get("columns", {}) if dataset and reading.get("dataset") == dataset else {}
        for name in sorted(names["COLUMN"]):
            key = field_key(table, name)
            if result.tables[table].get("snapshot_refresh") and key not in overrides.get("columns", {}):
                result.columns[key] = {"column": None, "source": "auto", "snapshot_label": snapshots[table].get(name)}
                continue
            if key not in overrides.get("columns", {}) and (linked := _through_link(table, name, links)):
                result.columns[key] = linked
                continue
            if key in overrides.get("columns", {}):
                target = overrides["columns"][key]
                result.columns[key] = {
                    "column": target if catalog.column(dataset, target or "") else None,
                    "source": "user",
                }
            else:
                if (by_agent := catalog.column(dataset, agent_pairs.get(name) or "")) and not paired.get(name):
                    result.columns[key] = {"column": by_agent, "source": "agent"}
                    continue
                found = paired.get(name)
                column = catalog.column(dataset, found) if found else None
                if column is None and re.search(r"refresh", name, re.I):
                    # A Power BI refresh stamp reads as the time the data was last loaded.
                    column = catalog.column(dataset, "latest_source_load_timestamp")
                result.columns[key] = {"column": column or catalog.column(dataset, name), "source": "auto"}
        for name in sorted(names["MEASURE"]):
            if name in overrides.get("measures", {}):
                chosen = overrides["measures"][name]
                result.measures[name] = {"measure": chosen if catalog.measure(chosen) else None, "source": "user"}
            elif (literal := measures.literal_text(str(by_name.get(name, {}).get("expression") or ""))) is not None:
                result.measures[name] = {"measure": None, "spec": None, "text": True, "literal": literal, "source": "auto"}
            elif catalog.measures:
                result.measures[name] = {"measure": _match_measure(name, dataset, catalog), "source": "auto"}
            else:
                spec = _bind_dax(name, dax.get(name), result, catalog)
                reading = readings.get(name) if spec is None else None
                if reading is not None and (checked := measure_agent.validate(reading, catalog.columns)):
                    # Read by the model and checked against L3: answered, but approximate.
                    result.measures[name] = {
                        "measure": None,
                        "spec": None if checked["kind"] == "text" else checked,
                        "text": checked["kind"] == "text",
                        "note": checked["note"],
                        "source": "agent",
                    }
                else:
                    result.measures[name] = {
                        "measure": None,
                        "spec": spec,
                        "source": "auto",
                        "note": str((reading or {}).get("explanation") or "") or None,
                        # The model read the DAX and found no single L3 query that gives the same number.
                        "beyond_one_query": spec is None and (reading or {}).get("kind") == "unsupported",
                    }
    return result


_PERIOD_WORDS = (
    ("day", "day"),
    ("date", "day"),
    ("week", "week"),
    ("month", "month"),
    ("quarter", "quarter"),
    ("qtr", "quarter"),
    ("year", "year"),
)
_NOT_A_PERIOD = frozenset({"of", "weekday", "sort", "index", "offset"})


def _apply_table_reading(choice: dict[str, Any], reading: Mapping[str, Any] | None, catalog: Catalog) -> None:
    """A table the resolver worked out through the Databricks MCP: mapped when it is sure, else suggested."""
    if not reading or choice.get("source") != "auto":
        return
    dataset = reading.get("dataset")
    if not dataset or dataset not in catalog.names() or not catalog.columns.get(dataset):
        return
    if choice.get("dataset") is None:
        if reading.get("confident"):
            choice.update(
                dataset=dataset,
                source="agent",
                note=reading.get("note"),
                filters=list(reading.get("filters") or []),
            )
        else:
            choice.update(suggested=dataset, suggested_by="model", note=reading.get("note"))
    elif choice["dataset"] == dataset and reading.get("confident") and reading.get("filters"):
        choice.update(filters=list(reading["filters"]), note=reading.get("note"))
    elif choice["dataset"] != dataset and reading.get("confident"):
        choice["alternate"] = {
            "dataset": dataset,
            "columns": {
                name: found for name, column in (reading.get("columns") or {}).items()
                if column and (found := catalog.column(dataset, column))
            },
            "filters": list(reading.get("filters") or []),
        }


def _period(name: str) -> str | None:
    """The period a date table's column stands for: "Year - Month" is a month, "Day of Week" is none."""
    words = set(re.findall(r"[a-z]+", name.lower()))
    if words & _NOT_A_PERIOD:
        return None
    return next((grain for word, grain in _PERIOD_WORDS if word in words), None)


def _links(
    extraction: Mapping[str, Any],
    mapping: FieldMapping,
    catalog: Catalog,
    match: Mapping[str, Any] | None,
    chosen: set[str],
    readings: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    """Lookup tables with no dataset of their own, read through the fact table the model relates them to.

    From the orchestrator's BYOP planner: a field that is the relationship's key reads the
    fact's key column; a period of a date table (Month, Year - Month) reads the fact's date
    column grouped at that period. Prefers the relationship from the fact the report uses most.
    """
    links: dict[str, dict[str, Any]] = {}
    for rel in extraction.get("relationships") or []:
        lookup, fact = rel.get("to_table"), rel.get("from_table")
        if not rel.get("active", True) or lookup in chosen or lookup in links or rel.get("to_cardinality") == "MANY":
            continue
        if mapping.tables.get(lookup, {}).get("dataset") or not mapping.tables.get(fact, {}).get("dataset"):
            continue
        dataset = mapping.tables[fact]["dataset"]
        paired = _matched_columns(fact, dataset, match)
        key = rel["from_column"]
        reading = readings.get(fact) or {}
        verified = (
            catalog.column(dataset, (reading.get("columns") or {}).get(key) or "")
            if reading.get("dataset") == dataset and reading.get("confident") else None
        )
        column = verified or catalog.column(dataset, paired.get(key, key))
        if column is None:
            continue
        links[lookup] = {
            "dataset": dataset, "fact": fact, "key": rel["to_column"], "column": column,
            "date": catalog.columns[dataset][column] == "date",
        }
        mapping.tables[lookup] = {"dataset": dataset, "score": None, "source": "auto", "via": fact}
    return links


def _through_link(table: str, name: str, links: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    link = links.get(table)
    if link is None:
        return None
    if name == link["key"]:
        return {"column": link["column"], "source": "auto", "via": link["fact"]}
    grain = _period(name) if link["date"] else None
    if grain:
        return {"column": link["column"], "grain": grain, "source": "auto", "via": link["fact"]}
    return None


def _table_from_match(
    table: str, match: Mapping[str, Any], catalog: Catalog, overrides: Mapping[str, Any]
) -> dict[str, Any]:
    """Select a served candidate with enough matches in its described schema."""
    if table in overrides:
        chosen = overrides[table]
        freshness = _freshness_table(table, match)
        return {
            "dataset": chosen if chosen in catalog.names() else None,
            "score": None,
            "source": "user",
            "suggested": freshness,
            "suggested_by": "refresh" if freshness else None,
        }
    entry = next((t for t in match.get("tables") or [] if t.get("pbix_table") == table), None)
    candidates = (entry or {}).get("candidates") or []
    if not candidates:
        freshness = _freshness_table(table, match)
        return {
            "dataset": None,
            "score": 0.0,
            "source": "auto",
            "suggested": freshness,
            "suggested_by": "refresh" if freshness else None,
        }
    names = set(catalog.names())
    report_tables = {t.get("l3_table") for t in (match.get("report_match") or {}).get("l3_tables") or []}
    for candidate in candidates:
        dataset = candidate.get("l3_table")
        if dataset not in names or not (columns := catalog.columns.get(dataset)):
            continue
        pairs = candidate.get("matched_columns") or []
        matched = len({p.get("l3") for p in pairs if p.get("l3") in columns})
        score = float(candidate.get("score") or 0) * matched / max(1, len(pairs))
        if (score >= MIN_TABLE_SCORE and matched >= 2) or (score >= 0.3 and dataset in report_tables):
            return {"dataset": dataset, "score": round(score, 2), "source": "auto", "suggested": dataset}
    top = candidates[0]
    return {
        "dataset": None,
        "score": round(float(top.get("score") or 0), 2),
        "source": "auto",
        "suggested": top.get("l3_table"),
    }


def _freshness_table(table: str, match: Mapping[str, Any]) -> str | None:
    """A Power BI refresh stamp (Power Query DateTime.LocalNow) has no L3 table; the report's
    source-freshness table holds when the data was last loaded instead."""
    if not re.search(r"refresh", table, re.I):
        return None
    report_tables = [t.get("l3_table") or "" for t in (match.get("report_match") or {}).get("l3_tables") or []]
    return next((t for t in report_tables if "freshness" in t), None)


def _matched_columns(table: str, dataset: str | None, match: Mapping[str, Any] | None) -> dict[str, str]:
    entry = next((t for t in (match or {}).get("tables") or [] if t.get("pbix_table") == table), None)
    for candidate in (entry or {}).get("candidates") or []:
        if candidate.get("l3_table") == dataset:
            return {str(c["pbix"]): str(c["l3"]) for c in candidate.get("matched_columns") or [] if c.get("pbix")}
    return {}


def _bind_part(part: Mapping[str, Any], mapping: FieldMapping, catalog: Catalog) -> dict[str, Any] | None:
    dataset = mapping.tables.get(part["table"], {}).get("dataset")
    if dataset is None:
        return None
    column = "*"
    if part.get("column"):
        column = mapping.columns.get(field_key(part["table"], part["column"]), {}).get("column")
        if column is None:
            return None
    filters = []
    for f in part.get("filters", []):
        if mapping.tables.get(f["table"], {}).get("dataset") != dataset:
            return None
        target = mapping.columns.get(field_key(f["table"], f["column"]), {}).get("column")
        if target is None:
            return None
        filters.append({"column": target, "op": f["op"], "value": f["value"]})
    return {"dataset": dataset, "column": column, "agg": part["agg"], "filters": filters}


def _bind_dax(
    name: str, spec: Mapping[str, Any] | None, mapping: FieldMapping, catalog: Catalog
) -> dict[str, Any] | None:
    """A read DAX measure on mapped tables and columns, as a value the report service runs."""
    if not spec:
        return None
    percent = bool(re.search(r"%|\bpct\b|\brate\b|percent", name, re.I))
    if spec["kind"] == "simple":
        part = _bind_part(spec, mapping, catalog)
        if part is None:
            return None
        return {
            "kind": "simple",
            **part,
            "format": "percent" if percent else "number",
            "approximate": bool(spec.get("approximate")),
        }
    top, bottom = _bind_part(spec["numerator"], mapping, catalog), _bind_part(spec["denominator"], mapping, catalog)
    if top is None or bottom is None or top["dataset"] != bottom["dataset"]:
        return None
    return {
        "kind": "ratio",
        "dataset": top["dataset"],
        "numerator": top,
        "denominator": bottom,
        "format": "percent" if percent else "number",
        "approximate": bool(spec.get("approximate")),
    }


def _table_choice(
    table: str, names: Mapping[str, set[str]], catalog: Catalog, overrides: Mapping[str, Any]
) -> dict[str, Any]:
    if table in overrides:
        chosen = overrides[table]
        return {"dataset": chosen if chosen in catalog.names() else None, "score": None, "source": "user"}
    best: tuple[float, str | None] = (0.0, None)
    for dataset, columns in catalog.columns.items():
        known = {norm(c) for c in columns}
        cols = names["COLUMN"]
        overlap = sum(norm(c) in known for c in cols) / len(cols) if cols else 0.0
        measures = names["MEASURE"]
        homes = [catalog.measure(_match_measure(m, dataset, catalog)) for m in measures]
        measure_hit = sum(bool(h and h["dataset"] == dataset) for h in homes) / len(measures) if measures else 0.0
        named = 1.0 if norm(table) in {norm(dataset), norm(dataset.replace("_", " "))} else 0.0
        evidence = overlap if cols else measure_hit
        score = round(0.5 * named + 0.5 * evidence, 2)
        if score > best[0]:
            best = (score, dataset)
    score, dataset = best
    return {"dataset": dataset if score >= MIN_TABLE_SCORE else None, "score": score, "source": "auto"}


# ---------------------------------------------------------------------------
# Visuals to query plans
# ---------------------------------------------------------------------------


@dataclass
class _Parts:
    dataset: str | None = None
    dims: list[str] = field(default_factory=list)
    series: list[str] = field(default_factory=list)
    values: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    grains: dict[str, str] = field(default_factory=dict)
    # The table the visual's figure comes from; an axis on another table is read here when it has the column.
    preferred: str | None = None
    conformed: list[str] = field(default_factory=list)
    join: dict[str, Any] | None = None

    def use(self, dataset: str) -> str | None:
        if self.dataset is None:
            self.dataset = dataset
            return None
        if dataset == self.dataset:
            return None
        return f"it mixes {self.dataset} and {dataset}, and one query reads one table"


def _value_from_measure(spec: Mapping[str, Any], label: str) -> dict[str, Any]:
    value = {k: v for k, v in spec.items() if k not in ("synonyms",)}
    value["label"] = label
    value["measure_id"] = spec["id"]
    return value


def _relationship_join(left: str, right: str, mapping: FieldMapping, relationships: Sequence[Mapping[str, Any]],
                       match: Mapping[str, Any] | None = None, catalog: Catalog | None = None) -> dict[str, Any] | None:
    """Only accept a single active relationship whose lookup side is one-valued."""
    if (os.getenv("BYOP_MCP_JOINS_ENABLED") or "").lower() not in ("1", "true", "yes", "on"):
        return None
    matches = []
    for rel in relationships:
        if not rel.get("active", True):
            continue
        for first, second in (("from", "to"), ("to", "from")):
            if rel.get(f"{second}_cardinality") != "ONE":
                continue
            ltable, rtable = rel.get(f"{first}_table"), rel.get(f"{second}_table")
            if mapping.tables.get(ltable, {}).get("dataset") != left or mapping.tables.get(rtable, {}).get("dataset") != right:
                continue
            lkey = mapping.columns.get(field_key(ltable, rel.get(f"{first}_column", "")), {}).get("column")
            rkey = mapping.columns.get(field_key(rtable, rel.get(f"{second}_column", "")), {}).get("column")
            if lkey and rkey:
                matches.append((lkey, rkey))
        # Two L3 products may both be derived from the same model table. A key
        # explicitly mapped to both products and marked ONE in the model is
        # stronger evidence than matching the two L3 column names alone.
        if catalog and match:
            for side in ("from", "to"):
                if rel.get(f"{side}_cardinality") != "ONE":
                    continue
                table, model_key = rel.get(f"{side}_table"), rel.get(f"{side}_column")
                if not isinstance(table, str) or not isinstance(model_key, str):
                    continue
                lkey = _matched_columns(table, left, match).get(model_key)
                rkey = _matched_columns(table, right, match).get(model_key)
                if lkey and rkey and catalog.column(left, lkey) == lkey and catalog.column(right, rkey) == rkey:
                    matches.append((lkey, rkey))
    unique = set(matches)
    if len(unique) != 1:
        return None
    lkey, rkey = unique.pop()
    return {"dataset": right, "left_key": lkey, "right_key": rkey, "columns": [], "kind": "left"}


def _linked_axis_date(
    lookup: str, dataset: str, relationships: Sequence[Mapping[str, Any]], catalog: Catalog,
    match: Mapping[str, Any] | None, mapping: FieldMapping,
) -> str | None:
    columns = set()
    for link in relationships:
        if link.get("to_table") != lookup or not link.get("active", True) or link.get("to_cardinality") == "MANY":
            continue
        fact, key = link.get("from_table"), link.get("from_column")
        if not isinstance(fact, str) or not isinstance(key, str):
            continue
        fact_table = mapping.tables.get(fact, {})
        fact_column = mapping.columns.get(field_key(fact, key), {})
        if fact_table.get("source") in ("user", "memory") or fact_column.get("source") in ("user", "memory"):
            target = fact_column.get("column") if fact_table.get("dataset") == dataset else None
        else:
            target = _matched_columns(fact, dataset, match).get(key)
            if not target and fact_table.get("dataset") == dataset:
                target = fact_column.get("column")
        column = catalog.column(dataset, target or "")
        if column and catalog.columns[dataset][column] == "date":
            columns.add(column)
    return next(iter(columns)) if len(columns) == 1 else None


def _add_field(
    parts: _Parts,
    f: Mapping[str, Any],
    kind: str,
    mapping: FieldMapping,
    catalog: Catalog,
    match: Mapping[str, Any] | None,
    relationships: Sequence[Mapping[str, Any]],
) -> str | None:
    if f["kind"] == "MEASURE":
        entry = mapping.measures.get(f["name"], {})
        if entry.get("text"):
            return f"'{f['name']}' is a text measure (a label or message), so there is nothing to chart"
        if entry.get("spec"):
            if problem := parts.use(entry["spec"]["dataset"]):
                return problem
            parts.values.append({**entry["spec"], "label": f.get("label") or f["name"]})
            return None
        measure = catalog.measure(entry.get("measure"))
        if measure is None:
            return f"measure '{f['name']}' is not mapped" + (" to a governed measure" if catalog.measures else "")
        if problem := parts.use(measure["dataset"]):
            return problem
        parts.values.append(_value_from_measure(measure, f.get("label") or f["name"]))
        return None
    table = mapping.tables.get(f["table"], {})
    table_dataset = table.get("dataset")
    entry = mapping.columns.get(field_key(f["table"], f["name"]), {})
    column = entry.get("column")
    grain = entry.get("grain")
    if preferred := parts.preferred:
        if preferred != table_dataset:
            paired = None
            automatic = entry.get("source") not in ("user", "memory") and table.get("source") not in ("user", "memory")
            if automatic:
                paired = _alternate_column(table, f["name"], preferred, f["table"], match)
                if not paired and not column and f["role"] == "Category" and (period := _period(f["name"])):
                    paired = _linked_axis_date(f["table"], preferred, relationships, catalog, match, mapping)
                    if paired:
                        grain = period
            if same := catalog.column(preferred, paired or column or ""):
                parts.conformed.append(f"{f['name']} is read from {preferred}.{same}")
                table_dataset, column = preferred, same
    if table_dataset is None:
        return f"table '{f['table']}' is not mapped to a dataset"
    if column is None:
        return f"column '{f['table']}.{f['name']}' has no dataset column"
    column_type = catalog.columns.get(table_dataset, {}).get(column)
    if parts.dataset and table_dataset != parts.dataset:
        join = parts.join or _relationship_join(parts.dataset, table_dataset, mapping, relationships, match, catalog)
        if join and join["dataset"] == table_dataset:
            if column not in join["columns"]:
                join["columns"].append(column)
            parts.join = join
            column = f"right__{column}"
            table_dataset = parts.dataset
    if problem := parts.use(table_dataset):
        return problem
    if grain:
        # A date table's period, read from the fact's date column: the first field on it sets the grain.
        parts.grains.setdefault(column, grain)
    aggregation = f.get("aggregation")
    if aggregation:
        agg = _AGGREGATES.get(aggregation)
        if agg is None:
            return f"the query contract cannot compute {aggregation.lower()} of '{f['name']}'"
        numeric = column_type == "number"
        if agg in ("sum", "avg") and not numeric:
            return f"'{column}' is not a number, so it cannot be {'summed' if agg == 'sum' else 'averaged'}"
        label = f"{agg.replace('_', ' ').capitalize()} of {f['name']}"
        parts.values.append(
            {
                "kind": "simple",
                "column": column,
                "agg": agg,
                "label": label,
                "format": (
                    "date" if column_type == "date" and agg in ("min", "max")
                    else "hours" if "hour" in column.lower() and agg == "avg"
                    else "number"
                ),
                "dataset": table_dataset,
            }
        )
        return None
    if f["role"] in _SERIES_ROLES:
        parts.series.append(column)
    elif kind == "KPI_CARD" and f["role"] in _VALUE_ROLES:
        # A card on a bare column shows Power BI's default summary: the latest date, the sum of a number, a count.
        agg, word = {"date": ("max", "Latest"), "number": ("sum", "Sum of")}.get(
            column_type or "", ("count", "Count of")
        )
        parts.values.append(
            {
                "kind": "simple",
                "column": column,
                "agg": agg,
                "label": f"{word} {f['name']}",
                "format": "date" if column_type == "date" else "number",
                "dataset": table_dataset,
            }
        )
    else:
        parts.dims.append(column)
    return None


def _fixed_filters(
    groups: Sequence[tuple[str, Sequence[Mapping[str, Any]]]],
    dataset: str | None,
    mapping: FieldMapping,
    catalog: Catalog,
    match: Mapping[str, Any] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]], int | None]:
    """Report, page and visual filters as query filters; the rest are named with a reason."""
    applied: list[dict[str, Any]] = []
    ignored: list[dict[str, str]] = []
    top_n: int | None = None

    def resolve(ref: Any) -> str | None:
        column = _column_for(ref, dataset, mapping)
        if column or not dataset or not isinstance(ref, Mapping) or ref.get("kind") == "MEASURE":
            return column
        table, name = ref.get("table"), ref.get("name")
        if not isinstance(table, str) or not isinstance(name, str):
            return None
        choices = (mapping.tables.get(table, {}), mapping.columns.get(field_key(table, name), {}))
        if any(choice.get("source") in ("user", "memory") for choice in choices):
            return None
        paired = _alternate_column(choices[0], name, dataset, table, match)
        return catalog.column(dataset, paired) if paired else None

    for scope, filters in groups:
        for item in filters:
            if item.get("scope") == "SLICER":
                continue  # a slicer's pick is its filter's default, not a fixed filter
            condition = item.get("condition") or {}
            if condition.get("op") == "VISUAL_TOP_N" and isinstance(condition.get("count"), int):
                top_n = condition["count"]
                continue
            converted, reason = _convert(condition, dataset, mapping, resolve)
            if converted is None:
                ignored.append({"scope": scope, "reason": reason or "not supported"})
            else:
                applied.extend(converted)
    return applied, ignored, top_n


def _column_for(field_ref: Any, dataset: str | None, mapping: FieldMapping) -> str | None:
    if not isinstance(field_ref, dict) or field_ref.get("kind") == "MEASURE":
        return None
    table, name = field_ref.get("table"), field_ref.get("name")
    if not isinstance(table, str) or not isinstance(name, str) or mapping.tables.get(table, {}).get("dataset") != dataset:
        return None
    return mapping.columns.get(field_key(table, name), {}).get("column")


def _convert(
    condition: Mapping[str, Any], dataset: str | None, mapping: FieldMapping,
    resolve: Callable[[Any], str | None] | None = None,
) -> tuple[list[dict[str, Any]] | None, str | None]:
    op = condition.get("op")

    def column_for(ref: Any) -> str | None:
        return resolve(ref) if resolve is not None else _column_for(ref, dataset, mapping)

    if op == "AND":
        out: list[dict[str, Any]] = []
        for child in condition.get("of") or []:
            converted, reason = _convert(child, dataset, mapping, resolve)
            if converted is None:
                return None, reason
            out.extend(converted)
        return out, None
    if op == "IN" and len(condition.get("fields") or []) == 1:
        column = column_for(condition["fields"][0])
        if column is None:
            return None, "its field is not in this visual's dataset"
        values = [row[0] for row in condition.get("values") or [] if row]
        return [{"column": column, "op": "in", "value": values}], None
    inner = condition.get("of")
    if op == "NOT" and isinstance(inner, Mapping):
        if inner.get("op") == "IN" and len(inner.get("fields") or []) == 1:
            column = column_for(inner["fields"][0])
            if column is None:
                return None, "its field is not in this visual's dataset"
            return [{"column": column, "op": "ne", "value": row[0]} for row in inner.get("values") or [] if row], None
        if inner.get("op") == "EQ" and not isinstance(inner.get("value"), dict):
            column = column_for(inner.get("field"))
            if column is None:
                return None, "its field is not in this visual's dataset"
            value = inner.get("value")
            return [{"column": column, "op": "notnull" if value is None else "ne", "value": value}], None
    if op in _COMPARISONS and not isinstance(condition.get("value"), dict):
        column = column_for(condition.get("field"))
        if column is None:
            return None, "its field is not in this visual's dataset"
        value = condition.get("value")
        return [{"column": column, "op": "isnull" if op == "EQ" and value is None else _COMPARISONS[op], "value": value}], None
    if op == "BETWEEN":
        column = column_for(condition.get("field"))
        if column is None:
            return None, "its field is not in this visual's dataset"
        return [
            {"column": column, "op": "gte", "value": condition.get("low")},
            {"column": column, "op": "lte", "value": condition.get("high")},
        ], None
    if op in ("CONTAINS", "STARTS_WITH"):
        column = column_for(condition.get("field"))
        if column is None:
            return None, "its field is not in this visual's dataset"
        return [{"column": column, "op": "like", "value": condition.get("value")}], None
    return None, f"a {str(op or 'unknown').replace('_', ' ').lower()} filter cannot be expressed as a query filter"


def _order(visual: Mapping[str, Any], kind: str, parts: _Parts, mapping: FieldMapping) -> list[str]:
    order: list[str] = []
    for item in (visual.get("sort") or {}).get("fields", []):
        column = _column_for(item, parts.dataset, mapping)
        value = next((v["label"] for v in parts.values if v.get("measure_id") and v["label"] == item.get("name")), None)
        target = column if column in (*parts.dims, *parts.series) else value
        if target:
            order.append(("-" if item.get("direction") == "DESC" else "") + target)
    if order:
        return order
    if kind in ("LINE_CHART", "COMBO_CHART") and parts.dims:
        return [parts.dims[0]]
    if kind in ("BAR_CHART", "STACKED_BAR_CHART", "PIE_CHART") and parts.values:
        return [] if parts.series else ["-" + parts.values[0]["label"]]
    return []


def _table_filters(visual: Mapping[str, Any], mapping: FieldMapping, dataset: str | None) -> list[dict[str, Any]]:
    """Row filters that make an L3 table hold the same rows as the Power BI table a visual reads."""
    out: list[dict[str, Any]] = []
    for table in dict.fromkeys(f["table"] for f in visual["fields"] if f["kind"] == "COLUMN"):
        choice = mapping.tables.get(table, {})
        for source in (choice, choice.get("alternate", {})):
            if source.get("dataset") == dataset:
                out += [f for f in source.get("filters") or [] if f not in out]
    return out


def _alternate_column(
    choice: Mapping[str, Any], name: str, dataset: str, table: str, match: Mapping[str, Any] | None,
) -> str | None:
    alternate = choice.get("alternate", {})
    if alternate.get("dataset") == dataset and (column := alternate["columns"].get(name)):
        return column
    return _matched_columns(table, dataset, match).get(name)


def _figure_dataset(visual: Mapping[str, Any], mapping: FieldMapping, catalog: Catalog) -> str | None:
    """The measure's dataset or a validated alternate for an unresolved column-only visual."""
    for f in visual["fields"]:
        if f["kind"] != "MEASURE":
            continue
        entry = mapping.measures.get(f["name"], {})
        if entry.get("spec"):
            return entry["spec"]["dataset"]
        measure = catalog.measure(entry.get("measure"))
        if measure:
            return measure["dataset"]
    fields = visual["fields"]
    tables = {f["table"] for f in fields if f["kind"] == "COLUMN"}
    if len(tables) != 1 or any(f["kind"] != "COLUMN" for f in fields):
        return None
    table = next(iter(tables))
    alternate = mapping.tables.get(table, {}).get("alternate", {})
    columns = alternate.get("columns", {})
    entries = [mapping.columns.get(field_key(table, f["name"]), {}) for f in fields]
    if (
        all(f["name"] in columns for f in fields)
        and any(not entry.get("column") for entry in entries)
        and all(entry.get("source") not in ("user", "memory") for entry in entries)
    ):
        return alternate["dataset"]
    return None


def plan_visual(
    page: Mapping[str, Any],
    visual: Mapping[str, Any],
    report_filters: Sequence[Mapping[str, Any]],
    mapping: FieldMapping,
    catalog: Catalog,
    match: Mapping[str, Any] | None = None,
    relationships: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    kind, fit = _WIDGETS.get(visual["type"], (None, "NONE"))
    fields = data_fields(visual)
    metric_title = next((f.get("label") or f["name"] for f in fields if f.get("role") in _VALUE_ROLES), None)
    base: dict[str, Any] = {
        "id": visual["id"],
        "title": visual.get("title") or metric_title or next((f["name"] for f in fields), None) or visual["type"],
        "source_type": visual["type"],
        "kind": kind,
        "widget_kind": widgets.pin(kind),
        "fit": fit,
        "position": visual["position"],
        "fields": [field_key(f["table"], f["name"]) if f["kind"] == "COLUMN" else f["name"] for f in fields],
        "ignored_tooltips": [f["name"] for f in visual["fields"] if f not in fields],
    }
    if kind is None:
        return {
            **base,
            "status": "UNSUPPORTED",
            "reason": f"Power BI '{visual['type']}' visuals have no widget in My Reports yet",
        }
    if kind == "KPI_CARD" and len(fields) == 1 and fields[0]["kind"] == "COLUMN":
        ref = fields[0]
        snapshot = mapping.columns.get(field_key(ref["table"], ref["name"]), {}).get("snapshot_label")
        if snapshot:
            return {
                **base, "title": "Power BI snapshot", "kind": "NOTE", "widget_kind": widgets.pin("NOTE"),
                "status": "READY", "dataset": None, "snapshot_refresh": True, "config": {"content": snapshot},
            }
    if kind == "KPI_CARD" and fields and all(
        f["kind"] == "MEASURE" and mapping.measures.get(f["name"], {}).get("text") for f in fields
    ):
        literals = [mapping.measures[f["name"]].get("literal") for f in fields]
        note = {**base, "kind": "NOTE", "widget_kind": widgets.pin("NOTE"), "dataset": None}
        if all(isinstance(text, str) for text in literals):
            return {**note, "status": "READY", "config": {"content": "\n".join(str(text) for text in literals)}}
        return {
            **note, "fit": "NONE", "status": "UNSUPPORTED",
            "reason": "This text card needs Power BI's calculation context.",
        }
    preferred = _figure_dataset({**visual, "fields": fields}, mapping, catalog)
    joins_enabled = (os.getenv("BYOP_MCP_JOINS_ENABLED") or "").lower() in ("1", "true", "yes", "on")
    parts = _Parts(dataset=preferred if joins_enabled else None, preferred=preferred)
    for f in fields:
        start = len(parts.values)
        problem = _add_field(parts, f, kind, mapping, catalog, match, relationships)
        if problem and kind != "TABLE":
            return {**base, "status": "UNBOUND", "reason": problem}
        if problem:
            parts.skipped.append(f["name"])
        if kind == "COMBO_CHART" and len(parts.values) > start:
            parts.values[-1]["chart_type"] = "line" if f["role"] == "Y2" else "column"
    if parts.dataset is None or not (parts.dims or parts.series or parts.values):
        return {**base, "status": "UNBOUND", "reason": "it shows no mapped data field"}
    approximate = False
    if kind == "KPI_CARD":
        counted = (parts.dims or parts.series)[0] if not parts.values else None
        values = parts.values or [
            {"kind": "simple", "column": counted, "agg": "count", "label": f"Count of {counted}", "format": "number"}
        ]
        parts.dims, parts.series = [], []
    elif kind == "TABLE":
        values = parts.values
    else:
        if not parts.dims and not parts.series:
            return {**base, "status": "UNBOUND", "reason": "a chart needs a category column"}
        if not parts.dims:
            parts.dims, parts.series = parts.series[:1], []
        approximate = (len(parts.values) > 1 and kind != "COMBO_CHART") or len(parts.dims) > 1
        values = (parts.values if kind == "COMBO_CHART" else parts.values[:1]) or [
            {"kind": "simple", "column": parts.dims[0], "agg": "count", "label": "Count", "format": "number"}
        ]
        parts.dims, parts.series = parts.dims[:1], parts.series[:1]
        if parts.series == parts.dims:
            parts.series = []
    table_filters = _table_filters(visual, mapping, parts.dataset)
    filters, ignored, top_n = _fixed_filters(
        [("REPORT", report_filters), ("PAGE", page["filters"]), ("VISUAL", visual["filters"])],
        parts.dataset, mapping, catalog, match,
    )
    filters = [*table_filters, *filters]
    limit = top_n or (TABLE_ROW_LIMIT if kind == "TABLE" else CHART_GROUP_LIMIT)
    return {
        **base,
        "status": "READY",
        "dataset": parts.dataset,
        "join": parts.join,
        "category": (parts.dims or [None])[0],
        "series": (parts.series or [None])[0],
        "grains": {c: g for c, g in parts.grains.items() if c in (*parts.dims, *parts.series)},
        "columns": parts.dims + parts.series if kind == "TABLE" else [],
        "values": values,
        "fixed_filters": filters,
        "ignored_filters": ignored,
        "order": _order(visual, kind, parts, mapping),
        "limit": limit,
        "top_n": top_n,
        "horizontal": visual["type"] in _HORIZONTAL,
        "donut": visual["type"] == "donutChart",
        "skipped_fields": parts.skipped,
        "approximate": approximate
        or bool(parts.skipped or parts.conformed or ignored)
        or any(v.get("approximate") for v in values),
        "conformed": parts.conformed,
        "value_notes": [f"{v['label']}: {v['note']}" for v in values if v.get("note")],
    }


def _slicer(page: Mapping[str, Any], visual: Mapping[str, Any], mapping: FieldMapping) -> dict[str, Any]:
    f = next(iter(visual["fields"]), None)
    base = {
        "id": f"{page['id']}.{visual['id']}",
        "widget_kind": widgets.pin("SLICER"),
        "label": visual.get("title") or (f or {}).get("name") or "Filter",
        "field": field_key(f["table"], f["name"]) if f else None,
    }
    if f is None:
        return {**base, "status": "UNBOUND", "reason": "the slicer binds no field"}
    dataset = mapping.tables.get(f["table"], {}).get("dataset")
    column = mapping.columns.get(field_key(f["table"], f["name"]), {}).get("column")
    if dataset is None or column is None:
        return {**base, "status": "UNBOUND", "reason": f"'{base['field']}' is not mapped to a dataset column"}
    default: list[Any] = []
    for item in visual["filters"]:
        condition = item.get("condition") or {}
        if item.get("scope") == "SLICER" and condition.get("op") == "IN":
            default = [row[0] for row in condition.get("values") or [] if row]
    table_filters = list(mapping.tables.get(f["table"], {}).get("filters") or [])
    return {
        **base,
        "status": "READY",
        "dataset": dataset,
        "column": column,
        "default": default,
        "table_filters": table_filters,
    }


def _drillthrough_targets(
    pages: list[dict[str, Any]], extraction: Mapping[str, Any], mapping: FieldMapping
) -> None:
    """Infer a row action from an exact, single-field Power BI drill-through binding."""
    destinations = []
    for source, page in zip(extraction["pages"], pages, strict=True):
        fields = source.get("drillthrough_fields") or []
        if not source.get("drillthrough") or len(fields) != 1:
            continue
        field = fields[0]
        key = field_key(field["table"], field["name"])
        target = next((f for f in page["filters"] if f["field"] == key and f["status"] == "READY"), None)
        if target is None:
            target = _slicer(page, {"id": "drillthrough", "fields": [field], "filters": []}, mapping)
            if target["status"] != "READY":
                continue
            page["filters"].append(target)
        destinations.append((page, target))
    for page in pages:
        for visual in page["visuals"]:
            if visual["kind"] != "TABLE" or visual["status"] != "READY":
                continue
            actions = []
            for target_page, target in destinations:
                if target_page["id"] == page["id"] or target["field"] not in visual["fields"]:
                    continue
                column = target["column"]
                if column in visual["columns"]:
                    actions.append({
                        "id": target_page["id"], "label": target_page["name"], "page_id": target_page["id"],
                        "source_column": column, "filter_id": target["id"],
                    })
            if actions:
                visual["row_actions"] = actions


def build(extraction: Mapping[str, Any], mapping: FieldMapping, catalog: Catalog) -> dict[str, Any]:
    """The report definition My Reports serves, and the BYOP review of it."""
    pages = []
    page_names = {page["id"]: page["name"] for page in extraction["pages"]}
    bookmarks = {bookmark["bookmark_id"]: bookmark for bookmark in extraction.get("bookmarks") or []}
    for page in extraction["pages"]:
        visuals, filters, notes, buttons = [], [], [], []
        for visual in page["visuals"]:
            if visual.get("hidden"):
                continue
            if visual["category"] == "FILTER":
                filters.append(_slicer(page, visual, mapping))
            elif visual["category"] == "DATA":
                visuals.append(
                    plan_visual(
                        page, visual, extraction.get("filters", []), mapping, catalog,
                        extraction.get("match"), extraction.get("relationships") or (),
                    )
                )
            elif visual.get("action"):
                buttons.append(visual)
            elif visual["category"] == "TEXT" and visual.get("text"):
                notes.append({
                    "id": visual["id"], "widget_kind": widgets.pin("NOTE"),
                    "text": visual["text"], "position": visual["position"],
                })
        visuals.extend(widgets.button(visual, page_names, page["id"], filters, bookmarks) for visual in buttons)
        placed = grid.place(visuals, page.get("width") or 1280)
        for visual in visuals:
            visual["grid"] = placed[visual["id"]]
        pages.append(
            {
                "id": page["id"],
                "name": page["name"],
                "width": page.get("width") or 1280,
                "drillthrough": page.get("drillthrough", False),
                "filters": filters,
                "visuals": visuals,
                "notes": notes,
            }
        )
    _drillthrough_targets(pages, extraction, mapping)
    return {"pages": pages, "widget_definitions": widgets.definitions(pages)}


def apply_presentation(definition: dict[str, Any], edits: Sequence[Mapping[str, Any]]) -> None:
    """Apply labels and table widths while leaving all data and action bindings intact."""
    by_id = {(edit["page_id"], edit["widget_id"]): edit for edit in edits}
    for page in definition["pages"]:
        widened = False
        for visual in page["visuals"]:
            edit = by_id.get((page["id"], visual["id"]))
            if edit is None or visual["status"] != "READY":
                continue
            title = (edit.get("title") or "").strip()
            if title and not (visual.get("snapshot_refresh") or visual.get("approximate")):
                visual["title"] = title
            if edit.get("wide") and visual["kind"] == "TABLE":
                visual["position"] = {**visual["position"], "x": 0, "w": page["width"]}
                widened = True
        if widened:
            placed = grid.place(page["visuals"], page["width"])
            for visual in page["visuals"]:
                visual["grid"] = placed[visual["id"]]


def review(
    extraction: Mapping[str, Any], mapping: FieldMapping, definition: Mapping[str, Any], catalog: Catalog
) -> dict[str, Any]:
    """What the BYOP page shows: each table, field and visual, and what still needs a choice."""
    used_by: dict[str, list[str]] = {}
    for page in definition["pages"]:
        for visual in page["visuals"]:
            for key in visual["fields"]:
                used_by.setdefault(key, []).append(visual["title"])
        for item in page["filters"]:
            if item.get("field"):
                used_by.setdefault(item["field"], []).append(f"{item['label']} filter")
    fields = []
    by_name = {m["name"]: m for m in extraction.get("measures") or []}
    home = _likely_dataset(mapping)
    for key, choice in mapping.columns.items():
        table, name = key.split(".", 1)
        if not used_by.get(key) and choice["source"] == "auto":
            continue  # only a measure's DAX refers to it; the measure is what gets asked about
        snapshot = bool(choice.get("snapshot_label"))
        missing = None if choice["column"] or snapshot else not_in_l3(extraction, table, name)
        fields.append(
            {
                "key": key,
                "table": table,
                "name": name,
                "kind": "COLUMN",
                "not_in_l3": missing,
                "dataset": mapping.tables[table]["dataset"],
                "target": choice["column"],
                **({"target_label": "Saved Power BI snapshot"} if snapshot else {}),
                "status": "MAPPED" if choice["column"] or snapshot else "UNMAPPED",
                "source": choice["source"],
                "used_by": used_by.get(key, []),
            }
        )
    for name, choice in mapping.measures.items():
        measure = catalog.measure(choice["measure"])
        spec = choice.get("spec")
        dataset = spec["dataset"] if spec else measure["dataset"] if measure else None
        fields.append(
            {
                "key": name,
                "table": None,
                "name": name,
                "kind": "MEASURE",
                "dataset": dataset,
                "target": choice["measure"],
                "target_label": (choice.get("note") or "read by the model")
                if choice["source"] == "agent"
                else "read from its DAX"
                if spec
                else measure["label"]
                if measure
                else None,
                "note": choice.get("note"),
                "status": "MAPPED" if spec or measure else "UNMAPPED",
                "source": choice["source"],
                "not_in_l3": None
                if spec or measure or not choice.get("beyond_one_query")
                else "its DAX needs more than one L3 query",
                "used_by": used_by.get(name, []),
                "dax": " ".join(str(by_name.get(name, {}).get("expression") or "").split())[:160] or None,
                "choices": [] if catalog.measures else _measure_choices(dataset or home, catalog),
                "home_dataset": None if catalog.measures else home,
            }
        )
    visuals = [v for p in definition["pages"] for v in p["visuals"]]
    counts = {
        "pages": len(definition["pages"]),
        "visuals": len(visuals),
        "ready": sum(v["status"] == "READY" for v in visuals),
        "needs_review": sum(v["status"] == "UNBOUND" for v in visuals),
        "unsupported": sum(v["status"] == "UNSUPPORTED" for v in visuals),
        "filters": sum(len(p["filters"]) for p in definition["pages"]),
        "unmapped_fields": sum(f["status"] == "UNMAPPED" for f in fields),
    }
    verdict = (
        "NOTHING_TO_SHOW"
        if not any(v["status"] == "READY" and v.get("dataset") for v in visuals)
        else "NEEDS_REVIEW"
        if counts["needs_review"] or counts["unmapped_fields"]
        else "READY"
    )
    return {
        "format": extraction["format"],
        "verdict": verdict,
        "counts": counts,
        "tables": [
            {
                "table": t,
                **c,
                "not_in_l3": table_not_in_l3(extraction, t) if c.get("dataset") is None else None,
            }
            for t, c in mapping.tables.items()
        ],
        "fields": sorted(fields, key=lambda f: (f["status"] != "UNMAPPED", f["kind"], f["key"])),
        "pages": [
            {
                "id": p["id"],
                "name": p["name"],
                "visuals": [
                    {
                        k: v.get(k)
                        for k in (
                            "id",
                            "title",
                            "source_type",
                            "kind",
                            "fit",
                            "status",
                            "reason",
                            "skipped_fields",
                            "ignored_filters",
                            "approximate",
                            "grid",
                        )
                    }
                    for v in p["visuals"]
                ],
                "filters": [
                    {k: f.get(k) for k in ("id", "label", "field", "column", "status", "reason")} for f in p["filters"]
                ],
            }
            for p in definition["pages"]
        ],
        "options": {
            "datasets": {name: sorted(catalog.columns.get(name, {})) for name in catalog.names()},
            "measures": [{"id": m["id"], "label": m["label"], "dataset": m["dataset"]} for m in catalog.measures],
        },
    }


def _likely_dataset(mapping: FieldMapping) -> str | None:
    """The dataset most of the report's tables map to: where a measure with unreadable DAX most likely reads."""
    counts: dict[str, int] = {}
    for choice in mapping.tables.values():
        if choice.get("dataset"):
            counts[choice["dataset"]] = counts.get(choice["dataset"], 0) + 1
    return max(counts, key=lambda d: counts[d]) if counts else None


def _measure_choices(dataset: str | None, catalog: Catalog, limit: int = 60) -> list[dict[str, str]]:
    """Column measures the user can pick for a measure: count of rows, then sum and average of each number."""
    if not dataset:
        return []
    choices = [{"value": f"count|{dataset}|*", "label": "Count of rows"}]
    for column, kind in sorted(catalog.columns.get(dataset, {}).items()):
        if kind == "number":
            choices += [
                {"value": f"sum|{dataset}|{column}", "label": f"Sum of {column}"},
                {"value": f"avg|{dataset}|{column}", "label": f"Average of {column}"},
            ]
        else:
            choices.append({"value": f"count|{dataset}|{column}", "label": f"Count of {column}"})
    return choices[:limit]


_OUTSIDE_DATABRICKS = frozenset(
    {"Excel on SharePoint", "Excel file", "CSV file", "SharePoint list", "SharePoint (file)", "OData feed"}
)


# A table whose rows Power Query builds itself, such as a date list.
_GENERATED = "Generated in Power Query"
# Power Query steps that bring another query's rows in: one L3 query reads one table.
_JOINS = re.compile(r"Table\.(?:Nested)?Join\(|Table\.Expand(?:Record|Table)Column\(|Record\.Field\(")


def _where(source: Mapping[str, Any]) -> str:
    where = str(source.get("object") or "")
    # A SharePoint list is named by its id, which says nothing to a report owner.
    if not where or re.fullmatch(r"[0-9a-fA-F-]{32,36}", where):
        return f"a {source['type']}"
    return where


def table_not_in_l3(extraction: Mapping[str, Any], table: str) -> str | None:
    """Why no L3 table can hold a Power BI table, read from the PBIX itself, or None when one could."""
    info = next((t for t in extraction.get("tables") or [] if t.get("name") == table), None)
    if info is None:
        # A filter can outlive the automatic date table it was set on.
        return "it is a Power BI calendar column" if is_auto_table(table) else None
    source = info.get("source") or {}
    # Where the rows come from in the end; a table built from several queries lists each.
    ends = [s for s in source.get("sources") or [] if s.get("type")] or [source]
    if ends and all(s.get("type") in _OUTSIDE_DATABRICKS for s in ends):
        return f"it comes from {' and '.join(dict.fromkeys(_where(s) for s in ends))}, outside Databricks"
    if info.get("kind") == "CALCULATED":
        return "its table is calculated in Power BI with DAX"
    if info.get("kind") == "INLINE":
        return "its table is typed into the report"
    if info.get("kind") == "AUTO_DATE":
        return "it is a Power BI calendar column"
    calendar = re.search(r"date|calendar|kalender|calendrier|calendario", table, re.IGNORECASE)
    if source.get("type") == _GENERATED:
        return "it is a Power BI calendar column" if calendar else "its rows are generated in the report's Power Query"
    if source.get("type", "").startswith("Derived") and str(source.get("object") or "").lower().startswith("date"):
        return "it is a Power BI calendar column"
    return None


def not_in_l3(extraction: Mapping[str, Any], table: str, column: str) -> str | None:
    """Why a Power BI field cannot be in L3, read from the PBIX itself, or None when it could be."""
    if (reason := table_not_in_l3(extraction, table)) is not None:
        return reason
    if column in ((extraction.get("calculated_columns") or {}).get(table) or {}):
        return "it is calculated in Power BI with DAX"
    queries = extraction.get("queries") or {}
    query = str(queries.get(table) or "")
    if _JOINS.search(query) and sum(bool(re.search(rf"\b{re.escape(q)}\b", query)) for q in queries if q != table) >= 2:
        return "its table joins other tables in the report's Power Query"
    if re.search(r'Table\.AddColumn\([^,]*,\s*"' + re.escape(column) + '"', query):
        return "it is computed in the report's Power Query"
    return None
