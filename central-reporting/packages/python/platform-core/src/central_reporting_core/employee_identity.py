"""Resolve an authenticated username to the platform's canonical employee
identity — ``gxp_uam.ref_emp_info.emp_id`` — instead of storing every owned
row keyed by a free-text username alone.

Every real per-user table already on this platform (``gxp_core.txn_user_pref``,
``txn_bridge_content_user``, ``txn_bridge_user_preset``, ``txn_bridge_app_user``)
references its owner via ``emp_id integer``, a foreign key onto
``gxp_uam.ref_emp_info`` (271k rows; ``emp_netw_id`` is the AD/Entra login,
e.g. ``abc47``) — never a denormalized username column. This module is the
one place that join happens, so every ``gxp_gen_ai`` table can carry the same
``emp_id`` alongside its existing ``*_own_user_id`` column without every
caller re-deriving the lookup.

``emp_id`` stays nullable everywhere it's stored: a dev/test/service account
with no HR record simply resolves to ``None``, same as any other app on this
schema already tolerates.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from central_reporting_core.db import query, use_postgres_dialect

_REF_EMP_INFO = "gxp_uam.ref_emp_info"

# emp_id resolution changes on the order of "someone joined/left the company",
# not per-request — a short in-process cache avoids a DB round trip on every
# canvas/dashboard/chat write without risking long-lived staleness.
_CACHE_TTL_SECONDS = 15 * 60


@dataclass(frozen=True)
class _CacheEntry:
    emp_id: int | None
    expires_at: float


_cache: dict[str, _CacheEntry] = {}


def _normalize_username(username: str) -> str:
    return username.strip().lower()


async def resolve_emp_id(username: str | None) -> int | None:
    """Return the ``emp_id`` for an Entra/AD username, or ``None`` when the
    username is blank or has no matching ``ref_emp_info`` row (dev/test/
    service accounts, or an account not yet synced from HR) — never raises
    for an unresolvable username, since owners of `gxp_gen_ai` rows are not
    required to be real employees.

    Under a non-Postgres dialect (SQLite local dev) ``gxp_uam`` doesn't
    exist at all, so resolution always returns ``None`` rather than erroring.
    """
    if not username or not username.strip():
        return None
    if not use_postgres_dialect():
        return None

    key = _normalize_username(username)
    now = time.monotonic()
    cached = _cache.get(key)
    if cached is not None and cached.expires_at > now:
        return cached.emp_id

    rows = await query(
        f"SELECT emp_id FROM {_REF_EMP_INFO} WHERE LOWER(TRIM(emp_netw_id)) = ? LIMIT 1",
        (key,),
    )
    emp_id = int(rows[0]["emp_id"]) if rows else None
    _cache[key] = _CacheEntry(emp_id=emp_id, expires_at=now + _CACHE_TTL_SECONDS)
    return emp_id


def clear_cache() -> None:
    """Test-only: drop every cached resolution."""
    _cache.clear()
