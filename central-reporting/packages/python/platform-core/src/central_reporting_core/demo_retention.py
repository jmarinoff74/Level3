"""Retention window for rows owned by the unauthenticated demo principal.

With ``AUTH_MODE=disabled`` every caller authenticates as
``LOCAL_IDENTITY_USERNAME``, so saved canvases and dashboards are pooled under
one synthetic owner instead of scoped per user. Left alone that pool grows
without bound and nobody can tell whose rows are whose.

Reads for that owner are therefore limited to a trailing window (default 14
days, ``DEMO_RETENTION_DAYS``). Nothing is deleted: older rows simply stop
being returned, so the SCD2 audit trail in ``*_hist`` stays intact and real
Entra-owned rows are never affected.

The cutoff is computed here rather than as SQL ``interval`` arithmetic so the
queries stay dialect-agnostic across Postgres and the SQLite fallback.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from central_reporting_core.auth import LOCAL_IDENTITY_USERNAME

RETENTION_DAYS_ENV = "DEMO_RETENTION_DAYS"
DEFAULT_RETENTION_DAYS = 14


def retention_days() -> int:
    raw = (os.getenv(RETENTION_DAYS_ENV) or "").strip()
    if not raw:
        return DEFAULT_RETENTION_DAYS
    try:
        days = int(raw)
    except ValueError:
        return DEFAULT_RETENTION_DAYS
    return days if days > 0 else DEFAULT_RETENTION_DAYS


def retention_cutoff(owner_id: str) -> datetime | None:
    """Oldest timestamp still visible, or None when the owner is a real user."""
    if owner_id != LOCAL_IDENTITY_USERNAME:
        return None
    return datetime.now(timezone.utc) - timedelta(days=retention_days())
