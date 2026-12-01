"""Exercise real startup hooks and HTTP queries without external services."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx

from central_reporting_agent import main
from central_reporting_agent.framework import external, registry
from central_reporting_core import db
from central_reporting_domain_gsq_leadership import DOMAIN as LEADERSHIP
from central_reporting_domain_gsq_quality import DOMAIN as QUALITY


def test_startup_seeds_before_serving_and_restart_reuses_files(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_DATA_STORAGE", "sqlite")
    monkeypatch.setenv("DEMO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("DASHBOARD_READINESS_SCHEDULER_ENABLED", "false")
    monkeypatch.setattr(registry, "_from_entry_points", lambda: [LEADERSHIP, QUALITY])
    monkeypatch.setattr(external, "load", lambda: [])
    registry.clear_cache()

    async def noop(*args, **kwargs):
        pass

    @asynccontextmanager
    async def no_mcp():
        yield

    class Server:
        aconnect = noop
        aclose = noop

    monkeypatch.setattr(main, "resolve_openai_api_key", lambda: None)
    monkeypatch.setattr(main.flags, "configure", lambda: None)
    monkeypatch.setattr(main.flags, "close", lambda: None)
    monkeypatch.setattr(main.inprocess_mcp, "running_servers", no_mcp)
    monkeypatch.setattr(main, "TakGenServer", Server)
    monkeypatch.setattr(main, "_warm_home_cache", noop)
    monkeypatch.setattr(main, "_reattach_byop_mirrors", noop)
    monkeypatch.setattr(main.adherence_packs, "warm_packs_forever", noop)
    monkeypatch.setattr(main, "query_cache", SimpleNamespace(kafka_enabled=False, close=noop))
    monkeypatch.setattr(db, "close_pg_pool", noop)
    monkeypatch.setattr(main.bridge, "close_pool", noop)

    async def exercise():
        for _ in range(2):
            async with main.app.router.lifespan_context(main.app):
                files = sorted(tmp_path.glob("*.sqlite3"))
                assert len(files) == 2  # Created before any query.
                before = [(p.stat().st_ino, p.stat().st_mtime_ns) for p in files]
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=main.app), base_url="http://test"
                ) as client:
                    assert (await client.get("/api/health")).status_code == 200
                    for domain, dataset, count in (("gsq_leadership", "projects", 60), ("gsq_quality", "lots", 28)):
                        response = await client.post(f"/api/domain/{domain}/query", json={"dataset": dataset})
                        assert response.status_code == 200, response.text
                        assert len(response.json()["rows"]) == count
                        assert response.json()["meta"]["demo"] is True
                assert [(p.stat().st_ino, p.stat().st_mtime_ns) for p in files] == before
            yield_snapshot.append(before)
        assert yield_snapshot[0] == yield_snapshot[1]

    yield_snapshot = []
    try:
        asyncio.run(exercise())
    finally:
        registry.clear_cache()
