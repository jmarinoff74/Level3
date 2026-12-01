"""persona_context renders the stored persona into the per-turn system line
and the suggested prompt chips — one implementation for every surface."""

from __future__ import annotations

import asyncio

import pytest
from central_reporting_core import db as db_module

from central_reporting_agent import persona, persona_context

OWNER = "user-1"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "persona_context_test.db")
    persona_context.clear_cache()


def test_system_line_is_none_without_a_persona() -> None:
    async def run() -> None:
        assert await persona_context.persona_system_line(OWNER) is None
        assert await persona_context.persona_system_line(None) is None

    asyncio.run(run())


def test_system_line_renders_declared_and_derived_parts() -> None:
    async def run() -> None:
        await persona.merge_declared(
            OWNER,
            {
                "role": "QC Analyst",
                "site": "Rieti",
                "detail_level": "summary",
                "watchlist": [{"metric": "Deviation Closure Rate", "threshold": 95, "direction": "below", "unit": "%"}],
            },
        )
        await persona.update_persona_summary(
            OWNER,
            {
                **(await persona.get_persona(OWNER))["summary"],
                "derived": {"top_schemas": ["po_adh"], "recent_focus": ["worst late deliveries"]},
            },
        )
        persona_context.clear_cache(OWNER)

        line = await persona_context.persona_system_line(OWNER)

        assert line is not None and len(line) <= 600
        assert "QC Analyst, Rieti" in line
        assert "Deviation Closure Rate (alert below 95%)" in line
        assert "po_adh" in line
        assert "worst late deliveries" in line
        assert line.startswith("About this user")

    asyncio.run(run())


def test_system_line_caches_until_cleared() -> None:
    async def run() -> None:
        await persona.merge_declared(OWNER, {"role": "QC Analyst"})
        persona_context.clear_cache(OWNER)
        first = await persona_context.persona_system_line(OWNER)
        await persona.merge_declared(OWNER, {"role": "Shift Leader"})

        cached = await persona_context.persona_system_line(OWNER)
        assert cached == first  # still the cached render

        persona_context.clear_cache(OWNER)
        fresh = await persona_context.persona_system_line(OWNER)
        assert "Shift Leader" in fresh

    asyncio.run(run())


def test_suggested_prompts_from_watchlist_then_packs_capped_at_four() -> None:
    row = {
        "summary": {
            "declared": {
                "watchlist": [
                    {"metric": "Deviation Closure Rate", "threshold": 95, "direction": "below", "unit": "%"},
                    {"metric": "On Time Delivery", "threshold": 90, "direction": "below", "unit": "%"},
                    {"metric": "Deviation Closure Rate", "threshold": 90, "direction": "below"},  # dup metric
                ]
            },
            "derived": {"top_packs": ["md_avg_days_late_card", "md_on_time_pct_card", "ud_release_matrix"]},
        }
    }

    prompts = persona_context.suggested_prompts(row)

    assert len(prompts) == 4
    assert prompts[0]["label"] == "Deviation Closure Rate"
    assert "below 95%" in prompts[0]["prompt"]
    assert prompts[1]["label"] == "On Time Delivery"
    assert prompts[2]["label"] == "avg days late"  # md_/_card trimmed
    assert all(set(p) == {"label", "prompt", "icon"} for p in prompts)


def test_suggested_prompts_empty_without_persona() -> None:
    assert persona_context.suggested_prompts(None) == []
    assert persona_context.suggested_prompts({"summary": {"declared": {}, "derived": {}}}) == []
