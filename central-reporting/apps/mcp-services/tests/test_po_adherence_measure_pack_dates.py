"""``po_adh_measure_pack`` passes explicit dates through ``with_date_range`` and stays
backwards compatible when they are omitted."""

import asyncio
import json

from central_reporting_mcp import po_adherence_server


def _tool_fn():
    tool = po_adherence_server.po_adh_measure_pack
    return getattr(tool, "fn", tool)


def _recorder(monkeypatch):
    calls = []

    async def fake_run_pack_cached(pack, *, basis="orig", tolerance=0, filters=None, **_):
        calls.append({"pack": pack, "basis": basis, "tolerance": tolerance, "filters": filters})
        return {"columns": [], "rows": []}

    monkeypatch.setattr(po_adherence_server.packs, "run_pack_cached", fake_run_pack_cached)
    return calls


def test_dates_reach_the_pack_filters(monkeypatch):
    calls = _recorder(monkeypatch)
    asyncio.run(_tool_fn()("pred_signals_sdn_weekly", date_start="2026-03-30", date_end="2026-04-20"))
    assert calls[0]["pack"] == "pred_signals_sdn_weekly"
    assert calls[0]["filters"].date_start == "2026-03-30"
    assert calls[0]["filters"].date_end == "2026-04-20"


def test_omitted_dates_keep_the_previous_behaviour(monkeypatch):
    calls = _recorder(monkeypatch)
    asyncio.run(_tool_fn()("fg_urgent_markets_summary"))
    assert calls[0]["filters"].date_start is None
    assert calls[0]["filters"].date_end is None


def test_malformed_dates_return_a_clean_error(monkeypatch):
    calls = _recorder(monkeypatch)
    result = json.loads(asyncio.run(_tool_fn()("pred_signals_sdn_weekly", date_start="30/03/2026")))
    assert result == {"error": "dates must use YYYY-MM-DD"}
    assert calls == []
