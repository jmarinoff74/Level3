"""The live process data sheets, read from the DEV Mart tables through the governed DBX connector.

Used only when the ``dev`` SQL warehouse is configured (``DBX_DEV_SERVER_HOSTNAME`` and
``DBX_DEV_HTTP_PATH``); without it the domain stays on its synthetic sample. The tables store
every column as text, so each column is typed here from its values: times written
``dd-mm-yyyy HH:MM`` in site time become ISO-8601 instants, plain decimals become numbers, and
anything else (lot lists, codes, comments) stays text, which is what the page expects.

A read takes about 20 seconds, longer than the page waits, so the sheets are fetched in the
background at startup and refreshed in the background when older than ten minutes; a request
waits only when no copy has been fetched yet.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import threading
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from central_reporting_core.dbx_connector import catalog, connection, query_spec

LOGGER = logging.getLogger(__name__)

# Product id -> DEV Mart table (names from the Rieti Data Office).
TABLES: dict[str, str] = {
    "pptg": "dp_metric_raw_pptg",
    "fracv": "dp_metric_raw_frv",
    "atd": "dp_metric_raw_cryo_paste_atd",
}
LOT_KEY = "rec_id"

_SITE_TIME_ZONE = ZoneInfo("Europe/Rome")
_TIMESTAMP = re.compile(r"(\d{2})-(\d{2})-(\d{4}) (\d{2}):(\d{2})")
_NUMBER = re.compile(r"-?\d+(\.\d+)?")
# Division by zero upstream, and the one placeholder seen in otherwise numeric columns.
_NO_VALUE = {"", "Infinity", "-Infinity", "NaN", "n/a", "N/A"}
_REFRESH_SECONDS = 600

Row = dict[str, Any]
Sheet = tuple[list[Row], list[Row]]

_cache: dict[str, tuple[float, Sheet]] = {}
_first_load = {product: threading.Lock() for product in TABLES}
_refreshing: set[str] = set()
_refreshing_lock = threading.Lock()


def source(product: str) -> str:
    return f"us_gmsgq_dev.gms_us_mart.{TABLES[product]} (DEV)"


def available(product: str) -> bool:
    table = catalog.get_table(TABLES[product]) if product in TABLES else None
    return table is not None and connection.warehouse_configured(table.warehouse)


async def sheet(product: str) -> Sheet:
    """(lots, columns) of the product's live sheet."""
    return await asyncio.to_thread(_sheet, product)


def warm_in_background() -> None:
    """Fetch every connected sheet once, off the request path."""
    products = [product for product in TABLES if available(product)]
    if products:
        threading.Thread(target=_warm, args=(products,), name="rieti-pisa-live-warm", daemon=True).start()


def _warm(products: list[str]) -> None:
    for product in products:
        try:
            _sheet(product)
        except Exception:  # noqa: BLE001 - a failed warm-up is retried by the first request
            LOGGER.warning("Could not prefetch the live %s sheet", product, exc_info=True)


def _sheet(product: str) -> Sheet:
    cached = _cache.get(product)
    if cached is None:
        with _first_load[product]:
            cached = _cache.get(product)
            if cached is None:
                return _load(product)
    if time.monotonic() - cached[0] > _REFRESH_SECONDS:
        _refresh_in_background(product)
    return cached[1]


def _refresh_in_background(product: str) -> None:
    with _refreshing_lock:
        if product in _refreshing:
            return
        _refreshing.add(product)

    def run() -> None:
        try:
            _load(product)
        except Exception:  # noqa: BLE001 - keep serving the previous copy
            LOGGER.warning("Could not refresh the live %s sheet", product, exc_info=True)
        finally:
            with _refreshing_lock:
                _refreshing.discard(product)

    threading.Thread(target=run, name=f"rieti-pisa-live-{product}", daemon=True).start()


def _load(product: str) -> Sheet:
    table = TABLES[product]
    result = query_spec.validate({"table": table, "limit": query_spec.MAX_LIMIT})
    if not result.ok or result.spec is None:
        raise RuntimeError(f"{table} is not an approved DBX table: {result.reason}")
    loaded = convert(product, connection.fetch_from_warehouse(result.spec, catalog.get_table(table).warehouse))  # type: ignore[union-attr]
    _cache[product] = (time.monotonic(), loaded)
    return loaded


def convert(product: str, raw_rows: Sequence[Row]) -> Sheet:
    table = catalog.get_table(TABLES[product])
    assert table is not None
    keys = [column.name for column in table.columns]
    texts = [{key: _text(row.get(key)) for key in keys} for row in raw_rows]
    columns = [{"key": key, "kind": _kind(key, [row[key] for row in texts]), "unit": None} for key in keys]
    lots = [{column["key"]: _value(row[column["key"]], column["kind"]) for column in columns} for row in texts]
    lots.sort(key=lambda lot: str(lot.get(LOT_KEY) or ""))
    return lots, columns


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _kind(key: str, values: list[str | None]) -> str:
    present = [value for value in values if value is not None and value not in _NO_VALUE]
    # Lot and batch identifiers are digits too, but they are labels, not quantities.
    if key == LOT_KEY or "lot" in key.lower() or not present:
        return "text"
    if all(_TIMESTAMP.fullmatch(value) for value in present):
        return "timestamp"
    if all(_NUMBER.fullmatch(value) for value in present):
        return "number"
    return "text"


def _value(text: str | None, kind: str) -> str | float | None:
    if text is None:
        return None
    if kind == "text":
        return text
    if text in _NO_VALUE:
        return None
    if kind == "timestamp":
        return _iso_instant(text)
    number = float(text)
    return number if math.isfinite(number) else None


def _iso_instant(text: str) -> str:
    match = _TIMESTAMP.fullmatch(text)
    assert match is not None
    day, month, year, hour, minute = (int(part) for part in match.groups())
    local = datetime(year, month, day, hour, minute, tzinfo=_SITE_TIME_ZONE)
    return local.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
