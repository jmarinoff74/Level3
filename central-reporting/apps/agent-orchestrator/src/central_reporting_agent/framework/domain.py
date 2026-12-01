"""What a data domain may contribute to the platform.

Capabilities never name a domain — they ask the registry what is installed and
use whatever each one offers. See ``docs/architecture/capability-framework.md``
and ADR-0010.

Fields land per refactor stage. This module carries the agent-facing half
(MCP endpoint, prompt skill, turn steering, composer assistant); dataset
queries, canvas section kinds, note bindings, catalogs, lineage providers and
domain-owned routers are added to ``DataDomain`` as those capabilities move.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class McpEndpoint:
    """Where a domain's MCP server lives, resolved at connect time so an
    operator can retarget it without a redeploy."""

    server_name: str
    default_url: str = ""
    url_env: tuple[str, ...] = ()
    # Env var holding a bearer token, for domains behind an authenticated MCP.
    token_env: str | None = None
    # ``module.path:attribute`` of the FastMCP object, when the server ships in
    # this deployment. The orchestrator then imports it and calls its tools in
    # process instead of over HTTP; the URL is only for out-of-process clients.
    server_ref: str = ""

    def url(self) -> str:
        for name in self.url_env:
            value = os.getenv(name)
            if value:
                return value
        return self.default_url

    def headers(self) -> dict[str, str]:
        token = os.getenv(self.token_env) if self.token_env else None
        return {"Authorization": f"Bearer {token}"} if token else {}


@dataclass(frozen=True)
class DataDomain:
    """One passenger: its MCP, its knowledge, its face in the composer.

    Only ``id`` and ``label`` are required — a domain contributes what it has,
    and capabilities degrade to "this domain doesn't support that" rather than
    failing.
    """

    id: str
    label: str
    # Display order wherever domains are listed (composer chips, prompt
    # sections); ties break on id so assembly is reproducible.
    order: int = 100
    # Fail-open kill switch. A disabled domain is dropped by the registry, so
    # its tools, assistant, skill, datasets and app never reach any surface.
    # A runtime feature flag may override this either way; see framework.flags.
    enabled: bool = True
    # Pins this domain's ConfigCat key instead of deriving ``is<AppLabel>Enabled``.
    flag_key: str = ""
    mcp: McpEndpoint | None = None
    # Markdown appended to the agent's system prompt: schema facts, code
    # values, business rules, answer style.
    skill: str = ""
    # Extra steering when this domain's assistant is picked in the composer.
    steering: str = ""
    # ChatKit composer assistant (id/label/icon/greeting/prompts),
    # merged into the public app config. Its id may differ from the domain id.
    assistant: Mapping[str, Any] | None = field(default=None)
    # Optional server-only OpenAI settings for this assistant. Never changes
    # the shared base agent or the public composer model identifiers.
    agent_settings: Mapping[str, Any] | None = field(default=None)
    # Shell app this domain contributes to the frontend rail
    # (id/label/shortLabel/home/assistantId). ``id`` is the frontend-facing app
    # id and may differ from the domain id; the rest default off this domain.
    app: Mapping[str, Any] | None = field(default=None)
    # Answers QuerySpec -> ResultSet, which is what earns this domain the
    # generic chart/table/kpi/trend canvas kinds and (later) alerting.
    datasets: Any | None = field(default=None)
    # Native canvas section kinds this domain renders itself, by kind name.
    section_kinds: Mapping[str, Any] = field(default_factory=dict)
    # Resolves live values embedded in note prose.
    bindings: Any | None = field(default=None)
    # Maps a saved dashboard widget to the section spec that re-runs its
    # query, so the daily health check can verify it still has data.
    widget_to_section: Any | None = field(default=None)
    # Lets BYOP trace an uploaded report's data back to this source.
    lineage: Any | None = field(default=None)
    # The ``source`` labels in a note binding this domain answers for.
    binding_sources: tuple[str, ...] = ()

    @property
    def assistant_id(self) -> str | None:
        if not self.assistant:
            return None
        value = self.assistant.get("id")
        return str(value) if value else None
