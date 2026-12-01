"""LLM provider seam for the Source Bridge ingestion agent.

Mirrors ``central_reporting_agent.provider``'s ``AgentProvider`` Protocol —
the same seam shape, so a future Codex-CLI-subprocess implementation (spawned
and driven the same way this repo already anticipates a programmatic Claude
adapter for the main chat agent) can be dropped in later without touching
``sessions.py``, ``mappings.py``, or any FastAPI route.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class BridgeTurnResult:
    """What one call to ``run_turn`` reports back to the FastAPI handler.

    The handler decides the session's next status purely from database state
    (``mappings.unresolved_field_count``, whether a widget-ready signal was
    recorded) after a turn completes — not from anything on this result — so
    this stays intentionally thin: just enough to persist and to show the
    user what happened.
    """

    claude_session_id: str | None
    narration: str
    error: str | None = None


class BridgeAgentProvider(Protocol):
    async def run_turn(self, *, session_id: str, prompt: str, resume_session_id: str | None) -> BridgeTurnResult: ...


def create_bridge_agent_provider() -> BridgeAgentProvider:
    import os

    provider = os.getenv("BRIDGE_AGENT_PROVIDER", "openai").strip().lower()
    if provider == "claude":
        from central_reporting_agent.bridge.claude_runtime.claude_provider import ClaudeSDKBridgeProvider

        return ClaudeSDKBridgeProvider()
    if provider == "openai":
        from central_reporting_agent.bridge.claude_runtime.openai_provider import OpenAIAgentsBridgeProvider

        return OpenAIAgentsBridgeProvider()
    raise RuntimeError(f"Unsupported BRIDGE_AGENT_PROVIDER={provider!r}. Use 'claude' or 'openai'.")
