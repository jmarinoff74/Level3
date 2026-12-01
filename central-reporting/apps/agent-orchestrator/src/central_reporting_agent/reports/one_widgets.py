"""Project compatible report bindings onto the ONE Dashboarding read contract."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from uuid import NAMESPACE_URL, UUID, uuid5

_MCP_OPS = {"eq": "eq", "ne": "not_in_or_null", "gt": "gt", "gte": "gte", "lt": "lt",
            "lte": "lte", "in": "in", "like": "ilike", "notnull": "not_null", "isnull": "is_null"}
_AGGREGATES = frozenset({"count", "count_distinct", "sum", "avg", "median", "min", "max"})
_RENDERERS = {"PIE_CHART": "pie", "TABLE": "table"}


def load_library() -> dict[str, dict[str, Any]]:
    """Use an operator-supplied export of published platform definitions."""
    path = os.getenv("BYOP_ONE_LIBRARY_SNAPSHOT")
    if not path:
        return {}
    records = json.loads(Path(path).read_text(encoding="utf-8"))
    definitions: dict[str, dict[str, Any]] = {}
    for record in records:
        kind = record["definition_key"]
        template = record["template_config"]
        data = template.get("data", {})
        if (
            record["kind"] != "WIDGET" or record["status"] != "PUBLISHED"
            or record.get("tenant_id") is not None or template.get("renderer") != _RENDERERS.get(kind)
            or kind not in _RENDERERS or data.get("minSources") != 1
            or data.get("maxSources", 0) < 1
        ):
            continue
        UUID(record["definition_id"])
        if kind not in definitions or record["version"] > definitions[kind]["version"]:
            definitions[kind] = record
    return definitions


def _source_and_mapping(plan: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, str]] | None:
    """Encode the subset that can run as one governed MCP query."""
    if plan.get("join") or plan.get("grains") or not plan.get("dataset"):
        return None
    values = plan.get("values", [])
    if plan["kind"] == "PIE_CHART":
        if len(values) != 1 or not plan.get("category") or plan.get("series"):
            return None
        value = values[0]
        if value.get("kind") != "simple" or value.get("agg") not in _AGGREGATES:
            return None
        aggregation = {"function": value["agg"], "alias": "widget_value"}
        if value["column"] != "*":
            aggregation["column"] = value["column"]
        arguments = {"group_by": [plan["category"]], "aggregations": [aggregation]}
        filters = [*plan.get("fixed_filters", []), *value.get("filters", [])]
        mapping = {"category": plan["category"], "value": "widget_value"}
        order_aliases = {value["label"]: "widget_value", plan["category"]: plan["category"]}
    else:
        if values or not plan.get("columns"):
            return None
        arguments = {"columns": plan["columns"]}
        filters = plan.get("fixed_filters", [])
        mapping = {column: column for column in plan["columns"]}
        order_aliases = mapping
    order = plan.get("order") or []
    if len(order) > 1 or (order and order[0].lstrip("-") not in order_aliases):
        return None
    if order:
        arguments.update(order_by=order_aliases[order[0].lstrip("-")], descending=order[0].startswith("-"))
    if any(item["op"] not in _MCP_OPS for item in filters):
        return None
    if filters:
        arguments["filters"] = [_mcp_filter(item) for item in filters]
    arguments.update(table_name=plan["dataset"], limit=plan["limit"])
    query = urlencode({key: value if isinstance(value, str) else json.dumps(value)
                       for key, value in arguments.items()})
    return {
        "grammarVersion": "2",
        "sources": [{"id": "source", "connector": "mcp-central-reporting", "sourceUrl": f"query_table?{query}"}],
    }, mapping


def _mcp_filter(item: Mapping[str, Any]) -> dict[str, Any]:
    op = _MCP_OPS[item["op"]]
    result = {"column": item["column"], "op": op}
    if op not in ("is_null", "not_null"):
        value = item["value"]
        if op == "ilike":
            value = f"%{str(value).strip('%')}%"
        elif op == "not_in_or_null":
            value = [value]
        result["value"] = value
    return result


def project(definition: Mapping[str, Any], library: Mapping[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Snapshot compatible ONE records alongside the report's existing renderer plan."""
    if not library or definition.get("domain") != "l3":
        return []
    prefix = f"byop:{definition['report_id']}:{definition['version']}"
    pages = []
    for page in definition["pages"]:
        dashboard_id = str(uuid5(NAMESPACE_URL, f"{prefix}:{page['id']}"))
        records = []
        for index, plan in enumerate(page["visuals"]):
            template = library.get(plan["kind"] or "")
            if template is None or plan["status"] != "READY":
                continue
            binding = _source_and_mapping(plan)
            if binding is None:
                continue
            source, mapping = binding
            allowed = template["template_config"]["data"].get("mappingFields", [])
            if allowed and not set(mapping).issubset(allowed):
                continue
            widget_id = str(uuid5(UUID(dashboard_id), plan["id"]))
            records.append({
                "visual_id": plan["id"],
                "definition": template,
                "widget": {
                    "dashboard_id": dashboard_id, "widget_id": widget_id,
                    "widget_definition_id": template["definition_id"],
                    "widget_kind": f"{template['definition_key']}@{template['version']}",
                    "widget_title": plan["title"], "widget_description": None, "widget_role": "CONTENT",
                    "severity": None, "subject_key": None, "drilldown_dashboard_id": None, "action_status": None,
                    "seq_num": index, "data_source": source, "config": {"mapping": mapping},
                    "config_metadata": {"layouts": [plan["grid"]]}, "status": "ACTIVE",
                    "revision": 1, "row_version": 1, "deleted_at": None, "created_by_type": "USER",
                    "created_by": None, "created_at": definition["published_at"], "updated_at": definition["published_at"],
                },
            })
        if records:
            pages.append({"page_id": page["id"], "dashboard_id": dashboard_id, "records": records})
    return pages
