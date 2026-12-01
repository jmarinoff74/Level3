"""ClaudeChatProvider — ChatKit-event translation tested against a faked
claude_agent_sdk client (real SDK message dataclasses, no subprocess). The
contract under test is the AgentProvider Protocol: given thread items and an
AgentContext, the provider yields well-formed ChatKit ThreadStreamEvents
that ChatKit's server loop can persist and stream."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

import pytest
from chatkit.agents import AgentContext, ClientToolCall
from chatkit.types import ThreadMetadata, UserMessageItem
from claude_agent_sdk import AssistantMessage, ResultMessage, StreamEvent, TextBlock

from chatkit.store import Store

from central_reporting_agent import claude_chat_provider
from central_reporting_agent.claude_chat_provider import ClaudeChatProvider


class _UnusedStore(Store[Any]):
    """These tests only need a Store instance to satisfy AgentContext's type
    — ClaudeChatProvider.run_streamed never touches it directly (persistence
    happens at the ChatKitServer layer, not in the provider under test), so
    every method here is unreachable and deliberately left unimplemented."""

    async def load_thread(self, thread_id, context):
        raise NotImplementedError

    async def save_thread(self, thread, context):
        raise NotImplementedError

    async def load_threads(self, limit, after, order, context):
        raise NotImplementedError

    async def delete_thread(self, thread_id, context):
        raise NotImplementedError

    async def add_thread_item(self, thread_id, item, context):
        raise NotImplementedError

    async def save_item(self, thread_id, item, context):
        raise NotImplementedError

    async def load_item(self, thread_id, item_id, context):
        raise NotImplementedError

    async def load_thread_items(self, thread_id, after, limit, order, context):
        raise NotImplementedError

    async def delete_thread_item(self, thread_id, item_id, context):
        raise NotImplementedError

    async def save_attachment(self, attachment, context):
        raise NotImplementedError

    async def load_attachment(self, attachment_id, context):
        raise NotImplementedError

    async def delete_attachment(self, attachment_id, context):
        raise NotImplementedError


class _FakeSDKClient:
    """Stands in for ClaudeSDKClient (persistent-connection API): records
    prompts and construction/disconnect counts, replays a scripted message
    sequence per query."""

    scripted: list[Any] = []
    prompts: list[str] = []
    constructed: int = 0
    disconnects: int = 0

    def __init__(self, options: Any) -> None:
        self.options = options
        type(self).constructed += 1

    async def connect(self, prompt: Any = None) -> None:
        return None

    async def disconnect(self) -> None:
        type(self).disconnects += 1

    async def query(self, prompt: str) -> None:
        type(self).prompts.append(prompt)

    async def receive_response(self):
        for message in type(self).scripted:
            yield message


@pytest.fixture(autouse=True)
def _fake_sdk(monkeypatch: pytest.MonkeyPatch):
    _FakeSDKClient.scripted = []
    _FakeSDKClient.prompts = []
    _FakeSDKClient.constructed = 0
    _FakeSDKClient.disconnects = 0
    monkeypatch.setattr(claude_chat_provider, "ClaudeSDKClient", _FakeSDKClient)


def _context() -> AgentContext:
    thread = ThreadMetadata(id="thr_claude", created_at=datetime.now(timezone.utc), title=None)
    return AgentContext(thread=thread, store=_UnusedStore(), request_context={})


def _user_item(text: str) -> UserMessageItem:
    return UserMessageItem(
        id="msg_user1",
        thread_id="thr_claude",
        created_at=datetime.now(timezone.utc),
        content=[{"type": "input_text", "text": text}],
        inference_options={},
    )


def _assistant(text: str, session_id: str = "claude-sess-1") -> AssistantMessage:
    return AssistantMessage(content=[TextBlock(text=text)], model="claude-sonnet-5", session_id=session_id)


def _result(is_error: bool = False) -> ResultMessage:
    return ResultMessage(
        subtype="success",
        duration_ms=10,
        duration_api_ms=8,
        is_error=is_error,
        num_turns=1,
        session_id="claude-sess-1",
    )


async def _connected_provider() -> ClaudeChatProvider:
    provider = ClaudeChatProvider()
    provider._instructions = "test instructions"  # bypass build_instructions (needs app config)
    return provider


def test_assistant_text_becomes_added_plus_done_events() -> None:
    async def run() -> None:
        provider = await _connected_provider()
        _FakeSDKClient.scripted = [_assistant("Here are your batches."), _result()]

        events = [e async for e in provider.run_streamed([_user_item("show batches")], _context())]

        assert [e.type for e in events] == ["thread.item.added", "thread.item.done"]
        assert events[0].item.content[0].text == "Here are your batches."
        assert events[1].item.id == events[0].item.id

    asyncio.run(run())


def test_thread_session_is_recorded_for_resume() -> None:
    async def run() -> None:
        provider = await _connected_provider()
        _FakeSDKClient.scripted = [_assistant("hi", session_id="claude-sess-42"), _result()]

        async for _ in provider.run_streamed([_user_item("hello")], _context()):
            pass

        assert provider._claude_sessions["thr_claude"] == "claude-sess-42"

    asyncio.run(run())


def test_client_tool_call_set_by_a_tool_is_emitted_as_final_item() -> None:
    async def run() -> None:
        provider = await _connected_provider()
        context = _context()
        _FakeSDKClient.scripted = [_assistant("Updating the canvas now."), _result()]

        events = []
        async for event in provider.run_streamed([_user_item("chart this")], context):
            events.append(event)
            # Simulate a proxy tool having fired mid-turn.
            context.client_tool_call = ClientToolCall(name="update_canvas", arguments={"sections": []})

        assert events[-1].type == "thread.item.done"
        assert events[-1].item.type == "client_tool_call"
        assert events[-1].item.name == "update_canvas"

    asyncio.run(run())


def test_error_result_with_no_text_yields_a_visible_retry_message() -> None:
    async def run() -> None:
        provider = await _connected_provider()
        _FakeSDKClient.scripted = [_result(is_error=True)]

        events = [e async for e in provider.run_streamed([_user_item("hello")], _context())]

        assert [e.type for e in events] == ["thread.item.added", "thread.item.done"]
        assert "retry" in events[0].item.content[0].text.lower()

    asyncio.run(run())


def test_completed_client_tool_output_is_folded_into_the_next_prompt() -> None:
    async def run() -> None:
        from chatkit.types import ClientToolCallItem

        provider = await _connected_provider()
        provider._claude_sessions["thr_claude"] = "claude-sess-1"  # resumed thread
        _FakeSDKClient.scripted = [_assistant("Noted."), _result()]

        tool_item = ClientToolCallItem(
            id="tc_1",
            thread_id="thr_claude",
            created_at=datetime.now(timezone.utc),
            status="completed",
            call_id="call_1",
            name="inspect_dashboard",
            arguments={},
            output={"widgets": 3},
        )
        async for _ in provider.run_streamed([_user_item("inspect it"), tool_item], _context()):
            pass

        assert len(_FakeSDKClient.prompts) == 1
        assert "inspect_dashboard" in _FakeSDKClient.prompts[0]
        assert '"widgets":3' in _FakeSDKClient.prompts[0]

    asyncio.run(run())


def _stream_event(event: dict, session_id: str = "claude-sess-1") -> StreamEvent:
    return StreamEvent(uuid="u1", session_id=session_id, event=event)


def test_partial_stream_events_produce_token_deltas_without_duplicating_the_final_message() -> None:
    """With include_partial_messages on, text arrives as raw Anthropic
    stream events (added + per-token deltas + done) and the complete
    AssistantMessage that follows the same segment must NOT re-emit the
    text as a second message."""

    async def run() -> None:
        provider = await _connected_provider()
        _FakeSDKClient.scripted = [
            _stream_event({"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hel"}}),
            _stream_event({"type": "content_block_delta", "delta": {"type": "text_delta", "text": "lo"}}),
            _stream_event({"type": "content_block_stop"}),
            _assistant("Hello"),
            _result(),
        ]

        events = [e async for e in provider.run_streamed([_user_item("hi")], _context())]

        types = [e.type for e in events]
        # added + part-added + 2 deltas + part-done + done — and nothing more.
        assert types == [
            "thread.item.added",
            "thread.item.updated",
            "thread.item.updated",
            "thread.item.updated",
            "thread.item.updated",
            "thread.item.done",
        ]
        deltas = [
            e.update.delta
            for e in events
            if getattr(getattr(e, "update", None), "type", "") == "assistant_message.content_part.text_delta"
        ]
        assert deltas == ["Hel", "lo"]
        done_items = [e.item for e in events if e.type == "thread.item.done"]
        assert len(done_items) == 1
        assert done_items[0].content[0].text == "Hello"

    asyncio.run(run())


def test_fallback_message_arriving_before_content_block_stop_is_not_duplicated() -> None:
    """Confirmed live: the SDK can deliver the complete AssistantMessage
    BEFORE the closing content_block_stop stream event. The fallback emitter
    must also compare against the still-open stream text, or every reply
    renders twice."""

    async def run() -> None:
        provider = await _connected_provider()
        _FakeSDKClient.scripted = [
            _stream_event({"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hello"}}),
            _assistant("Hello"),  # arrives while the block is still open
            _stream_event({"type": "content_block_stop"}),
            _result(),
        ]

        events = [e async for e in provider.run_streamed([_user_item("hi")], _context())]

        done_messages = [
            e.item
            for e in events
            if e.type == "thread.item.done" and getattr(e.item, "type", "") == "assistant_message"
        ]
        assert len(done_messages) == 1
        assert done_messages[0].content[0].text == "Hello"

    asyncio.run(run())


def test_tool_use_stream_events_open_a_workflow_with_tasks_closed_before_text() -> None:
    async def run() -> None:
        provider = await _connected_provider()
        _FakeSDKClient.scripted = [
            _stream_event(
                {
                    "type": "content_block_start",
                    "content_block": {"type": "tool_use", "name": "mcp__metric__list_metrics", "id": "t1"},
                }
            ),
            _stream_event({"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Done."}}),
            _stream_event({"type": "content_block_stop"}),
            _result(),
        ]

        events = [e async for e in provider.run_streamed([_user_item("metrics?")], _context())]

        workflow_added = [
            e for e in events if e.type == "thread.item.added" and getattr(e.item, "type", "") == "workflow"
        ]
        assert len(workflow_added) == 1
        task_updates = [e for e in events if getattr(getattr(e, "update", None), "type", "") == "workflow.task.added"]
        assert len(task_updates) == 1
        assert task_updates[0].update.task.title == "list_metrics"
        # The workflow closes (done) BEFORE the text message item appears.
        types_and_items = [(e.type, getattr(getattr(e, "item", None), "type", "")) for e in events]
        workflow_done_index = types_and_items.index(("thread.item.done", "workflow"))
        message_added_index = types_and_items.index(("thread.item.added", "assistant_message"))
        assert workflow_done_index < message_added_index

    asyncio.run(run())


def test_factory_returns_claude_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    from central_reporting_agent.provider import create_agent_provider

    monkeypatch.setenv("AGENT_PROVIDER", "claude")
    assert type(create_agent_provider()).__name__ == "ClaudeChatProvider"


def _turn_tool(context: AgentContext, name: str):
    tools = claude_chat_provider._build_tools(lambda: context)
    return next(t for t in tools if t.name == name)


def test_a_second_turn_reuses_the_same_persistent_client() -> None:
    """The whole latency point: turn 2 on the same thread must NOT construct
    (spawn) a new client — it pipes its prompt into the live one."""

    async def run() -> None:
        provider = await _connected_provider()
        context = _context()
        _FakeSDKClient.scripted = [_assistant("first"), _result()]
        async for _ in provider.run_streamed([_user_item("one")], context):
            pass
        assert _FakeSDKClient.constructed == 1

        _FakeSDKClient.scripted = [_assistant("second"), _result()]
        async for _ in provider.run_streamed([_user_item("two")], _context()):
            pass

        assert _FakeSDKClient.constructed == 1  # no second spawn
        assert _FakeSDKClient.disconnects == 0

    asyncio.run(run())


def test_a_turn_error_discards_the_client_so_the_next_turn_boots_fresh() -> None:
    async def run() -> None:
        provider = await _connected_provider()

        class _ExplodingClient(_FakeSDKClient):
            async def query(self, prompt: str) -> None:
                raise RuntimeError("subprocess died")

        import central_reporting_agent.claude_chat_provider as mod

        original = mod.ClaudeSDKClient
        mod.ClaudeSDKClient = _ExplodingClient
        try:
            with pytest.raises(RuntimeError, match="subprocess died"):
                async for _ in provider.run_streamed([_user_item("boom")], _context()):
                    pass
            assert _ExplodingClient.disconnects == 1
            session = provider._thread_sessions["thr_claude"]
            assert session.client is None  # discarded — next turn boots fresh
        finally:
            mod.ClaudeSDKClient = original

    asyncio.run(run())


def test_update_canvas_tool_parses_json_string_sections(monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: Claude passes nested args as JSON STRINGS over MCP —
    confirmed live, the first real canvas turn sent `sections` as a
    1,430-char string. build_canvas on a string silently returns an empty
    Card, so the browser opened a titled-but-empty canvas and crashed. The
    handler must parse string-encoded sections back into the real array
    before building and before shipping to the browser."""

    async def run() -> None:
        built_with: list[Any] = []

        async def _fake_build_canvas(sections: Any) -> dict[str, Any]:
            built_with.append(sections)
            return {"type": "Card", "children": [{"type": "Text"}]}

        monkeypatch.setattr(claude_chat_provider, "build_canvas", _fake_build_canvas)
        context = _context()
        update_canvas = _turn_tool(context, "update_canvas")

        result = await update_canvas.handler(
            {"sections": '[{"kind": "note", "markdown": "hi"}]', "title": "Test canvas"}
        )

        assert not result.get("is_error")
        assert built_with == [[{"kind": "note", "markdown": "hi"}]]
        assert context.client_tool_call is not None
        assert context.client_tool_call.arguments["sections"] == [{"kind": "note", "markdown": "hi"}]

    asyncio.run(run())


def test_passthrough_proxy_parses_json_string_arguments() -> None:
    async def run() -> None:
        context = _context()
        add_widget = _turn_tool(context, "add_widget")

        await add_widget.handler({"kind": "bridgeCard", "pos": '{"x": 0, "y": 0, "w": 2, "h": 3}'})

        assert context.client_tool_call is not None
        assert context.client_tool_call.arguments["pos"] == {"x": 0, "y": 0, "w": 2, "h": 3}

    asyncio.run(run())
