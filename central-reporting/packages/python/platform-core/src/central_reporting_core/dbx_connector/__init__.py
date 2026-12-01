"""Read-only Databricks (EDB) connector.

Complements the separate metric-store domain with a governed, read-only
bridge to Takeda's Databricks lab-investigation and microbiology-QC tables,
reached via the EDB PostgREST-style gateway (see ``connection.py`` for the
transport rationale). Only ``SELECT``-shaped, allow-listed reads are possible
by construction — there is no SQL text anywhere in this package.
"""

from __future__ import annotations
