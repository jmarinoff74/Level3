"""GPT-Live voice sessions: the browser's SDP offer becomes a client-delegation
session created server-side, so the API key never reaches the browser."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from fastapi import HTTPException

from central_reporting_agent import live_voice, main
from central_reporting_agent.app_config import assistant_label


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_session_uses_client_delegation_and_returns_the_sdp_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_LIVE_MODEL", raising=False)
    monkeypatch.setenv("OPENAI_LIVE_VOICE", "meridian")
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            201, json={"session": {"id": "live_123"}, "transport": {"type": "webrtc", "sdp": "v=0 answer"}}
        )

    async def run() -> dict:
        async with _client(handler) as client:
            return await live_voice.create_live_session(
                api_key="sk-test",
                sdp="v=0 offer",
                app_name="Central Reporting",
                assistant_label="Order Adherence",
                base_url="https://us.api.openai.com/v1/",
                client=client,
            )

    result = asyncio.run(run())
    assert result == {"session_id": "live_123", "sdp": "v=0 answer"}
    assert seen["url"] == "https://us.api.openai.com/v1/live/sessions"
    assert seen["auth"] == "Bearer sk-test"
    session = seen["body"]["session"]
    assert session["model"] == "gpt-live-1"
    assert session["delegation"] == {"type": "client"}
    assert session["audio"] == {"output": {"voice": "meridian"}}
    assert seen["body"]["transport"] == {"type": "webrtc", "sdp": "v=0 offer"}
    assert "Order Adherence assistant" in session["instructions"]


def test_instructions_keep_every_data_answer_on_the_chat_agent() -> None:
    text = live_voice.live_instructions("Central Reporting", None)
    assert "Delegate every question about data" in text
    assert "Never state a number, name, list, or status that did not come back" in text
    assert "Never read out tables" in text
    assert "The user picked" not in text


def test_openai_errors_surface_without_the_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"message": "Failed to parse offer", "code": "invalid_offer"}})

    async def run() -> None:
        async with _client(handler) as client:
            await live_voice.create_live_session(api_key="sk-secret", sdp="bad", app_name="x", client=client)

    with pytest.raises(live_voice.LiveSessionError) as error:
        asyncio.run(run())
    assert error.value.status == 400
    assert "Failed to parse offer" in str(error.value)
    assert "sk-secret" not in str(error.value)


def test_route_maps_upstream_failures_and_resolves_the_assistant_label(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict] = []

    async def fake_create(**kwargs):
        calls.append(kwargs)
        if kwargs["sdp"] == "boom":
            raise live_voice.LiveSessionError(503, "upstream down")
        return {"session_id": "live_1", "sdp": "answer"}

    monkeypatch.setattr(main, "resolve_openai_api_key", lambda: "sk-test")
    monkeypatch.setattr(live_voice, "create_live_session", fake_create)

    ok = asyncio.run(main.voice_live_session(main.LiveSessionRequest(sdp="offer", assistant_id="byop")))
    assert ok == {"session_id": "live_1", "sdp": "answer"}
    assert calls[0]["assistant_label"] == assistant_label("byop") == "BYOP"

    with pytest.raises(HTTPException) as failure:
        asyncio.run(main.voice_live_session(main.LiveSessionRequest(sdp="boom")))
    assert failure.value.status_code == 502
    assert assistant_label("no-such-assistant") is None
    assert assistant_label(None) is None


def test_realtime_voice_routes_are_gone() -> None:
    paths = {getattr(route, "path", "") for route in main.app.routes}
    assert "/api/voice/live-session" in paths
    assert "/api/voice/realtime-token" not in paths
    assert "/api/voice/append-turn" not in paths
