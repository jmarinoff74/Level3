"""The bridge domain owns its canvas kinds, and reaches data only through the
sanctioned gateway."""

from __future__ import annotations

import asyncio

from central_reporting_agent.framework import sections
from central_reporting_domain_bridge import DOMAIN, canvas


def test_domain_registers_the_three_bridge_kinds() -> None:
    assert set(DOMAIN.section_kinds) == {"bridgeChart", "bridgeTable", "bridgeCard"}


def test_registered_kinds_are_attributed_to_this_domain() -> None:
    for kind in DOMAIN.section_kinds:
        registered = sections.get(kind)
        assert registered is not None
        assert registered.domain_id == "bridge_datasets"


def test_cache_tables_name_the_widgets_own_table() -> None:
    spec = {"schema_name": "po_adh", "table": "txn_event_dtl_glbl"}
    assert canvas._cache_tables(spec) == ("po_adh.txn_event_dtl_glbl",)
    assert canvas._cache_tables({"table": "t"}) == ()


def test_a_rejected_bridge_read_names_the_reason(monkeypatch) -> None:
    from central_reporting_agent.bridge import chat_surface

    async def boom(**_kwargs):
        raise chat_surface.BridgeChatSurfaceError("column 'nope' is not real")

    monkeypatch.setattr(chat_surface, "run_dataset_fetch", boom)
    node = asyncio.run(
        canvas._build_bridge_chart({"schema_name": "po_adh", "table": "t", "groupBy": "a", "valueExpr": "COUNT(*)"})
    )
    assert node is not None
    assert "Bridge query rejected" in node["children"][1]["value"]
    assert "not real" in node["children"][1]["value"]
