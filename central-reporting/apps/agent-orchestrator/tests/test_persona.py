from __future__ import annotations

import asyncio

import pytest
from central_reporting_core import db as db_module

from central_reporting_agent import interaction_events, persona

OWNER = "user-1"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "persona_test.db")
    monkeypatch.setattr(persona, "_last_derive_monotonic", {})


def test_get_persona_returns_none_for_a_user_with_no_summary_yet() -> None:
    async def run() -> None:
        assert await persona.get_persona(OWNER) is None

    asyncio.run(run())


def test_update_persona_summary_then_get_persona_round_trips() -> None:
    async def run() -> None:
        saved = await persona.update_persona_summary(OWNER, {"derived": {"top_schemas": ["po_adh"]}})

        assert saved["summary"]["derived"] == {"top_schemas": ["po_adh"]}

        loaded = await persona.get_persona(OWNER)
        assert loaded is not None
        assert loaded["summary"]["derived"] == {"top_schemas": ["po_adh"]}

    asyncio.run(run())


def test_legacy_flat_summary_is_normalized_into_derived_on_read() -> None:
    async def run() -> None:
        # A pre-envelope row: derived keys stored flat at the top level.
        await persona.update_persona_summary(OWNER, {"top_schemas": ["po_adh"], "interaction_count": 3})

        loaded = await persona.get_persona(OWNER)

        assert loaded["summary"]["declared"] == {}
        assert loaded["summary"]["derived"] == {"top_schemas": ["po_adh"], "interaction_count": 3}

    asyncio.run(run())


def test_update_persona_summary_upserts_not_duplicates() -> None:
    async def run() -> None:
        await persona.update_persona_summary(OWNER, {"derived": {"top_schemas": ["po_adh"]}})
        await persona.update_persona_summary(OWNER, {"derived": {"top_schemas": ["gxp_metric"]}})

        loaded = await persona.get_persona(OWNER)

        assert loaded["summary"]["derived"] == {"top_schemas": ["gxp_metric"]}

    asyncio.run(run())


def test_merge_declared_whitelists_fields_and_preserves_derived() -> None:
    async def run() -> None:
        await persona.update_persona_summary(OWNER, {"derived": {"top_schemas": ["po_adh"]}})

        merged = await persona.merge_declared(
            OWNER,
            {"role": "QC Analyst", "site": "Rieti", "made_up_key": "dropped"},
        )

        assert merged["summary"]["declared"] == {"role": "QC Analyst", "site": "Rieti"}
        assert merged["summary"]["derived"] == {"top_schemas": ["po_adh"]}

    asyncio.run(run())


def test_merge_declared_is_incremental_across_calls() -> None:
    async def run() -> None:
        await persona.merge_declared(OWNER, {"role": "QC Analyst"})
        merged = await persona.merge_declared(
            OWNER, {"watchlist": [{"metric": "Deviation Closure Rate", "threshold": 95, "direction": "below"}]}
        )

        assert merged["summary"]["declared"]["role"] == "QC Analyst"
        assert merged["summary"]["declared"]["watchlist"][0]["metric"] == "Deviation Closure Rate"

    asyncio.run(run())


def test_mark_onboarded_and_is_onboarded() -> None:
    async def run() -> None:
        assert not persona.is_onboarded(None)

        await persona.merge_declared(OWNER, {"role": "QC Analyst"})
        loaded = await persona.get_persona(OWNER)
        assert not persona.is_onboarded(loaded["summary"])

        marked = await persona.mark_onboarded(OWNER, source="chat_interview")
        assert persona.is_onboarded(marked["summary"])
        assert marked["summary"]["onboarding"]["source"] == "chat_interview"
        assert marked["summary"]["declared"]["role"] == "QC Analyst"

    asyncio.run(run())


def test_derive_persona_from_events_summarizes_top_schemas_domains_and_packs() -> None:
    async def run() -> None:
        for _ in range(3):
            await interaction_events.record_event(
                owner_id=OWNER,
                event_type="chat_query",
                schema_touched="po_adh",
                domain_touched="po_adherence",
                pack_used="md_avg_days_late_card",
            )
        await interaction_events.record_event(
            owner_id=OWNER,
            event_type="chat_query",
            schema_touched="gxp_metric",
            domain_touched="metric_warehouse",
        )

        derived = await persona.derive_persona_from_events(OWNER)

        summary = derived["summary"]["derived"]
        assert summary["top_schemas"][0] == "po_adh"
        assert summary["top_domains"][0] == "po_adherence"
        assert summary["top_packs"] == ["md_avg_days_late_card"]
        assert summary["interaction_count"] == 4

    asyncio.run(run())


def test_derive_preserves_declared_and_onboarding() -> None:
    async def run() -> None:
        await persona.merge_declared(OWNER, {"role": "QC Analyst"})
        await persona.mark_onboarded(OWNER, source="chat_interview")
        await interaction_events.record_event(
            owner_id=OWNER,
            event_type="chat_query",
            schema_touched="po_adh",
            detail={"text": "show me the worst late deliveries"},
        )

        derived = await persona.derive_persona_from_events(OWNER)

        assert derived["summary"]["declared"] == {"role": "QC Analyst"}
        assert derived["summary"]["onboarding"]["status"] == "completed"
        assert derived["summary"]["derived"]["recent_focus"] == ["show me the worst late deliveries"]

    asyncio.run(run())


def test_recent_focus_is_distinct_truncated_chat_texts() -> None:
    events = [
        {"event_type": "chat_query", "detail": {"text": "q1"}},
        {"event_type": "canvas_created", "detail": {"text": "not a chat"}},
        {"event_type": "chat_query", "detail": {"text": "q1"}},
        {"event_type": "chat_query", "detail": {"text": "x" * 200}},
        {"event_type": "chat_query", "detail": {}},
        {"event_type": "chat_query", "detail": {"text": "q3"}},
        {"event_type": "chat_query", "detail": {"text": "q4"}},
    ]

    focus = persona._recent_focus(events)

    assert focus == ["q1", "x" * 80, "q3"]


def test_rederive_after_event_debounces_per_owner() -> None:
    calls: list[str] = []

    async def fake_derive(owner_id: str) -> None:
        calls.append(owner_id)

    async def run() -> None:
        real_safe = persona._safe_derive
        persona.__dict__["_safe_derive"] = fake_derive
        try:
            await persona.rederive_after_event(OWNER)
            await persona.rederive_after_event(OWNER)  # debounced
            await persona.rederive_after_event("user-2")
        finally:
            persona.__dict__["_safe_derive"] = real_safe

    asyncio.run(run())
    assert calls == [OWNER, "user-2"]


def test_record_event_triggers_rederive() -> None:
    async def run() -> None:
        await interaction_events.record_event(
            owner_id=OWNER,
            event_type="chat_query",
            schema_touched="po_adh",
        )

        loaded = await persona.get_persona(OWNER)
        assert loaded is not None
        assert loaded["summary"]["derived"]["top_schemas"] == ["po_adh"]

    asyncio.run(run())


def test_persona_is_scoped_to_its_owner() -> None:
    async def run() -> None:
        await persona.update_persona_summary("user-a", {"derived": {"top_schemas": ["po_adh"]}})

        assert await persona.get_persona("user-b") is None

    asyncio.run(run())
