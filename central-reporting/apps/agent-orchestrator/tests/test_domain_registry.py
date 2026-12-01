"""The capability/domain seam: what the registry discovers, and what the
capabilities that consume it get back. See ADR-0010."""

from __future__ import annotations

import asyncio
import json

import pytest

from central_reporting_agent import app_config, provider
from central_reporting_agent.framework import external, registry
from central_reporting_agent.framework.domain import DataDomain, McpEndpoint


@pytest.fixture(autouse=True)
def _clear_registry_cache():
    registry.clear_cache()
    yield
    registry.clear_cache()


def _stub_domains(monkeypatch, *domains: DataDomain) -> None:
    monkeypatch.setattr(registry, "_from_entry_points", lambda: list(domains))
    monkeypatch.setattr(external, "load", lambda: [])


def test_installed_domains_are_discovered_by_entry_point() -> None:
    ids = {domain.id for domain in registry.domains()}
    assert {"metriqhub", "po_adh"} <= ids


def test_startup_initializes_only_enabled_dataset_providers(monkeypatch):
    calls = []

    class Provider:
        def initialize(self):
            calls.append("initialized")

    _stub_domains(
        monkeypatch,
        DataDomain(id="on", label="On", datasets=Provider()),
        DataDomain(id="off", label="Off", enabled=False, datasets=Provider()),
        DataDomain(id="without_hook", label="Existing", datasets=object()),
    )
    registry.initialize_datasets()
    assert calls == ["initialized"]


def test_dataset_initialization_failure_propagates(monkeypatch):
    class Provider:
        def initialize(self):
            raise OSError("fixture directory is not writable")

    _stub_domains(monkeypatch, DataDomain(id="demo", label="Demo", datasets=Provider()))
    with pytest.raises(OSError, match="not writable"):
        registry.initialize_datasets()


def test_domains_are_ordered_stably(monkeypatch) -> None:
    _stub_domains(
        monkeypatch,
        DataDomain(id="zulu", label="Z", order=10),
        DataDomain(id="alpha", label="A", order=10),
        DataDomain(id="first", label="F", order=1),
    )
    assert [domain.id for domain in registry.domains()] == ["first", "alpha", "zulu"]


def test_duplicate_entry_point_ids_keep_the_first(monkeypatch) -> None:
    _stub_domains(
        monkeypatch,
        DataDomain(id="dup", label="Original"),
        DataDomain(id="dup", label="Shadow"),
    )
    assert [domain.label for domain in registry.domains()] == ["Original"]


def test_config_entry_overrides_a_package_domain(monkeypatch) -> None:
    monkeypatch.setattr(registry, "_from_entry_points", lambda: [DataDomain(id="metriqhub", label="Packaged")])
    monkeypatch.setattr(external, "load", lambda: [DataDomain(id="metriqhub", label="Retargeted")])
    assert [domain.label for domain in registry.domains()] == ["Retargeted"]


def test_a_partial_config_entry_disables_a_package_domain(tmp_path, monkeypatch) -> None:
    config = tmp_path / "domains.json"
    config.write_text(json.dumps({"domains": [{"id": "metriqhub", "enabled": False}]}), encoding="utf-8")
    monkeypatch.setenv("CENTRAL_REPORTING_DOMAINS_CONFIG", str(config))
    monkeypatch.setattr(
        registry,
        "_from_entry_points",
        lambda: [DataDomain(id="metriqhub", label="Packaged"), DataDomain(id="po_adh", label="Adherence")],
    )
    assert [domain.id for domain in registry.domains()] == ["po_adh"]


def test_a_disabled_package_domain_is_dropped(monkeypatch) -> None:
    _stub_domains(
        monkeypatch,
        DataDomain(id="off", label="Off", enabled=False),
        DataDomain(id="on", label="On"),
    )
    assert [domain.id for domain in registry.domains()] == ["on"]


def test_apps_come_from_enabled_domains_that_declare_one(monkeypatch) -> None:
    _stub_domains(
        monkeypatch,
        DataDomain(
            id="po_adh",
            label="PO Adherence",
            order=10,
            assistant={"id": "po_adherence"},
            app={"id": "po_adherence", "label": "Order Adherence", "shortLabel": "OA", "home": "/adherence"},
        ),
        DataDomain(id="quiet", label="No app of its own", order=20),
    )
    assert registry.apps() == [
        {
            "id": "po_adherence",
            "label": "Order Adherence",
            "shortLabel": "OA",
            "home": "/adherence",
            "assistantId": "po_adherence",
        }
    ]


