"""Local-only application labeling and demo defaults.

The committed app should not carry customer/source-specific names or metric
examples. Operators can create ``takgen.local.json`` at the repo root to set
those values locally; the file is intentionally gitignored.

Covers the metric-warehouse defaults and labels (``dataSourceLabel``,
``warehouseLabel``, ``defaultFeaturedMetric``, and ``defaultOpu``).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from central_reporting_core.db import METRIQHUB_SCHEMA, query, use_postgres_dialect

from central_reporting_agent.framework import registry


def _workspace_root() -> Path:
    configured = os.getenv("CENTRAL_REPORTING_ROOT")
    if configured:
        return Path(configured).resolve()
    for parent in Path(__file__).resolve().parents:
        if (parent / "nx.json").exists():
            return parent
    return Path.cwd().resolve()


ROOT = _workspace_root()
LOCAL_CONFIG_PATH = Path(
    os.getenv("CENTRAL_REPORTING_LOCAL_CONFIG", str(ROOT / "config" / "takgen.local.json"))
).resolve()


DEFAULT_CONFIG: dict[str, Any] = {
    "appName": "takOS Central Reporting",
    "productTitle": "Central Reporting",
    "dataSourceLabel": "Metric Warehouse",
    "sourceSystemLabel": "Configured Source",
    "businessUnitLabel": "Operations",
    "warehouseLabel": "Configured Warehouse",
    "sourceFilterLabel": "",
    "defaultFeaturedMetric": "",
    "defaultOpu": "",
    "leaderboardMetrics": [],
    "lowerIsBetterMetrics": [],
    "demoPrompts": [],
    "assistants": [],
    "dashboardTemplates": [],
    "loginFallbackRows": [],
}


@dataclass(frozen=True)
class AppConfig:
    raw: dict[str, Any]

    @property
    def app_name(self) -> str:
        return _string(self.raw.get("appName"), DEFAULT_CONFIG["appName"])

    @property
    def product_title(self) -> str:
        return _string(self.raw.get("productTitle"), DEFAULT_CONFIG["productTitle"])

    @property
    def data_source_label(self) -> str:
        return _string(self.raw.get("dataSourceLabel"), DEFAULT_CONFIG["dataSourceLabel"])

    @property
    def source_system_label(self) -> str:
        return _string(self.raw.get("sourceSystemLabel"), DEFAULT_CONFIG["sourceSystemLabel"])

    @property
    def business_unit_label(self) -> str:
        return _string(self.raw.get("businessUnitLabel"), DEFAULT_CONFIG["businessUnitLabel"])

    @property
    def warehouse_label(self) -> str:
        return _string(self.raw.get("warehouseLabel"), DEFAULT_CONFIG["warehouseLabel"])

    @property
    def source_filter_label(self) -> str:
        return _string(self.raw.get("sourceFilterLabel"), "")

    @property
    def default_featured_metric(self) -> str:
        return _string(self.raw.get("defaultFeaturedMetric"), "")

    @property
    def default_opu(self) -> str:
        return _string(self.raw.get("defaultOpu"), "")

    @property
    def leaderboard_metrics(self) -> list[str]:
        return _strings(self.raw.get("leaderboardMetrics"))

    @property
    def lower_is_better_metrics(self) -> list[str]:
        return _strings(self.raw.get("lowerIsBetterMetrics"))

    @property
    def demo_prompts(self) -> list[dict[str, str]]:
        return [p for p in self.raw.get("demoPrompts", []) if isinstance(p, dict)]

    @property
    def assistants(self) -> list[dict[str, Any]]:
        """Curated chat assistants (ChatKit composer tools): each entry
        carries id/label/icon plus its own greeting, composer placeholder,
        and starter prompts. Operators override the whole list in
        ``takgen.local.json``; ids must match ``provider._ASSISTANT_STEERING``
        keys for server-side steering to engage."""
        return [a for a in self.raw.get("assistants", []) if isinstance(a, dict) and a.get("id")]

    @property
    def dashboard_templates(self) -> list[dict[str, Any]]:
        return [t for t in self.raw.get("dashboardTemplates", []) if isinstance(t, dict)]

    @property
    def login_fallback_rows(self) -> list[dict[str, Any]]:
        return [r for r in self.raw.get("loginFallbackRows", []) if isinstance(r, dict)]


@lru_cache(maxsize=1)
def get_app_config() -> AppConfig:
    return AppConfig(_deep_merge(DEFAULT_CONFIG, _read_local_config()))


async def public_app_config(catalog: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = get_app_config()

    if catalog and catalog.get("status") == "ready":
        metrics = _catalog_dimension(catalog, "metric_name", live_only=True)
        categories = _catalog_dimension(catalog, "category", live_only=True)
        opus = _catalog_dimension(catalog, "opu", live_only=True)
    elif registry.get(_METRIC_DOMAIN_ID) is None:
        # The metric warehouse is disabled: serve the rest of the config with
        # the metric-specific fields empty rather than failing the request.
        metrics, categories, opus = [], [], []
    else:
        metrics = await _metric_names()
        categories = await _entities("kpi_category")
        opus = await _entities("opu_desc")
    metric_names = [m["value"] for m in metrics]
    opu_names = [item["value"] for item in opus]
    default_metric = cfg.default_featured_metric if cfg.default_featured_metric in metric_names else _first(metrics)
    default_opu = cfg.default_opu if cfg.default_opu in opu_names else _first(opus)
    configured_leaderboards = [metric for metric in cfg.leaderboard_metrics if metric in metric_names]
    leaderboard_metrics = list(dict.fromkeys([*configured_leaderboards, *metric_names]))[:3]

    demo_prompts = cfg.demo_prompts or _default_prompts(default_metric)
    assistants = _resolve_placeholders(
        cfg.assistants or _default_assistants(),
        {"defaultMetric": default_metric},
    )

    return {
        "appName": cfg.app_name,
        "productTitle": cfg.product_title,
        "dataSourceLabel": cfg.data_source_label,
        "sourceSystemLabel": cfg.source_system_label,
        "businessUnitLabel": cfg.business_unit_label,
        "warehouseLabel": cfg.warehouse_label,
        "sourceFilterLabel": cfg.source_filter_label,
        "defaultFeaturedMetric": default_metric,
        "defaultOpu": default_opu,
        "leaderboardMetrics": leaderboard_metrics,
        "lowerIsBetterMetrics": cfg.lower_is_better_metrics,
        "demoPrompts": demo_prompts,
        "assistants": assistants,
        "dashboardTemplates": cfg.dashboard_templates,
        "loginFallbackRows": cfg.login_fallback_rows,
        "metricNames": metric_names,
        "categories": [c["value"] for c in categories],
        "apps": registry.apps(),
    }


def assistant_label(assistant_id: str | None) -> str | None:
    """Label of a composer assistant, or None for an unknown id."""
    if not assistant_id:
        return None
    assistants = get_app_config().assistants or _default_assistants()
    return next((str(a["label"]) for a in assistants if a.get("id") == assistant_id and a.get("label")), None)


def lower_is_better(metric: str) -> bool:
    haystack = metric.lower()
    return any(m.lower() in haystack for m in get_app_config().lower_is_better_metrics)


def _read_local_config() -> dict[str, Any]:
    if not LOCAL_CONFIG_PATH.exists():
        return {}
    try:
        parsed = json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


# Schema-qualified on purpose: the local-dev Lambda-bridge technique (see
# the parent takeda/CLAUDE.md's "Local DB Access" recipe) has no
# session-level search_path, so an unqualified `ref_metric`/`txn_metric_dtl`
# would silently resolve against whatever same-named table happens to sit in
# the connecting role's default schema instead of the real warehouse tables.
_REF_METRIC = f"{METRIQHUB_SCHEMA}.ref_metric"
_TXN_METRIC_DTL = f"{METRIQHUB_SCHEMA}.txn_metric_dtl"

# The domain that owns these tables; absent when the operator disabled it.
_METRIC_DOMAIN_ID = "metriqhub"


async def _metric_names() -> list[dict[str, Any]]:
    try:
        return await query(
            "SELECT metric_nm AS value, COUNT(*) AS frequency "
            f"FROM {_REF_METRIC} r "
            f"WHERE {_metric_scope('r')} AND metric_nm IS NOT NULL "
            "AND EXISTS ("
            f"    SELECT 1 FROM {_TXN_METRIC_DTL} actual_txn "
            "    WHERE actual_txn.metric_id = r.metric_id "
            "      AND actual_txn.metric_actl_num IS NOT NULL"
            ") "
            "GROUP BY metric_nm ORDER BY frequency DESC, value LIMIT 200"
        )
    except Exception:
        return []


async def _entities(column: str) -> list[dict[str, Any]]:
    columns = {
        "kpi_category": "metric_area_desc",
        "opu_desc": "opu_desc",
    }
    resolved_column = columns.get(column)
    if resolved_column is None:
        return []
    try:
        return await query(
            f"SELECT {resolved_column} AS value, COUNT(*) AS frequency "
            f"FROM {_REF_METRIC} r WHERE {_metric_scope('r')} "
            f"AND {resolved_column} IS NOT NULL "
            "AND EXISTS ("
            f"    SELECT 1 FROM {_TXN_METRIC_DTL} actual_txn "
            "    WHERE actual_txn.metric_id = r.metric_id "
            "      AND actual_txn.metric_actl_num IS NOT NULL"
            ") "
            f"GROUP BY {resolved_column} ORDER BY frequency DESC, value LIMIT 200"
        )
    except Exception:
        return []


def _catalog_dimension(
    catalog: dict[str, Any],
    kind: str,
    *,
    live_only: bool,
) -> list[dict[str, Any]]:
    """Adapt the MCP catalogue's coverage rows to the public-config shape."""
    dimensions = catalog.get("dimensions")
    values = dimensions.get(kind, []) if isinstance(dimensions, dict) else []
    rows: list[dict[str, Any]] = []
    for item in values:
        if not isinstance(item, dict) or not isinstance(item.get("value"), str):
            continue
        live_slices = int(item.get("live_slices") or 0)
        if live_only and live_slices <= 0:
            continue
        rows.append(
            {
                "value": item["value"],
                "frequency": live_slices if live_only else int(item.get("slices") or 0),
            }
        )
    return rows


