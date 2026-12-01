"""The capability/domain seam — the only domain-aware code in the orchestrator.

Capabilities (canvas, dashboards, BYOP, persona, alerts) import from here;
domains import ``DataDomain``/``McpEndpoint`` from here to describe themselves.
See ``docs/architecture/capability-framework.md`` and ADR-0010.
"""

from central_reporting_agent.framework.domain import DataDomain, McpEndpoint

__all__ = ["DataDomain", "McpEndpoint"]