def test_a_disabled_domain_contributes_no_assistant(monkeypatch) -> None:
    _stub_domains(
        monkeypatch,
        DataDomain(id="on", label="On", assistant={"id": "on_assistant", "label": "On"}),
        DataDomain(id="off", label="Off", enabled=False, assistant={"id": "off_assistant", "label": "Off"}),
    )
    ids = [assistant["id"] for assistant in app_config._default_assistants()]
    assert ids == ["on_assistant", "onboarding", "byop"]


def test_public_config_survives_a_disabled_metric_domain(monkeypatch) -> None:
    _stub_domains(monkeypatch, DataDomain(id="po_adh", label="PO Adherence"))

    async def unreachable(*_args, **_kwargs):
        raise AssertionError("the metric warehouse must not be queried when it is disabled")

    monkeypatch.setattr(app_config, "_metric_names", unreachable)
    monkeypatch.setattr(app_config, "_entities", unreachable)

    public = asyncio.run(app_config.public_app_config())

    assert public["metricNames"] == []
    assert public["categories"] == []
    assert public["leaderboardMetrics"] == []
    assert public["defaultFeaturedMetric"] == ""
    assert public["defaultOpu"] == ""
    assert public["apps"] == []
    assert public["appName"]


def test_only_domains_with_a_resolvable_url_expose_an_mcp(monkeypatch) -> None:
    _stub_domains(
        monkeypatch,
        DataDomain(id="live", label="Live", mcp=McpEndpoint(server_name="live-mcp", default_url="http://x/mcp")),
        DataDomain(id="unset", label="Unset", mcp=McpEndpoint(server_name="unset-mcp")),
        DataDomain(id="none", label="None"),
    )
    assert [domain.id for domain, _ in registry.mcp_endpoints()] == ["live"]


def test_mcp_url_prefers_the_first_set_env_var(monkeypatch) -> None:
    endpoint = McpEndpoint(server_name="m", default_url="http://default", url_env=("PRIMARY", "FALLBACK"))
    monkeypatch.delenv("PRIMARY", raising=False)
    monkeypatch.setenv("FALLBACK", "http://fallback")
    assert endpoint.url() == "http://fallback"
    monkeypatch.setenv("PRIMARY", "http://primary")
    assert endpoint.url() == "http://primary"


def test_mcp_token_env_becomes_a_bearer_header(monkeypatch) -> None:
    endpoint = McpEndpoint(server_name="m", default_url="http://x", token_env="DOMAIN_TOKEN")
    monkeypatch.delenv("DOMAIN_TOKEN", raising=False)
    assert endpoint.headers() == {}
    monkeypatch.setenv("DOMAIN_TOKEN", "secret")
    assert endpoint.headers() == {"Authorization": "Bearer secret"}


def test_skills_section_carries_every_domains_knowledge(monkeypatch) -> None:
    _stub_domains(
        monkeypatch,
        DataDomain(id="a", label="Alpha domain", skill="alpha facts"),
        DataDomain(id="b", label="Beta domain", skill=""),
    )
    section = registry.skills_prompt_section()
    assert "Skill: Alpha domain" in section
    assert "alpha facts" in section
    assert "Beta domain" not in section


def test_skills_section_is_empty_without_domains(monkeypatch) -> None:
    _stub_domains(monkeypatch)
    assert registry.skills_prompt_section() == ""


def test_steering_resolves_domain_and_capability_assistants(monkeypatch) -> None:
    _stub_domains(
        monkeypatch,
        DataDomain(id="d", label="D", steering="domain steer", assistant={"id": "d_assistant"}),
    )
    assert provider.assistant_steering("d_assistant") == "domain steer"
    assert "onboarding interview" in provider.assistant_steering("onboarding")
    assert provider.assistant_steering("unknown") == ""
    assert provider.assistant_steering(None) == ""


