"""Which domain can preflight a saved dashboard widget.

The daily health check verifies that every live widget still has data behind
it. Whether a widget is live-bindable, and which section spec re-runs its
query, is domain knowledge — Dashboards the capability only needs to know who
to ask.
"""

from __future__ import annotations

from typing import Any

# Widget kinds with no live binding to preflight: narrative-only prose, and
# pre-rendered trees ingested as-is. Neither is a readiness gap.
UNBOUND_WIDGET_KINDS = frozenset({"note", "staticSnapshot"})


def widget_to_section(widget: dict[str, Any]) -> dict[str, Any] | None:
    """The canvas section spec that re-runs this widget's query, from the
    first installed domain that claims it. None means no domain can check it
    — reported as ``unsupported`` rather than silently passing."""
    from central_reporting_agent.framework import registry

    for domain in registry.domains():
        mapper = getattr(domain, "widget_to_section", None)
        if mapper is None:
            continue
        section = mapper(widget)
        if section is not None:
            return section
    return None
