import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

from agents import Agent, ModelSettings
from agents.usage import Usage
from chatkit.types import InferenceOptions, UserMessageItem
from openai.types.shared import Reasoning

from central_reporting_agent import provider
from central_reporting_agent.framework import DataDomain, registry
from central_reporting_agent.run_timings import RunTimings


def test_qc_model_is_per_request_and_other_assistants_keep_the_base_agent(monkeypatch):
    from central_reporting_domain_gsq_quality.qc_showcase import DOMAIN
    assert DOMAIN.agent_settings["model"] == "gpt-5.6-terra"
    assert DOMAIN.agent_settings["reasoning_effort"] == "low"
    other = DataDomain(id="other", label="Other", assistant={"id": "other"})
    monkeypatch.setattr(registry, "domains", lambda: (DOMAIN, other))
    base = Agent(name="shared", model="gpt-5.6-terra", model_settings=ModelSettings(reasoning=Reasoning(effort="medium")))
    seen = []
    async def convert(items):
        return []
    async def persona(owner):
        return None
    def run(agent, *args, **kwargs):
        seen.append((agent, kwargs))
        return object()
    async def stream(*args):
        yield SimpleNamespace(type="test")
    async def publish(*args, **kwargs):
        pass
    monkeypatch.setattr(provider._CONVERTER, "to_agent_input", convert)
    monkeypatch.setattr(provider.persona_context, "persona_system_line", persona)
    monkeypatch.setattr(provider.Runner, "run_streamed", run)
    monkeypatch.setattr(provider, "stream_agent_response", stream)
    monkeypatch.setattr("central_reporting_agent.run_timings.hub.publish", publish)
    p = provider.OpenAIAgentProvider()
    p._agent = base
    async def check():
        for selected in ["qc_showcase", "other", "po_adherence", None, "qc_showcase"]:
            item = UserMessageItem(id="u", thread_id="t", created_at=datetime.now(timezone.utc), content=[],
                                   inference_options=InferenceOptions(model=selected))
            context = SimpleNamespace(thread=SimpleNamespace(id="t"), request_context={})
            assert len([event async for event in p.run_streamed([item], context)]) == 1
    asyncio.run(check())
    for index in (0, 4):
        agent, kwargs = seen[index]
        assert agent is not base
        assert agent.model == "gpt-5.6-terra"
        assert agent.model_settings.reasoning.effort == "low"
        assert isinstance(kwargs["hooks"], RunTimings)
    for index in (1, 2, 3):
        assert seen[index][0] is base
        assert "hooks" not in seen[index][1]
    assert base.model == "gpt-5.6-terra"
    assert base.model_settings.reasoning.effort == "medium"
    assert p._agent is base


def test_model_tool_and_failure_timings_contain_no_prompt_arguments_or_result(monkeypatch):
    events, now = [], [10.0]
    async def publish(kind, **payload):
        events.append(payload)
    monkeypatch.setattr("central_reporting_agent.run_timings.time.perf_counter", lambda: now[0])
    monkeypatch.setattr("central_reporting_agent.run_timings.hub.publish", publish)
    timer = RunTimings(thread_id="t", turn_id="u", model="gpt-6-luna", effort="low", label="QC")
    async def check():
        await timer.on_llm_start(None, None, "DO NOT LOG", ["DO NOT LOG"])
        now[0] += 1.25
        await timer.on_llm_end(None, None, SimpleNamespace(usage=Usage(input_tokens=15, output_tokens=3)))
        first = SimpleNamespace(tool_call_id="first", tool_arguments="DO NOT LOG")
        second = SimpleNamespace(tool_call_id="second", tool_arguments="DO NOT LOG")
        tool = SimpleNamespace(name="query_domain_dataset")
        await timer.on_tool_start(first, None, tool)
        now[0] += .02
        await timer.on_tool_start(second, None, tool)
        now[0] += .03
        await timer.on_tool_end(first, None, tool, "DO NOT LOG")
        now[0] += .04
        await timer.on_tool_end(second, None, tool, "DO NOT LOG")
        await timer.on_llm_start(None, None, None, [])
        now[0] += .5
        await timer.finish("error")
    asyncio.run(check())
    assert events[0]["duration_ms"] == 1250
    assert events[1]["duration_ms"] == 50
    assert events[2]["duration_ms"] == 70
    assert events[-2]["result"]["status"] == "error"
    assert events[-1]["result"]["model_calls"] == 2
    assert events[-1]["result"]["tool_calls"] == 2
    assert "DO NOT LOG" not in str(events)


def test_timing_publication_failure_does_not_break_the_agent(monkeypatch):
    async def broken(*args, **kwargs):
        raise RuntimeError("offline")
    monkeypatch.setattr("central_reporting_agent.run_timings.hub.publish", broken)
    timer = RunTimings(thread_id="t", turn_id="u", model="gpt-6-luna", effort="low", label="QC")
    asyncio.run(timer.finish("ok"))
