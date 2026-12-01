"""Opt-in model/tool timings. Metadata only: never prompts, arguments or results."""
from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any

from agents import RunHooks

from central_reporting_agent.activity import hub

LOGGER = logging.getLogger("uvicorn.error")


class RunTimings(RunHooks[Any]):
    def __init__(self, *, thread_id: str, turn_id: str | None, model: str, effort: str, label: str) -> None:
        self.thread_id, self.turn_id = thread_id, turn_id
        self.model, self.effort, self.label = model, effort, label
        self.run_id = uuid.uuid4().hex[:12]
        self.started = time.perf_counter()
        self.llm_started: float | None = None
        self.tools: dict[str, float] = {}
        self.model_calls = 0
        self.tool_calls = 0

    async def record(self, phase: str, started: float, **extra: Any) -> None:
        payload = {"phase": phase, "duration_ms": round(max(0, time.perf_counter() - started) * 1000, 1),
                   "run_id": self.run_id, "turn_id": self.turn_id, "model": self.model,
                   "reasoning_effort": self.effort, **extra}
        LOGGER.info("chat_timing %s", json.dumps(payload, sort_keys=True))
        try:
            await hub.publish("info", name=f"{self.label} {phase}", thread_id=self.thread_id,
                              duration_ms=payload["duration_ms"], result=payload)
        except Exception:  # telemetry cannot fail a chat request
            LOGGER.debug("timing publication failed", exc_info=True)

    async def on_llm_start(self, context: Any, agent: Any, system_prompt: Any, input_items: Any) -> None:
        self.llm_started = time.perf_counter()
        self.model_calls += 1

    async def on_llm_end(self, context: Any, agent: Any, response: Any) -> None:
        if self.llm_started is None:
            return
        usage = response.usage
        await self.record("model", self.llm_started, call=self.model_calls,
                          input_tokens=usage.input_tokens, output_tokens=usage.output_tokens,
                          cached_tokens=getattr(usage.input_tokens_details, "cached_tokens", 0),
                          reasoning_tokens=getattr(usage.output_tokens_details, "reasoning_tokens", 0))
        self.llm_started = None

    async def on_tool_start(self, context: Any, agent: Any, tool: Any) -> None:
        key = str(getattr(context, "tool_call_id", id(context)))
        self.tools[key] = time.perf_counter()
        self.tool_calls += 1

    async def on_tool_end(self, context: Any, agent: Any, tool: Any, result: Any) -> None:
        key = str(getattr(context, "tool_call_id", id(context)))
        started = self.tools.pop(key, None)
        if started is not None:
            await self.record("tool", started, tool=tool.name, call_id=key)

    async def finish(self, status: str) -> None:
        if self.llm_started is not None:
            await self.record("model", self.llm_started, call=self.model_calls, status=status)
            self.llm_started = None
        await self.record("agent_request", self.started, status=status,
                          model_calls=self.model_calls, tool_calls=self.tool_calls)
