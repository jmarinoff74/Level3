"""Cache integration tests for metric-backed Studio sections."""

from __future__ import annotations

import asyncio

from central_reporting_agent import canvas_builder
from central_reporting_domain_metriqhub import canvas as metriqhub_canvas


def test_posture_section_uses_metric_table_dependencies(monkeypatch) -> None:
    async def run() -> None:
        captured: dict[str, object] = {}

        async def fake_get_or_set(namespace, payload, build, *, tables=()):
            captured.update(namespace=namespace, payload=payload, tables=tables)
            return await build()

        async def fake_build(spec):
            return {"type": "Table", "title": spec["kind"]}

        monkeypatch.setattr(canvas_builder.query_cache, "get_or_set", fake_get_or_set)
        monkeypatch.setattr(canvas_builder, "_build_section_uncached", fake_build)

        assert await canvas_builder._build_section({"kind": "posture", "limit": 12}) == {
            "type": "Table",
            "title": "posture",
        }
        assert captured["namespace"] == "canvas:section"
        assert captured["payload"] == {
            "version": canvas_builder.CANVAS_CACHE_VERSION,
            "spec": {"kind": "posture", "limit": 12},
        }
        assert captured["tables"] == metriqhub_canvas.CACHE_TABLES

    asyncio.run(run())