def _metric_scope(alias: str = "") -> str:
    """Keep RDS reads within the indexed MetricHub reporting dataset."""
    if use_postgres_dialect():
        prefix = f"{alias}." if alias else ""
        return f"{prefix}group_map_json_obj ->> 'app_desc' = 'METRIQ_HUB'"
    return "1=1"


def _default_prompts(default_metric: str) -> list[dict[str, str]]:
    prompts = [
        {
            "label": "KPI posture",
            "prompt": "Summarize the latest KPI posture. Show which metrics have current actuals, which have targets, and the largest actual-vs-target gaps by category. Include a metric heatmap for visual perspective.",
            "icon": "lucide:gauge",
        },
        {
            "label": "Trend any metric",
            "prompt": "Give me a trend for any available metric. Pick a metric with live actuals, explain why you chose it, and show the OPU, site, brand, range, category, and entity context behind the chart.",
            "icon": "lucide:line-chart",
        },
        {
            "label": "List metrics",
            "prompt": "List the available metrics by category, including range codes where available.",
            "icon": "lucide:list",
        },
    ]
    if default_metric:
        prompts.insert(
            2,
            {
                "label": f"{default_metric} trend",
                "prompt": f"Show me {default_metric} over time. Include the OPU, site, brand, range, category, entity, and whether the chart is aggregated or filtered.",
                "icon": "lucide:line-chart",
            },
        )
    return prompts[:8]


