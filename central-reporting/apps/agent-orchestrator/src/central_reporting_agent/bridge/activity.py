"""Per-session progress/HITL event bus for Source Bridge.

Mirrors ``central_reporting_agent.activity``'s single-process pub/sub, but
keyed by ``session_id`` — a bridge session can run for a long time (an
extraction pass, then an arbitrarily long human wait, then a resume), so each
session gets its own bounded backlog and subscriber set rather than sharing
one global stream the way the main chat surface's activity feed does.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections import deque
from typing import Any, AsyncIterator, Literal

EventKind = Literal[
    "session_created",
    "extracting",
    "tracing",
    "tool_call",
    "tool_result",
    "mapping_proposed",
    "mapping_resolved",
    "measure_sql_proposed",
    "measure_sql_resolved",
    "note_added",
    "context_doc_added",
    "awaiting_human",
    "resolved",
    "ingesting",
    "ingested",
    "failed",
    "retrying",
    "info",
]


class _SessionHub:
    BACKLOG = 200

    def __init__(self) -> None:
        self._recent: deque[dict[str, Any]] = deque(maxlen=self.BACKLOG)
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._lock = asyncio.Lock()

    async def publish(self, kind: EventKind, **payload: Any) -> dict[str, Any]:
        event = {"id": uuid.uuid4().hex[:10], "kind": kind, "ts": time.time(), **payload}
        async with self._lock:
            self._recent.append(event)
            dead: list[asyncio.Queue[dict[str, Any]]] = []
            for q in self._subscribers:
                try:
                    q.put_nowait(event)
                except asyncio.QueueFull:
                    dead.append(q)
            for q in dead:
                self._subscribers.discard(q)
        return event

    async def subscribe_events(self) -> AsyncIterator[dict[str, Any] | None]:
        """Structured event stream: backlog replay, then live events; yields
        ``None`` as a ~15s heartbeat so consumers can implement their own
        keepalive (the SSE wrapper turns it into a ping comment)."""
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        async with self._lock:
            self._subscribers.add(q)
            backlog = list(self._recent)
        try:
            for ev in backlog:
                yield ev
            while True:
                try:
                    yield await asyncio.wait_for(q.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield None
        finally:
            async with self._lock:
                self._subscribers.discard(q)

    async def subscribe(self) -> AsyncIterator[bytes]:
        yield b": connected\n\n"
        async for ev in self.subscribe_events():
            yield _sse(ev) if ev is not None else b": ping\n\n"


def _sse(event: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(event, default=str)}\n\n".encode("utf-8")


class SessionActivityRegistry:
    """Process-wide registry of per-``session_id`` hubs.

    Hubs are created lazily and never explicitly torn down within a process
    lifetime — a bridge session's activity history is small and bounded
    (``_SessionHub.BACKLOG``), and sessions are relatively few compared to,
    say, per-request objects, so leaking one small deque+set per session for
    the life of the process is an acceptable tradeoff for the simplicity of
    not having to coordinate hub teardown with in-flight SSE subscribers.
    """

    def __init__(self) -> None:
        self._hubs: dict[str, _SessionHub] = {}
        self._lock = asyncio.Lock()

    async def _hub(self, session_id: str) -> _SessionHub:
        async with self._lock:
            hub = self._hubs.get(session_id)
            if hub is None:
                hub = _SessionHub()
                self._hubs[session_id] = hub
            return hub

    async def publish(self, session_id: str, kind: EventKind, **payload: Any) -> dict[str, Any]:
        hub = await self._hub(session_id)
        return await hub.publish(kind, **payload)

    async def subscribe(self, session_id: str) -> AsyncIterator[bytes]:
        hub = await self._hub(session_id)
        async for chunk in hub.subscribe():
            yield chunk

    async def subscribe_events(self, session_id: str) -> AsyncIterator[dict[str, Any] | None]:
        """Structured events for in-process consumers (the BYOP thread
        mirror) — same backlog+live semantics as the SSE stream."""
        hub = await self._hub(session_id)
        async for event in hub.subscribe_events():
            yield event


# Single process-wide registry; main.py re-exports for convenience.
registry = SessionActivityRegistry()
