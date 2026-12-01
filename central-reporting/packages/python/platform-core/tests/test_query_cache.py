from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from central_reporting_core.query_cache import (
    CacheSettings,
    QueryCache,
    parse_invalidation_tables,
    table_aliases,
)


def _local_cache() -> QueryCache:
    return QueryCache(
        CacheSettings(
            enabled=True,
            backend="memory",
            ttl_seconds=60,
            max_entries=2,
            redis_url=None,
            redis_host=None,
            redis_port=6379,
            redis_cluster=False,
            redis_ssl=False,
            kafka_bootstrap_servers=None,
            kafka_topic=None,
            kafka_group_id="test",
        )
    )


@pytest.mark.parametrize("backend", [None, "", "invalid", "memory"])
def test_memory_is_default_even_when_redis_is_configured(monkeypatch, backend):
    if backend is None:
        monkeypatch.delenv("QUERY_CACHE_BACKEND", raising=False)
    else:
        monkeypatch.setenv("QUERY_CACHE_BACKEND", backend)
    monkeypatch.setenv("REDIS_URL", "redis://unused.example:6379/0")
    settings = CacheSettings.from_environment()
    assert settings.backend == "memory"
    cache = QueryCache(settings)
    assert asyncio.run(cache._redis_client()) is None


def test_redis_remains_an_explicit_opt_in(monkeypatch):
    monkeypatch.setenv("QUERY_CACHE_BACKEND", "redis")
    monkeypatch.setenv("REDIS_URL", "redis://unused.example:6379/0")
    assert CacheSettings.from_environment().backend == "redis"


def test_lru_fallback_reuses_a_result_and_invalidates_by_source_table() -> None:
    async def run() -> None:
        cache = _local_cache()
        calls = 0

        async def build() -> dict[str, int]:
            nonlocal calls
            calls += 1
            return {"call": calls}

        first = await cache.get_or_set("metric-query", {"metric": "Yield"}, build, tables=("gxp_metric.ref_metric",))
        second = await cache.get_or_set("metric-query", {"metric": "Yield"}, build, tables=("gxp_metric.ref_metric",))
        assert first == second == {"call": 1}
        assert await cache.invalidate_tables(["gxp_metric.ref_metric"]) == 1
        assert await cache.get_or_set(
            "metric-query", {"metric": "Yield"}, build, tables=("gxp_metric.ref_metric",)
        ) == {"call": 2}

    asyncio.run(run())


def test_lru_fallback_evicts_oldest_entry_at_capacity() -> None:
    async def run() -> None:
        cache = _local_cache()
        calls = 0

        async def build() -> int:
            nonlocal calls
            calls += 1
            return calls

        await cache.get_or_set("query", {"id": 1}, build)
        await cache.get_or_set("query", {"id": 2}, build)
        await cache.get_or_set("query", {"id": 3}, build)
        assert await cache.get_or_set("query", {"id": 1}, build) == 4

    asyncio.run(run())


def test_invalidation_event_supports_existing_table_payload_shapes() -> None:
    assert parse_invalidation_tables('{"tables": ["gxp_metric.ref_metric"]}') == {"gxp_metric.ref_metric"}
    assert parse_invalidation_tables({"table_name": "gxp_metric.txn_metric_dtl"}) == {"gxp_metric.txn_metric_dtl"}
    assert parse_invalidation_tables("gxp_metric.ref_metric,gxp_metric.txn_metric_dtl") == {
        "gxp_metric.ref_metric",
        "gxp_metric.txn_metric_dtl",
    }


def test_bare_table_event_invalidates_a_schema_qualified_dependency() -> None:
    async def run() -> None:
        cache = _local_cache()
        calls = 0

        async def build() -> int:
            nonlocal calls
            calls += 1
            return calls

        assert await cache.get_or_set("query", {"id": 1}, build, tables=("gxp_metric.ref_metric",)) == 1
        assert table_aliases('"gxp_metric"."ref_metric"') == {
            "gxp_metric.ref_metric",
            "ref_metric",
        }
        assert await cache.invalidate_tables(["ref_metric"]) == 1
        assert await cache.get_or_set("query", {"id": 1}, build, tables=("gxp_metric.ref_metric",)) == 2

    asyncio.run(run())


def test_concurrent_cold_misses_share_one_cache_fill() -> None:
    async def run() -> None:
        cache = _local_cache()
        calls = 0
        release = asyncio.Event()

        async def build() -> int:
            nonlocal calls
            calls += 1
            await release.wait()
            return 42

        first = asyncio.create_task(cache.get_or_set("summary", {}, build))
        second = asyncio.create_task(cache.get_or_set("summary", {}, build))
        await asyncio.sleep(0)
        release.set()

        assert await asyncio.gather(first, second) == [42, 42]
        assert calls == 1

    asyncio.run(run())