def test_config_domain_needs_no_package(tmp_path, monkeypatch) -> None:
    skill = tmp_path / "github.md"
    skill.write_text("github knowledge", encoding="utf-8")
    config = tmp_path / "domains.json"
    config.write_text(
        json.dumps(
            {
                "domains": [
                    {
                        "id": "github",
                        "label": "GitHub",
                        "mcp": {"url": "http://gh/mcp", "token_env": "GH_TOKEN"},
                        "skill_path": "github.md",
                        "assistant": {"label": "GitHub Analytics"},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("CENTRAL_REPORTING_DOMAINS_CONFIG", str(config))
    monkeypatch.setattr(registry, "_from_entry_points", lambda: [])

    (domain,) = registry.domains()
    assert domain.id == "github"
    assert domain.skill == "github knowledge"
    assert domain.mcp is not None and domain.mcp.url() == "http://gh/mcp"
    # An assistant without an explicit id adopts the domain's.
    assert domain.assistant_id == "github"


def test_unreadable_domain_config_is_ignored(tmp_path, monkeypatch) -> None:
    config = tmp_path / "domains.json"
    config.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("CENTRAL_REPORTING_DOMAINS_CONFIG", str(config))
    assert external.load() == []


def test_assistant_placeholders_resolve_or_drop_the_prompt() -> None:
    assistants = [
        {
            "id": "d",
            "label": "{defaultMetric} desk",
            "prompts": [
                {"label": "{defaultMetric} trend", "prompt": "Show {defaultMetric}.", "icon": "i"},
                {"label": "List", "prompt": "List everything.", "icon": "i"},
            ],
        }
    ]
    resolved = app_config._resolve_placeholders(assistants, {"defaultMetric": "Inventory DIO"})
    assert resolved[0]["label"] == "Inventory DIO desk"
    assert [p["label"] for p in resolved[0]["prompts"]] == ["Inventory DIO trend", "List"]

    dropped = app_config._resolve_placeholders(assistants, {"defaultMetric": ""})
    assert [p["label"] for p in dropped[0]["prompts"]] == ["List"]


def test_default_assistants_lead_with_domains_then_capabilities(monkeypatch) -> None:
    _stub_domains(monkeypatch, DataDomain(id="d", label="D", assistant={"id": "d_assistant", "label": "D"}))
    ids = [assistant["id"] for assistant in app_config._default_assistants()]
    assert ids == ["d_assistant", "onboarding", "byop"]


def test_agent_can_read_a_domain_dataset_without_drawing_it() -> None:
    """The agent's only data path used to be rendering a canvas section, so
    looking a figure up to answer in prose was impossible and it reported the
    value as unavailable. A read-only tool has to exist."""
    import asyncio

    from central_reporting_agent.agent_definition import domain_datasets_payload, domain_query_payload

    datasets = asyncio.run(domain_datasets_payload("gsq_leadership"))
    assert isinstance(datasets, list) and datasets
    assert all(entry["columns"] for entry in datasets)

    payload = asyncio.run(
        domain_query_payload(
            "gsq_leadership",
            "site_scorecard",
            filters=[{"column": "Site", "op": "eq", "value": "Pisa"}],
        )
    )
    assert payload["row_count"] == 1
    row = payload["rows"][0]
    assert row["Value Creation Target (OY) USDm"] > 0
    assert row["Status Driver"]
    assert "synthetic" in payload["source"]


def test_domain_query_tool_reports_errors_instead_of_raising() -> None:
    import asyncio

    from central_reporting_agent.agent_definition import domain_query_payload

    assert "error" in asyncio.run(domain_query_payload("not_a_domain", "x"))
    assert "error" in asyncio.run(domain_query_payload("gsq_leadership", "not_a_dataset"))


def test_a_domain_section_renders_on_its_own_for_pinning() -> None:
    """The dashboard pin flow snapshots one section at a time, so a single
    spec must render to a tree without a saved canvas around it."""
    import asyncio

    from central_reporting_agent.main import CanvasSectionRenderRequest, render_canvas_section

    specs = [
        {
            "kind": "dataTable",
            "domain": "gsq_leadership",
            "title": "Site position",
            "query": {"dataset": "site_scorecard", "order": ["Attainment %"], "limit": 3},
        },
        {
            "kind": "dataChart",
            "domain": "gsq_leadership",
            "chartType": "bar",
            "x": "Site",
            "y": "Attainment %",
            "query": {"dataset": "site_scorecard"},
        },
        {
            "kind": "dataCard",
            "domain": "gsq_leadership",
            "value": "Attainment %",
            "query": {
                "dataset": "site_scorecard",
                "filters": [{"column": "Site", "op": "eq", "value": "Pisa"}],
            },
        },
    ]
    for spec in specs:
        payload = asyncio.run(render_canvas_section(CanvasSectionRenderRequest(section=spec)))
        tree = payload["widgetTree"]
        assert tree["type"] == "Card", spec["kind"]
        assert tree["children"], spec["kind"]
