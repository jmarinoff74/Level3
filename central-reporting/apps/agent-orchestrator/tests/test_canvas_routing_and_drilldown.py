"""The chat opens the canvas only when a chart or large table is needed, and
the Order Adherence assistant can drill into the homepage card figures."""

from __future__ import annotations

import asyncio
import inspect

from central_reporting_agent import agent_definition
from central_reporting_core import po_adherence_packs
from central_reporting_domain_po_adh import _STEERING


def test_instructions_classify_canvas_versus_inline() -> None:
    text = asyncio.run(agent_definition.build_instructions())
    assert "# Canvas decision: classify every request before answering" in text
    assert "Never paste multi-row tables in chat" not in text
    assert "longer\n    than 10 rows or wider than 6 columns" in text
    assert "an explanation of how a figure is derived" in text
    assert "Call `update_canvas` only when the canvas decision above says CANVAS" in text


def test_update_canvas_tool_no_longer_fires_for_any_list() -> None:
    source = inspect.getsource(agent_definition)
    assert "asks for any visualization, analysis, tear-sheet, comparison or " not in source
    assert "Single values, aggregates and small tables stay inline." in source


def test_urgent_markets_drilldown_is_discoverable_from_chat() -> None:
    text = asyncio.run(agent_definition.build_instructions())
    assert 'po_adh_measure_pack(pack="fg_urgent_markets_breakdown", brand?)' in text
    assert "Never rebuild card figures from `po_adh_list_batches`" in text
    assert "fg_urgent_markets_breakdown (its drill-down" in inspect.getsource(agent_definition)
    assert "fg_urgent_markets_breakdown" in _STEERING
    assert "brand/plant grouping is not supported yet" not in _STEERING
    assert "fg_urgent_markets_breakdown" in po_adherence_packs.pack_ids()


def test_page_questions_read_the_adherence_page_not_the_canvas() -> None:
    text = asyncio.run(agent_definition.build_instructions())
    assert "On `/adherence` (the Order Adherence page), it returns\n`adherenceContext`" in text
    assert '"the main page" and "the screen" mean the route the\nuser is on' in text
    assert "an empty or closed\ncanvas says nothing about the page" in text
    assert "the Order Adherence snapshot (on /adherence" in inspect.getsource(agent_definition)
    assert "read adherenceContext" in _STEERING


def test_sdn_watchlist_questions_route_to_the_flat_gap_pack() -> None:
    catalog = {entry["id"]: entry for entry in po_adherence_packs.pack_catalog()}
    assert "one row per urgent brand" in catalog["pred_signals_sdn_gaps"]["description"]
    assert "pred_signals_sdn_gaps (SDN/watchlist gaps" in inspect.getsource(agent_definition)
    assert "SDN/watchlist (SDN/WL) gap questions = pred_signals_sdn_gaps" in _STEERING
    assert "never to pred_signals, whose rows are nested" in " ".join(_STEERING.split())


def test_weekly_sdn_coverage_questions_route_to_the_weekly_pack() -> None:
    import importlib

    catalog = {entry["id"]: entry for entry in po_adherence_packs.pack_catalog()}
    assert "one row per ISO week" in catalog["pred_signals_sdn_weekly"]["description"]
    source = inspect.getsource(agent_definition)
    assert "pred_signals_sdn_weekly" in source
    assert "date_start?, date_end?)" in source
    text = asyncio.run(agent_definition.build_instructions())
    assert 'po_adh_measure_pack(pack="pred_signals_sdn_weekly"' in text
    assert "pred_signals_sdn_weekly" in _STEERING
    assert "date_start/date_end" in _STEERING
    claude_provider = importlib.import_module("central_reporting_agent.claude_chat_provider")
    assert "pred_signals_sdn_weekly" in inspect.getsource(claude_provider)
