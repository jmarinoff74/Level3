"""The metric warehouse domain's declaration — what the registry reads."""

from __future__ import annotations

import central_reporting_domain_metriqhub as domain


def test_domain_declares_the_metric_mcp_endpoint(monkeypatch) -> None:
    endpoint = domain.DOMAIN.mcp
    assert endpoint is not None
    assert endpoint.server_name == "takgen-metric-mcp"
    monkeypatch.delenv("MCP_METRIC_URL", raising=False)
    monkeypatch.delenv("MCP_URL", raising=False)
    assert endpoint.url() == "http://127.0.0.1:8001/mcp"
    monkeypatch.setenv("MCP_METRIC_URL", "http://cluster:8001/mcp")
    assert endpoint.url() == "http://cluster:8001/mcp"


def test_default_metric_prompt_is_placeholder_driven() -> None:
    assistant = domain.DOMAIN.assistant
    assert assistant is not None
    prompts = assistant["prompts"]
    assert any("{defaultMetric}" in prompt["label"] for prompt in prompts)