def _default_assistants() -> list[dict[str, Any]]:
    """Composer assistants when ``takgen.local.json`` doesn't define its own:
    every installed data domain's assistant, then the capability assistants
    (onboarding, report migration) that belong to no data source."""
    return [
        *[dict(spec) for spec in registry.assistant_specs()],
        {
            "id": "onboarding",
            "label": "Get Started",
            "shortLabel": "Onboard",
            "icon": "lucide:user-plus",
            "placeholder": "Tell me about your role, or paste an interview transcript…",
            "greeting": (
                "Let's set up your personal reporting agent — a 3-minute interview about your "
                "role, the data you watch, and how you like to work. You can also paste an "
                "existing EDA interview transcript and I'll extract everything from it."
            ),
            "prompts": [
                {
                    "label": "Start my onboarding",
                    "prompt": "Let's start my onboarding interview — set up my persona.",
                    "icon": "lucide:user-plus",
                },
                {
                    "label": "Paste an interview",
                    "prompt": "I'll paste an EDA interview transcript — extract my persona from it and confirm with me before saving.",
                    "icon": "lucide:clipboard-paste",
                },
                {
                    "label": "What do you know about me?",
                    "prompt": "Show me my current persona — what you already know about how I work — and let me correct anything.",
                    "icon": "lucide:user-check",
                },
            ],
        },
        {
            "id": "byop",
            "label": "BYOP",
            "shortLabel": "BYOP",
            "icon": "lucide:file-input",
            "placeholder": "Attach a .pbix report, or ask about your migration…",
            "greeting": (
                "Drop a PowerBI report (.pbix) here and I'll trace where its data really "
                "comes from and rebuild it as a live governed dashboard — asking you "
                "whenever I'm unsure."
            ),
            "prompts": [
                {
                    "label": "Migrate a PowerBI report",
                    "prompt": "I want to migrate a PowerBI report — I'll attach the .pbix file.",
                    "icon": "lucide:file-input",
                },
                {
                    "label": "Migration status",
                    "prompt": "What's the status of my report migration?",
                    "icon": "lucide:activity",
                },
                {
                    "label": "What can you migrate?",
                    "prompt": "Explain how report migration works: what files you accept, what happens during tracing, and what I get at the end.",
                    "icon": "lucide:help-circle",
                },
            ],
        },
    ]


