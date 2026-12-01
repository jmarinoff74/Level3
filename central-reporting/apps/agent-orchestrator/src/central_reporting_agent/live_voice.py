"""GPT-Live voice sessions with client delegation.

The Live model only handles the spoken conversation. Every substantive
question is delegated back to the browser, which asks the chat agent in the
open ChatKit thread and returns the answer as commentary to be spoken.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

LIVE_MODEL = "gpt-live-1"
_SESSION_TIMEOUT_S = 20.0


class LiveSessionError(RuntimeError):
    """OpenAI refused or failed to create the Live session."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def live_model() -> str:
    return (os.getenv("OPENAI_LIVE_MODEL") or LIVE_MODEL).strip()


def live_instructions(app_name: str, assistant_label: str | None) -> str:
    focus = f" The user picked the {assistant_label} assistant." if assistant_label else ""
    return f"""You are the voice of the {app_name} reporting assistant.{focus}

# What you do yourself
Only greetings, small talk, asking the user to repeat, and clarifying what they meant. Keep these to one short sentence.

# What you always delegate
Delegate every question about data, figures, metrics, KPIs, brands, sites, markets, batches, deliveries, releases, adherence, dashboards, canvases, charts, tables, reports, or anything the app can look up or change. Delegate even when you think you know the answer. Never state a number, name, list, or status that did not come back from the delegated work.

# While delegated work runs
Say one brief, natural acknowledgement such as "Let me check that." Then wait quietly. Do not guess, speculate, or fill the silence with possible answers.

# When the result arrives
It comes from the chat agent, which also shows the full answer in the chat on screen. Speak only the headline in one to three short sentences: the key figures and what they mean. Never read out tables, long lists, IDs, or markdown. If there is more detail, say it is in the chat. If the result says the lookup failed, say so plainly.

# Style
English only. Calm, concise, and conversational. Numbers spoken naturally."""


async def create_live_session(
    *,
    api_key: str,
    sdp: str,
    app_name: str,
    assistant_label: str | None = None,
    base_url: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Start a client-delegation Live session from the browser's SDP offer."""
    session: dict[str, Any] = {
        "model": live_model(),
        "instructions": live_instructions(app_name, assistant_label),
        "delegation": {"type": "client"},
    }
    voice = (os.getenv("OPENAI_LIVE_VOICE") or "").strip()
    if voice:
        session["audio"] = {"output": {"voice": voice}}
    url = f"{(base_url or os.getenv('OPENAI_BASE_URL') or 'https://api.openai.com/v1').rstrip('/')}/live/sessions"
    body = {"session": session, "transport": {"type": "webrtc", "sdp": sdp}}
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    owned = client is None
    http = client or httpx.AsyncClient(timeout=_SESSION_TIMEOUT_S)
    try:
        response = await http.post(url, json=body, headers=headers)
    finally:
        if owned:
            await http.aclose()
    if response.status_code >= 400:
        try:
            message = response.json().get("error", {}).get("message") or response.text
        except ValueError:
            message = response.text
        raise LiveSessionError(response.status_code, message[:300])
    payload = response.json()
    answer = (payload.get("transport") or {}).get("sdp")
    if not answer:
        raise LiveSessionError(502, "Live session response had no SDP answer")
    return {"session_id": (payload.get("session") or {}).get("id"), "sdp": answer}
