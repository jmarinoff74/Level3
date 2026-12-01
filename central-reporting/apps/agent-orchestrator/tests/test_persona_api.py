"""The /api/persona surface: onboarding flag, declared merges, and the
suggested-prompt payload every personalized frontend surface consumes."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from central_reporting_core import db as db_module
from central_reporting_core.auth import AuthenticatedIdentity

from central_reporting_agent import main, persona

OWNER = "qc.analyst@takeda.com"


@pytest.fixture(autouse=True)
def _sqlite_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "persona_api_test.db")
    monkeypatch.setattr(persona, "_last_derive_monotonic", {})


def _request(username: str = OWNER) -> SimpleNamespace:
    identity = AuthenticatedIdentity(subject="oid-123", username=username, display_name="QC Analyst", tenant_id="t-1")
    return SimpleNamespace(state=SimpleNamespace(identity=identity))


def test_get_persona_before_onboarding_is_graceful_default() -> None:
    async def run() -> None:
        payload = await main.get_user_persona(_request())

        assert payload == {"onboarded": False, "persona": None, "suggestedPrompts": []}

    asyncio.run(run())


def test_declared_post_then_get_round_trips_with_prompts() -> None:
    async def run() -> None:
        saved = await main.merge_user_persona_declared(
            main.PersonaDeclaredRequest(
                fields={
                    "role": "QC Analyst",
                    "watchlist": [
                        {"metric": "Deviation Closure Rate", "threshold": 95, "direction": "below", "unit": "%"}
                    ],
                    "not_allowed": "dropped",
                }
            ),
            _request(),
        )
        assert saved["onboarded"] is False
        assert saved["persona"]["summary"]["declared"]["role"] == "QC Analyst"
        assert "not_allowed" not in saved["persona"]["summary"]["declared"]

        payload = await main.get_user_persona(_request())
        prompts = payload["suggestedPrompts"]
        assert prompts and prompts[0]["label"] == "Deviation Closure Rate"
        assert "below 95%" in prompts[0]["prompt"]

    asyncio.run(run())


def test_declared_post_rejects_empty_fields() -> None:
    from fastapi import HTTPException

    async def run() -> None:
        with pytest.raises(HTTPException):
            await main.merge_user_persona_declared(main.PersonaDeclaredRequest(fields={}), _request())

    asyncio.run(run())


def test_onboarding_post_flips_the_flag_and_records_the_event() -> None:
    async def run() -> None:
        from central_reporting_agent import interaction_events

        payload = await main.set_user_persona_onboarding(
            main.PersonaOnboardingRequest(status="completed", source="chat_interview"), _request()
        )

        assert payload["onboarded"] is True
        assert payload["persona"]["summary"]["onboarding"]["source"] == "chat_interview"
        events = await interaction_events.list_events_for_user(OWNER)
        assert any(e["event_type"] == "onboarding_completed" for e in events)

    asyncio.run(run())


def test_onboarding_post_rejects_unknown_status() -> None:
    from fastapi import HTTPException

    async def run() -> None:
        with pytest.raises(HTTPException):
            await main.set_user_persona_onboarding(
                main.PersonaOnboardingRequest(status="weird", source="api"), _request()
            )

    asyncio.run(run())


def test_agent_tool_impls_round_trip_the_onboarding_flow() -> None:
    """The chat-tool implementations both providers share: save fields →
    complete onboarding → read back."""
    import json

    from central_reporting_agent import agent_definition

    async def run() -> None:
        saved = json.loads(
            await agent_definition.save_persona_fields_impl(OWNER, json.dumps({"role": "Shift Leader", "bogus": 1}))
        )
        assert saved["saved"] == ["role"]
        assert saved["dropped"] == ["bogus"]

        done = json.loads(await agent_definition.complete_onboarding_impl(OWNER))
        assert done["onboarded"] is True

        me = json.loads(await agent_definition.get_my_persona_impl(OWNER))
        assert me["onboarded"] is True
        assert me["persona"]["declared"]["role"] == "Shift Leader"

        # No owner (unauthenticated turn) → explicit error, never a write.
        assert "error" in json.loads(await agent_definition.save_persona_fields_impl(None, "{}"))
        assert "error" in json.loads(await agent_definition.save_persona_fields_impl(OWNER, "not json"))

    asyncio.run(run())


def test_persona_is_scoped_per_user() -> None:
    async def run() -> None:
        await main.merge_user_persona_declared(
            main.PersonaDeclaredRequest(fields={"role": "QC Analyst"}), _request("a@takeda.com")
        )

        other = await main.get_user_persona(_request("b@takeda.com"))
        assert other["persona"] is None

    asyncio.run(run())
