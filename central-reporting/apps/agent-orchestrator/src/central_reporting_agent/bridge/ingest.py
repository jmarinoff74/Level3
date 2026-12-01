"""Finalize an ingestion session by creating a real saved dashboard.

Calls ``saved_dashboards.create_dashboard`` directly in-process — Source
Bridge and the main agent now share one FastAPI process, so there's no
reason to round-trip through our own HTTP API to reach a function that's
already in the same interpreter. The caller's ``owner_id`` has already been
validated by the shared ``EntraAuthenticationMiddleware`` for this request,
so there's nothing a self-addressed bearer token would add.
"""

from __future__ import annotations

from typing import Any

from central_reporting_agent import saved_dashboards


class IngestError(Exception):
    pass


async def create_dashboard(*, owner_id: str, title: str, dashboard: dict) -> dict[str, Any]:
    try:
        return await saved_dashboards.create_dashboard(
            owner_id=owner_id,
            dashboard_id=None,
            title=title,
            subtitle=None,
            dashboard=dashboard,
        )
    except Exception as error:  # noqa: BLE001 - surfaced as an ingestion failure, not a crash
        raise IngestError(f"could not create the saved dashboard: {error}") from error
