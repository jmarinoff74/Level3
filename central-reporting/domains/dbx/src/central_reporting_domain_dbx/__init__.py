"""Databricks / EDB — Takeda's lab-investigation and microbiology-QC data.

Deferred at runtime by ADR-0003: no connector is started and no MCP is
declared here. The domain exists so the code that would serve it has an owner,
and so turning it on later is a registration rather than a refactor.
"""

from central_reporting_agent.framework import DataDomain
from central_reporting_domain_dbx.bindings import DbxBindings
from central_reporting_domain_dbx.canvas import SECTION_KINDS

DOMAIN = DataDomain(
    id="dbx",
    label="Databricks (EDB)",
    order=40,
    section_kinds=SECTION_KINDS,
    bindings=DbxBindings(),
    binding_sources=("dbx",),
)