_PLACEHOLDER_FIELDS = ("label", "prompt", "greeting", "placeholder")


def _resolve_placeholders(assistants: list[dict[str, Any]], values: dict[str, str]) -> list[dict[str, Any]]:
    """Substitute ``{key}`` in assistant text with runtime values. A starter
    prompt whose placeholder didn't resolve is dropped rather than shown raw —
    that is how a domain declares "offer this only when there's a default"."""
    resolved: list[dict[str, Any]] = []
    for assistant in assistants:
        entry = {**assistant}
        for field in _PLACEHOLDER_FIELDS:
            if isinstance(entry.get(field), str):
                entry[field] = _substitute(entry[field], values)
        prompts = [
            {key: _substitute(value, values) if isinstance(value, str) else value for key, value in prompt.items()}
            for prompt in entry.get("prompts", [])
            if isinstance(prompt, dict)
        ]
        entry["prompts"] = [p for p in prompts if not _has_placeholder(p)]
        resolved.append(entry)
    return resolved


def _substitute(text: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        if value:
            text = text.replace("{" + key + "}", value)
    return text


def _has_placeholder(prompt: dict[str, Any]) -> bool:
    return any(
        isinstance(value, str) and "{" in value and "}" in value for key, value in prompt.items() if key != "icon"
    )


def _first(items: list[dict[str, Any]]) -> str:
    return _string(items[0].get("value"), "") if items else ""


def _strings(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def _string(value: Any, default: str) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else default


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged
