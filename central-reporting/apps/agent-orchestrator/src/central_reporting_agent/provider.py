"""LLM provider seam for the agent turn lifecycle.

The contract is deliberately ChatKit-shaped rather than Agents-SDK-shaped:
``run_streamed`` takes the thread's recent ChatKit items and yields ChatKit
``ThreadStreamEvent``s directly. ChatKit's own server loop
(``chatkit.server._process_events``) persists every ``ThreadItemDoneEvent``
to the store, so a provider only has to produce well-formed events — which
is what makes a non-OpenAI implementation possible at all. The OpenAI
implementation keeps the original behavior by doing the
``simple_to_agent_input``/``stream_agent_response`` conversion internally;
the Claude implementation (``claude_chat_provider.ClaudeChatProvider``)
yields the same event shapes from a Claude Agent SDK session.

Select with ``AGENT_PROVIDER=openai`` (default) or ``AGENT_PROVIDER=claude``.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import replace
from collections.abc import AsyncIterator
from typing import Any, Protocol

from agents import Runner
from chatkit.agents import AgentContext, ThreadItemConverter, stream_agent_response
from chatkit.types import Attachment, ThreadItem, ThreadStreamEvent
from openai.types.shared import Reasoning

from central_reporting_agent import persona_context
from central_reporting_agent.agent_definition import (
    build_agent,
    build_dashboard_readiness_agent,
)
from central_reporting_agent.framework import registry
from central_reporting_agent.run_timings import RunTimings

LOGGER = logging.getLogger(__name__)
# 6 was far too small for real composite requests: "add a card, then a chart
# next to it, and call out the biggest values" needs discovery + verification
# + one widget-add per artifact + a summary — a real user request died at
# turn 6 mid-plan (MaxTurnsExceeded surfaced as "There was an error while
# generating the assistant's response"). 24 gives multi-widget requests
# comfortable room while still bounding a runaway loop.
AGENT_MAX_TURNS = max(1, int(os.getenv("AGENT_MAX_TURNS", "24")))

# Steering for the CAPABILITY assistants — onboarding and BYOP
# belong to the platform, not to any data source. Domain assistants
# (MetriqHub, Order Adherence, …) carry their own steering and are resolved
# through the registry; see docs/architecture/capability-framework.md.
_CAPABILITY_STEERING: dict[str, str] = {
    "onboarding": (
        "The user selected the Get Started assistant: run their persona onboarding interview. "
        "You are setting up their personal reporting agent — warm, brisk, one question cluster "
        "at a time, never a wall of questions. Cover, in order: (1) role, site, team, and the "
        "processes they own; (2) the reports they rely on and the data sources behind them "
        "(system names like MODA, LabWare, TrackWise, SAP, JDE, PI, SCADA are all valid — "
        "record them even if this platform doesn't serve them yet); (3) their watchlist — the "
        "2-4 metrics they check first, each with a personal threshold and direction (e.g. "
        "'deviation closure below 95%'), plus which data domain the number comes from "
        "when they know it; (4) escalation chain, working hours, and preferred "
        "channels (Teams/email); (5) language, detail level (summary vs deep), and risk "
        "tolerance. After the user confirms each cluster, persist it immediately with the "
        "save_persona_fields tool (keys: role, site, team, owned_processes, watchlist "
        "[{metric, threshold, direction, unit, note, domain}], escalation {chain, critical_before}, "
        "working_hours {timezone, start, end, days}, language, detail_level, risk_tolerance, "
        "channels {alerts, reports}, data_sources [{name, system, access, tables_hint}]). "
        "If the user pastes an interview transcript instead, extract every field from it, "
        "present a compact summary for confirmation, then save it all in one "
        "save_persona_fields call. When done (or the user wants to stop), call "
        "complete_onboarding and tell them the homepage and chat will now be personalized. "
        "Do not run data queries or build widgets in this mode."
    ),
    "byop": (
        "The user selected the BYOP assistant: they are migrating a PowerBI "
        "report onto the governed platform (BYOP). Playbook: when the conversation shows a "
        "[User attached file 'X.pbix' — attachment_id atc_…] stub, call start_byop_session "
        "with that attachment_id IMMEDIATELY — do not ask whether to begin. Attaching a "
        "report to this assistant IS the request; asking first strands the user on a "
        "question while nothing happens. Say in one line that the trace has started and "
        "that progress will appear in this thread. Extra non-.pbix attachments are "
        "context_attachment_ids. Only ask first if something is genuinely ambiguous — "
        "several .pbix files at once, or a report they have already migrated. The trace "
        "runs in the BACKGROUND for "
        "several minutes — never claim it finished; progress cards appear in the thread, "
        "and byop_session_status is your source of truth. When the status shows open "
        "questions, relay them and record the user's reply with answer_byop_question "
        "(match their answer to the right question_id). When they want a different table "
        "than proposed, search_byop_tables first, then resolve_byop_mapping ONLY for a "
        "table the search actually returned — never invent schema/table names. Extra "
        "business context → add_byop_note. When status is 'resolved', offer "
        "ingest_byop_session; after ingesting, give them the dashboard title and say it's "
        "live. Confirmations made via the cards in this thread are already recorded — "
        "don't re-ask about them."
    ),
}


def assistant_steering(assistant_id: str | None) -> str:
    """Steering text for the composer's selected assistant — a capability
    assistant, else whichever installed domain claims that id."""
    if not assistant_id:
        return ""
    return _CAPABILITY_STEERING.get(assistant_id) or registry.steering(assistant_id)


class TakGenItemConverter(ThreadItemConverter):
    """Default conversions plus attachment handling: the model gets a text
    stub describing the file (name/id/size + what it can do with it), never
    the bytes — .pbix files are consumed server-side by the BYOP pipeline."""

    async def attachment_to_message_content(self, attachment: Attachment) -> Any:
        from central_reporting_agent.chat_attachments import describe_for_model

        return {"type": "input_text", "text": describe_for_model(attachment)}


_CONVERTER = TakGenItemConverter()


def _resumed_reference(thread_items: list[ThreadItem]) -> str | None:
    """ChatKit includes quotes only when the user item is last; retain the
    latest question's saved reference when resuming after a browser tool.
    Never fall back to an earlier question's reference after it was removed.
    """
    if not thread_items or thread_items[-1].type == "user_message":
        return None
    for item in reversed(thread_items):
        if item.type == "user_message":
            return item.quoted_text or None
    return None


def _selected_assistant(thread_items: list[ThreadItem]) -> str | None:
    """The most recent user message's composer assistant selection. The
    assistants render as ChatKit composer TOOLS (the affordance whose
    selection the frontend can observe and react to), submitted as
    inference_options.tool_choice; the model field is also honored for
    compatibility with a models-based picker."""
    for item in reversed(thread_items):
        options = getattr(item, "inference_options", None)
        if options is None:
            continue
        tool_choice = getattr(options, "tool_choice", None)
        tool_id = getattr(tool_choice, "id", None)
        if tool_id:
            return str(tool_id)
        model = getattr(options, "model", None)
        if model:
            return str(model)
    return None


class AgentProvider(Protocol):
    @property
    def mcp_servers(self) -> list[Any]: ...

    async def connect(self) -> None: ...

    async def close(self) -> None: ...

    def run_streamed(
        self, thread_items: list[ThreadItem], context: AgentContext
    ) -> AsyncIterator[ThreadStreamEvent]: ...

    async def diagnose_dashboard_readiness(self, report: dict[str, Any]) -> str: ...


class OpenAIAgentProvider:
    """Original POC provider, preserving the source OpenAI Agents behavior."""

    def __init__(self) -> None:
        self._agent: Any = None
        self._mcp_servers: list[Any] = []

    @property
    def mcp_servers(self) -> list[Any]:
        return self._mcp_servers

    async def connect(self) -> None:
        # Domain tools are in-process ``FunctionTool``s now, so there is no
        # connection to make and no unreachable-server case to degrade to.
        self._agent, _ = await build_agent()

    async def close(self) -> None:
        return None

    async def run_streamed(
        self, thread_items: list[ThreadItem], context: AgentContext
    ) -> AsyncIterator[ThreadStreamEvent]:
        if self._agent is None:
            raise RuntimeError("Agent provider has not been connected")
        assistant_id = _selected_assistant(thread_items)
        settings = registry.agent_settings(assistant_id)
        agent = self._agent
        if settings.get("model"):
            agent = self._agent.clone(model=settings["model"], model_settings=replace(
                self._agent.model_settings,
                reasoning=Reasoning(effort=settings.get("reasoning_effort", "low"), summary="auto"),
            ))
        timer = RunTimings(thread_id=context.thread.id,
                           turn_id=next((item.id for item in reversed(thread_items) if item.type == "user_message"), None),
                           model=str(agent.model), effort=settings.get("reasoning_effort", "low"),
                           label=settings.get("timing_label", "Agent")) if settings.get("timings") else None
        prepared = time.perf_counter()
        agent_input = await _CONVERTER.to_agent_input(thread_items)
        reference = _resumed_reference(thread_items)
        if reference:
            # Before the transcript so the last browser completion stays last:
            # this is a reference for that same question, not a new request.
            agent_input = [{"role": "user", "content": f"Reference attached to the latest question:\n{reference}"}, *agent_input]
        # ChatKit's native composer assistant selection (tool_choice, or a
        # models-picker id) selects an ASSISTANT PERSONA (steering context),
        # never an actual OpenAI model.
        steer = assistant_steering(assistant_id)
        if steer:
            agent_input = [{"role": "system", "content": steer}, *agent_input]
        owner = (getattr(context, "request_context", None) or {}).get("x-takgen-user")
        persona_line = await persona_context.persona_system_line(owner)
        if persona_line:
            agent_input = [{"role": "system", "content": persona_line}, *agent_input]
        if timer:
            await timer.record("prepare", prepared)
        result = Runner.run_streamed(
            agent,
            agent_input,
            context=context,
            max_turns=AGENT_MAX_TURNS,
            **({"hooks": timer} if timer else {}),
        )
        status = "cancelled"
        try:
            async for event in stream_agent_response(context, result):
                yield event
            status = "ok"
        except Exception:
            status = "error"
            raise
        finally:
            if timer:
                await timer.finish(status)

    async def diagnose_dashboard_readiness(self, report: dict[str, Any]) -> str:
        """Use a tool-free sibling agent to interpret scheduler evidence."""
        agent = build_dashboard_readiness_agent()
        result = await Runner.run(
            agent,
            "Daily readiness preflight evidence:\n" + json.dumps(report, separators=(",", ":"), sort_keys=True),
            max_turns=1,
        )
        output = str(result.final_output or "").strip()
        return output[:2_000] or "No readiness diagnosis was returned."


def create_agent_provider() -> AgentProvider:
    provider = os.getenv("AGENT_PROVIDER", "openai").strip().lower()
    if provider == "openai":
        return OpenAIAgentProvider()
    if provider == "claude":
        # Imported lazily so the default OpenAI path never requires the
        # claude-agent-sdk import (and its Node CLI presence check) at boot.
        from central_reporting_agent.claude_chat_provider import ClaudeChatProvider

        return ClaudeChatProvider()
    raise RuntimeError(f"Unsupported AGENT_PROVIDER={provider!r}. Use 'openai' (default) or 'claude'.")
