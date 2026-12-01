"""Optional two-tier cache for read-only Central Reporting queries.

The PoC defaults to a bounded, TTL-aware in-memory LRU in every environment.
Redis is an explicit opt-in shared cache with the same bounded local fallback;
neither Redis nor Kafka is a runtime dependency.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sys
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any

from redis import asyncio as redis_async
from redis.asyncio.cluster import ClusterNode, RedisCluster
from redis.exceptions import RedisClusterException, RedisError

logger = logging.getLogger(__name__)

DEFAULT_TTL_SECONDS = 3 * 60 * 60
CACHE_PREFIX = "central-reporting:query"


def retained_size(value: Any, seen: set[int] | None = None) -> int:
    """Conservative per-entry Python size, not JSON length or process RSS."""
    seen = set() if seen is None else seen
    if id(value) in seen:
        return 0
    seen.add(id(value))
    size = sys.getsizeof(value)
    if isinstance(value, dict):
        size += sum(retained_size(k, seen) + retained_size(v, seen) for k, v in value.items())
    elif isinstance(value, (list, tuple, set, frozenset)):
        size += sum(retained_size(v, seen) for v in value)
    elif hasattr(value, "__dict__"):
        size += retained_size(vars(value), seen)
    return size


def _truthy(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in sorted(value.items(), key=lambda item: str(item[0]))}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    return value


def normalise_table(table: str) -> str:
    """Return a stable, schema-qualified cache-invalidation table name."""
    return ".".join(part.strip().strip('"').lower() for part in table.strip().split(".") if part.strip())


def table_aliases(table: str) -> frozenset[str]:
    """Return schema-qualified and bare aliases for an invalidation table.

    Kafka publishers may emit either ``gxp_metric.ref_metric`` or
    ``ref_metric`` for the same source. Tracking both forms lets one table
    event invalidate every SQL-template result that depends on it.
    """
    normalized = normalise_table(table)
    if not normalized:
        return frozenset()
    return frozenset({normalized, normalized.rsplit(".", 1)[-1]})


def parse_invalidation_tables(payload: bytes | str | dict[str, Any] | list[Any]) -> set[str]:
    """Accept the table event shapes used by existing cache publishers."""
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8", errors="replace")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            payload = [part.strip() for part in payload.split(",")]

    values: Any
    if isinstance(payload, dict):
        values = (
            payload.get("tables")
            or payload.get("table_names")
            or payload.get("table")
            or payload.get("table_name")
            or []
        )
    else:
        values = payload
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, list):
        return set()
    return {normalise_table(value) for value in values if isinstance(value, str) and value.strip()}


@dataclass(frozen=True)
class CacheSettings:
    enabled: bool
    # "memory" (default) uses only the in-process LRU, even with REDIS_* set;
    # explicit "redis" uses Redis when reachable with the LRU as fallback.
    backend: str
    ttl_seconds: int
    max_entries: int
    redis_url: str | None
    redis_host: str | None
    redis_port: int
    redis_cluster: bool
    redis_ssl: bool
    kafka_bootstrap_servers: str | None
    kafka_topic: str | None
    kafka_group_id: str
    max_bytes: int = 16 * 1024 * 1024
    max_entry_bytes: int = 1024 * 1024
    fill_timeout_seconds: float = 60

    @classmethod
    def from_environment(cls) -> "CacheSettings":
        host = (os.getenv("REDIS_HOST") or "").strip()
        port = int((os.getenv("REDIS_PORT") or "6379").strip())
        url = (os.getenv("REDIS_URL") or "").strip()
        if not url and host:
            username = (os.getenv("REDIS_USERNAME") or "").strip()
            password = (os.getenv("REDIS_PASSWORD") or "").strip()
            credentials = ""
            if username or password:
                credentials = f"{username}:{password}@"
            url = f"redis://{credentials}{host}:{port}/{os.getenv('REDIS_DB', '0')}"
        backend = (os.getenv("QUERY_CACHE_BACKEND") or "memory").strip().lower()
        if backend not in {"redis", "memory"}:
            logger.warning("unknown QUERY_CACHE_BACKEND=%r; using 'memory'", backend)
            backend = "memory"
        return cls(
            enabled=_truthy(os.getenv("QUERY_CACHE_ENABLED"), default=True),
            backend=backend,
            ttl_seconds=max(0, int(os.getenv("QUERY_CACHE_TTL_SECONDS", str(DEFAULT_TTL_SECONDS)))),
            max_entries=max(1, int(os.getenv("QUERY_CACHE_MAX_ENTRIES", "512"))),
            redis_url=url or None,
            redis_host=host or None,
            redis_port=port,
            # The shared metric GraphQL cache uses AWS ElastiCache cluster mode.
            # Detect its conventional configuration endpoint by default, while
            # retaining an explicit opt-out for a standalone local Redis.
            redis_cluster=_truthy(os.getenv("REDIS_CLUSTER_ENABLED"), default=host.startswith("clustercfg.")),
            redis_ssl=_truthy(os.getenv("REDIS_SSL"), default=host.startswith("clustercfg.")),
            kafka_bootstrap_servers=(os.getenv("CACHE_KAFKA_BOOTSTRAP_SERVERS") or "").strip() or None,
            kafka_topic=(os.getenv("CACHE_KAFKA_TOPIC") or "").strip() or None,
            kafka_group_id=os.getenv("CACHE_KAFKA_GROUP_ID", "central-reporting-cache-invalidator"),
            max_bytes=max(0, int(os.getenv("QUERY_CACHE_MAX_BYTES", str(16 * 1024 * 1024)))),
            max_entry_bytes=max(0, int(os.getenv("QUERY_CACHE_MAX_ENTRY_BYTES", str(1024 * 1024)))),
            fill_timeout_seconds=max(1, float(os.getenv("QUERY_CACHE_FILL_TIMEOUT_SECONDS", "60"))),
        )


class QueryCache:
    """Bounded in-memory read-through cache with optional Redis backing."""

    def __init__(self, settings: CacheSettings | None = None) -> None:
        self.settings = settings or CacheSettings.from_environment()
        self._entries: OrderedDict[str, tuple[float, Any, frozenset[str]]] = OrderedDict()
        self._inflight: dict[str, asyncio.Task[Any]] = {}
        self._entry_sizes: dict[str, int] = {}
        self._local_bytes = 0
        self._generation = 0
        self._lock = asyncio.Lock()
        self._redis: Any | None = None
        self._redis_checked = False
        self._redis_retry_after = 0.0

    @property
    def kafka_enabled(self) -> bool:
        return bool(self.settings.kafka_bootstrap_servers and self.settings.kafka_topic)

    @staticmethod
    def _key(namespace: str, payload: Any) -> str:
        from central_reporting_core.db import po_adh_source_id

        canonical = json.dumps(_jsonable(payload), sort_keys=True, separators=(",", ":"), default=str)
        # Entries are scoped to the po_adh source, so switching databases never serves the other's rows.
        digest = hashlib.sha256(f"{namespace}:{po_adh_source_id()}:{canonical}".encode()).hexdigest()
        return f"{CACHE_PREFIX}:{digest}"

    @staticmethod
    def _table_key(table: str) -> str:
        return f"{CACHE_PREFIX}:table:{normalise_table(table)}"

    async def _redis_client(self) -> Any | None:
        if self.settings.backend == "memory":
            return None
        if not self.settings.redis_url or time.monotonic() < self._redis_retry_after:
            return None
        if self._redis is not None:
            return self._redis
        try:
            if self.settings.redis_cluster:
                if not self.settings.redis_host:
                    raise RedisError("REDIS_HOST is required when REDIS_CLUSTER_ENABLED=true")
                client = RedisCluster(
                    startup_nodes=[ClusterNode(self.settings.redis_host, self.settings.redis_port)],
                    decode_responses=True,
                    ssl=self.settings.redis_ssl,
                    ssl_cert_reqs=None if self.settings.redis_ssl else "required",
                    socket_connect_timeout=0.5,
                    socket_timeout=0.5,
                )
            else:
                client = redis_async.from_url(
                    self.settings.redis_url,
                    decode_responses=True,
                    socket_connect_timeout=0.25,
                    socket_timeout=0.25,
                )
            await client.ping()
            self._redis = client
            self._redis_checked = True
            logger.info("query cache using Redis")
            return client
        except (RedisError, RedisClusterException, OSError):
            self._redis_retry_after = time.monotonic() + 30
            if not self._redis_checked:
                logger.warning("Redis unavailable; query cache is using local LRU fallback")
                self._redis_checked = True
            return None

    async def get_or_set(
        self,
        namespace: str,
        payload: Any,
        build: Callable[[], Awaitable[Any]],
        *,
        tables: Iterable[str] = (),
        ttl_seconds: int | None = None,
        stale_grace_seconds: int = 0,
        refresh: bool = False,
        fill_timeout_seconds: float | None = None,
    ) -> Any:
        """Read-through get. ``ttl_seconds`` overrides the global TTL for this
        entry; ``refresh=True`` skips reads and rebuilds in place (background
        warmers); ``stale_grace_seconds`` keeps serving an expired local entry
        for that long when the rebuild itself fails. ``fill_timeout_seconds``
        optionally bounds a specific shared fill independently of its HTTP
        waiters; other fills retain the configured default deadline."""
        ttl = self.settings.ttl_seconds if ttl_seconds is None else max(0, ttl_seconds)
        if not self.settings.enabled or ttl <= 0:
            return await build()

        key = self._key(namespace, payload)
        dependency_tables = frozenset(alias for table in tables for alias in table_aliases(table))
        now = time.monotonic()
        stale: tuple[float, Any] | None = None
        async with self._lock:
            entry = self._entries.get(key)
            if entry:
                if entry[0] > now and not refresh:
                    self._entries.move_to_end(key)
                    return entry[1]
                if stale_grace_seconds > 0 and entry[0] + stale_grace_seconds > now:
                    stale = (entry[0], entry[1])
                else:
                    self._drop_local(key)

        redis_client = await self._redis_client()
        if redis_client is not None and not refresh:
            try:
                encoded = await redis_client.get(key)
                if encoded is not None:
                    value = json.loads(encoded)
                    # Promoting a shared hit must not restart its TTL locally.
                    # A pod reading a six-hour entry at hour five gets at most
                    # its remaining hour, not another six hours of stale data.
                    remaining_ms = await redis_client.pttl(key)
                    if remaining_ms > 0:
                        await self._store_local(key, value, dependency_tables, min(ttl, remaining_ms / 1000))
                        return value
            except (RedisError, RedisClusterException, json.JSONDecodeError):
                self._redis_retry_after = time.monotonic() + 30

        # Coalesce identical cold misses inside this process. Shielding keeps
        # the cache fill alive when a browser/proxy request times out or
        # disconnects, so the next retry can use the completed value.
        async with self._lock:
            task = self._inflight.get(key)
            if task is None:
                generation = self._generation

                async def fill() -> Any:
                    started = time.monotonic()
                    try:
                        value = await asyncio.wait_for(
                            build(),
                            self.settings.fill_timeout_seconds if fill_timeout_seconds is None else fill_timeout_seconds,
                        )
                        # A disconnected waiter must not discard a successful
                        # cache fill. The task owns publication and cleanup.
                        if generation == self._generation:
                            await self._store_local(key, value, dependency_tables, ttl)
                            if redis_client is not None:
                                try:
                                    pipeline = redis_client.pipeline(transaction=False)
                                    pipeline.set(key, json.dumps(value, default=str), ex=ttl)
                                    for table in dependency_tables:
                                        table_key = self._table_key(table)
                                        pipeline.sadd(table_key, key)
                                        # Never shorten the invalidation index
                                        # below the lifetime of another entry.
                                        pipeline.eval(
                                            "local t=redis.call('TTL',KEYS[1]); "
                                            "if t < tonumber(ARGV[1]) then "
                                            "return redis.call('EXPIRE',KEYS[1],ARGV[1]) end; return 0",
                                            1,
                                            table_key,
                                            ttl,
                                        )
                                    await pipeline.execute()
                                except (RedisError, RedisClusterException):
                                    self._redis_retry_after = time.monotonic() + 30
                        elapsed = time.monotonic() - started
                        logger.log(
                            logging.WARNING if elapsed >= 1 else logging.DEBUG,
                            "cache_fill namespace=%s elapsed_ms=%.0f local_bytes=%d",
                            namespace,
                            elapsed * 1000,
                            self._local_bytes,
                        )
                        return value
                    except Exception as error:
                        logger.warning(
                            "cache_fill_failed namespace=%s elapsed_ms=%.0f error_type=%s",
                            namespace,
                            (time.monotonic() - started) * 1000,
                            type(error).__name__,
                        )
                        raise
                    finally:
                        async with self._lock:
                            self._inflight.pop(key, None)

                task = asyncio.create_task(fill(), name=f"query-cache-fill:{namespace}")
                # Observe exceptions even if every request stopped waiting.
                task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
                self._inflight[key] = task
        try:
            value = await asyncio.shield(task)
        except Exception:
            if stale is not None:
                logger.warning("cache rebuild failed for %s; serving stale entry", key, exc_info=True)
                return stale[1]
            raise
        return value

    def _drop_local(self, key: str) -> None:
        self._entries.pop(key, None)
        self._local_bytes -= self._entry_sizes.pop(key, 0)

    @property
    def memory_stats(self) -> dict[str, int]:
        return {
            "entries": len(self._entries),
            "retained_bytes": self._local_bytes,
            "max_bytes": self.settings.max_bytes,
            "inflight": len(self._inflight),
        }

    async def _store_local(self, key: str, value: Any, tables: frozenset[str], ttl: float | None = None) -> None:
        expiry = time.monotonic() + (self.settings.ttl_seconds if ttl is None else ttl)
        entry = (expiry, value, tables)
        # Include fixed per-key bookkeeping in the budget. Objects shared
        # between entries are deliberately counted separately (conservative).
        size = retained_size((key, entry)) + 256
        async with self._lock:
            self._drop_local(key)
            if size > min(self.settings.max_entry_bytes, self.settings.max_bytes):
                return
            self._entries[key] = entry
            self._entry_sizes[key] = size
            self._local_bytes += size
            self._entries.move_to_end(key)
            while len(self._entries) > self.settings.max_entries or self._local_bytes > self.settings.max_bytes:
                self._drop_local(next(iter(self._entries)))

    async def invalidate_tables(self, tables: Iterable[str]) -> int:
        targets = {alias for table in tables if table and table.strip() for alias in table_aliases(table)}
        if not targets:
            return 0
        async with self._lock:
            self._generation += 1
            keys = [key for key, (_, _, deps) in self._entries.items() if deps.intersection(targets)]
            for key in keys:
                self._drop_local(key)

        redis_client = await self._redis_client()
        if redis_client is not None:
            try:
                for table in targets:
                    table_key = self._table_key(table)
                    keys.extend(await redis_client.smembers(table_key))
                    await redis_client.delete(table_key)
                if keys:
                    await redis_client.delete(*set(keys))
            except (RedisError, RedisClusterException):
                self._redis_retry_after = time.monotonic() + 30
        logger.info("invalidated %d cached queries for tables: %s", len(set(keys)), ", ".join(sorted(targets)))
        return len(set(keys))

    async def close(self) -> None:
        tasks = list(self._inflight.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None


async def consume_invalidation_events(cache: QueryCache, stop: asyncio.Event, *, consumer_name: str) -> None:
    """Consume table-change events without affecting application availability."""
    if not cache.kafka_enabled:
        return
    from aiokafka import AIOKafkaConsumer

    consumer = AIOKafkaConsumer(
        cache.settings.kafka_topic,
        bootstrap_servers=cache.settings.kafka_bootstrap_servers,
        # Every runtime needs the event: Redis is shared, but each process has
        # its own LRU fallback. Separate groups avoid one consumer starving the
        # other of its local invalidation.
        group_id=f"{cache.settings.kafka_group_id}-{consumer_name}",
        enable_auto_commit=True,
        auto_offset_reset="latest",
        value_deserializer=lambda value: value,
    )
    try:
        await consumer.start()
        logger.info("query cache consuming invalidation events from %s", cache.settings.kafka_topic)
        while not stop.is_set():
            batch = await consumer.getmany(timeout_ms=1000, max_records=100)
            for messages in batch.values():
                for message in messages:
                    tables = parse_invalidation_tables(message.value)
                    if tables:
                        await cache.invalidate_tables(tables)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("cache invalidation consumer stopped; cache remains available")
    finally:
        await consumer.stop()


query_cache = QueryCache()
