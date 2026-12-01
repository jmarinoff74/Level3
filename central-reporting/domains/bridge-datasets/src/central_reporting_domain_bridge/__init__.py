"""Ingested Source Bridge datasets — the domain every migrated report lands in.

BYOP turns a PowerBI report into governed dashboard widgets bound to real
tables; this domain is what those widgets, and canvas sections over the same
data, read through. It has no MCP of its own: the data is reached via the
bridge's sanctioned read gateway.
"""

from central_reporting_agent.framework import DataDomain
from central_reporting_domain_bridge.canvas import SECTION_KINDS

DOMAIN = DataDomain(
    id="bridge_datasets",
    label="Ingested reports",
    order=30,
    section_kinds=SECTION_KINDS,
)