def test_cancelled_waiter_does_not_cancel_the_cache_fill() -> None:
    async def run() -> None:
        cache = _local_cache()
        started = asyncio.Event()
        release = asyncio.Event()

        async def build() -> str:
            started.set()
            await release.wait()
            return "ready"

        waiter = asyncio.create_task(cache.get_or_set("summary", {}, build))
        await started.wait()
        waiter.cancel()
        with suppress(asyncio.CancelledError):
            await waiter
        release.set()
        await asyncio.sleep(0)

        assert await cache.get_or_set("summary", {}, build) == "ready"

    from contextlib import suppress

    asyncio.run(run())


def test_redis_hit_keeps_remaining_ttl_when_promoted_to_local_cache(monkeypatch) -> None:
    async def run() -> None:
        cache = _local_cache()

        class Redis:
            async def get(self, key):
                return '{"cached": true}'

            async def pttl(self, key):
                return 1000

        async def client():
            return Redis()

        async def build():
            raise AssertionError("fresh Redis hit must not rebuild")

        monkeypatch.setattr(cache, "_redis_client", client)
        import time

        before = time.monotonic()
        assert await cache.get_or_set("facets", {}, build, ttl_seconds=21600) == {"cached": True}
        expiry = next(iter(cache._entries.values()))[0]
        assert before < expiry <= time.monotonic() + 1

    asyncio.run(run())


def test_byte_budget_and_large_entry_bypass():
    async def run():
        cache = _local_cache()
        cache.settings = replace(cache.settings, max_entries=512, max_bytes=5000, max_entry_bytes=2500)
        for number in range(30):
            await cache.get_or_set("sized", number, lambda: asyncio.sleep(0, result={"value": "x" * 1000}))
            assert cache.memory_stats["retained_bytes"] <= 5000
        assert len(cache._entries) < 5
        before = cache.memory_stats["entries"]
        await cache.get_or_set("oversized", {}, lambda: asyncio.sleep(0, result="x" * 10000))
        assert cache.memory_stats["entries"] == before
        assert cache._key("oversized", {}) not in cache._entries
        await cache.invalidate_tables(["unused"])
        for key in list(cache._entries):
            cache._drop_local(key)
        assert cache.memory_stats["retained_bytes"] == 0

    asyncio.run(run())


def test_cache_fill_finishes_and_stores_without_any_waiter():
    async def run():
        cache = _local_cache()
        started, release = asyncio.Event(), asyncio.Event()

        async def build():
            started.set()
            await release.wait()
            return {"done": True}

        waiter = asyncio.create_task(cache.get_or_set("orphan", {}, build))
        await started.wait()
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        release.set()
        await asyncio.gather(*cache._inflight.values())
        assert not cache._inflight
        assert cache._entries[cache._key("orphan", {})][1] == {"done": True}

    asyncio.run(run())


def test_fill_timeout_is_not_cached_and_cleans_up():
    async def run():
        cache = _local_cache()
        cache.settings = replace(cache.settings, fill_timeout_seconds=0.01)
        with pytest.raises(TimeoutError):
            await cache.get_or_set("slow", {}, lambda: asyncio.sleep(10))
        assert not cache._inflight and not cache._entries

    asyncio.run(run())


def test_fill_timeout_override_is_scoped_and_still_bounded():
    async def run():
        cache = _local_cache()
        cache.settings = replace(cache.settings, fill_timeout_seconds=0.01)
        assert await cache.get_or_set(
            "cold-summary", {}, lambda: asyncio.sleep(0.03, result=42), fill_timeout_seconds=1
        ) == 42
        with pytest.raises(TimeoutError):
            await cache.get_or_set("ordinary", {}, lambda: asyncio.sleep(10))
        with pytest.raises(TimeoutError):
            await cache.get_or_set("bounded", {}, lambda: asyncio.sleep(10), fill_timeout_seconds=0.02)
        assert not cache._inflight
        assert cache.memory_stats["entries"] == 1

    asyncio.run(run())


def test_invalidation_during_fill_does_not_repopulate_stale_data():
    async def run():
        cache = _local_cache()
        started, release = asyncio.Event(), asyncio.Event()

        async def build():
            started.set()
            await release.wait()
            return 1

        task = asyncio.create_task(cache.get_or_set("query", {}, build, tables=["table"]))
        await started.wait()
        await cache.invalidate_tables(["table"])
        release.set()
        assert await task == 1
        assert not cache._entries

    asyncio.run(run())
