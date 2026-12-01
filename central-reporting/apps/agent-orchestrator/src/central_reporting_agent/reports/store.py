"""Where BYOP ingestions and published report versions live in the PoC.

A disposable SQLite file next to the demo fixtures (``DEMO_DATA_STORAGE=sqlite``),
or an in-process database otherwise. It is never the fixture file itself: the
fixtures stay read-only. The tables follow the My Reports design:
``report_catalog`` (one row per report, pointing at its current version),
``txn_report_version`` (the immutable JSON definition of each published
version) and ``txn_report_ingestion`` (one BYOP upload, its extraction and the
user's mapping choices). No Postgres table is created.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from datetime import UTC, datetime
from threading import Lock
from typing import Any

from central_reporting_agent.reports import one_widgets

from central_reporting_core.demo_fixture import data_directory

from central_reporting_agent.reports.memory import MappingMemory

FILE_NAME = "reports-poc-v1.sqlite3"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS report_catalog (
  report_id TEXT PRIMARY KEY, domain_cd TEXT NOT NULL, title_nm TEXT NOT NULL, description_tx TEXT,
  source_cd TEXT NOT NULL, owner_id TEXT NOT NULL, current_version_id TEXT, ingestion_id TEXT,
  crt_dtz TEXT NOT NULL, upd_dtz TEXT NOT NULL, superseded_by_report_id TEXT);
CREATE TABLE IF NOT EXISTS txn_report_version (
  version_id TEXT PRIMARY KEY, report_id TEXT NOT NULL, version_num INTEGER NOT NULL,
  definition_json TEXT NOT NULL, etag_tx TEXT NOT NULL, crt_by_id TEXT NOT NULL, crt_dtz TEXT NOT NULL,
  UNIQUE (report_id, version_num));
CREATE TABLE IF NOT EXISTS txn_report_ingestion (
  ingestion_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, domain_cd TEXT NOT NULL, file_nm TEXT NOT NULL,
  status_cd TEXT NOT NULL, extraction_json TEXT NOT NULL, overrides_json TEXT NOT NULL, report_id TEXT,
  context_tx TEXT,
  crt_dtz TEXT NOT NULL, upd_dtz TEXT NOT NULL);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class ReportStore:
    def __init__(self, path: str | None = None) -> None:
        if path is None:
            sqlite_mode = (os.getenv("DEMO_DATA_STORAGE") or "memory").strip().lower() == "sqlite"
            if sqlite_mode:
                directory = data_directory()
                directory.mkdir(parents=True, exist_ok=True)
                path = str(directory / FILE_NAME)
            else:
                path = ":memory:"
        self.path = path
        self.one_library = one_widgets.load_library()
        self._lock = Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(_SCHEMA)
            columns = {row[1] for row in self._db.execute("PRAGMA table_info(txn_report_ingestion)")}
            if "context_tx" not in columns:  # files made before the BYOP context note
                self._db.execute("ALTER TABLE txn_report_ingestion ADD COLUMN context_tx TEXT")
            columns = {row[1] for row in self._db.execute("PRAGMA table_info(report_catalog)")}
            if "superseded_by_report_id" not in columns:
                self._db.execute("ALTER TABLE report_catalog ADD COLUMN superseded_by_report_id TEXT")
        self.memory = MappingMemory(self._db, self._lock)

    def _all(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(row) for row in self._db.execute(sql, params)]

    def _one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        rows = self._all(sql, params)
        return rows[0] if rows else None

    def _write(self, sql: str, params: tuple[Any, ...]) -> None:
        with self._lock, self._db:
            self._db.execute(sql, params)

    # Reports ---------------------------------------------------------------

    def list_reports(self, domain: str) -> list[dict[str, Any]]:
        return self._all(
            "SELECT c.*, v.version_num, v.definition_json FROM report_catalog c "
            "JOIN txn_report_version v ON v.version_id = c.current_version_id "
            "WHERE c.domain_cd = ? AND c.superseded_by_report_id IS NULL ORDER BY c.upd_dtz DESC",
            (domain,),
        )

    def get_report(self, report_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM report_catalog WHERE report_id = ?", (report_id,))

    def find_one_page(self, field: str, identifier: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
        if field == "dashboard_id":
            predicate = "json_extract(page.value, '$.dashboard_id') = ?"
        elif field == "widget_id":
            predicate = (
                "EXISTS (SELECT 1 FROM json_each(page.value, '$.records') record "
                "WHERE json_extract(record.value, '$.widget.widget_id') = ?)"
            )
        else:
            raise ValueError("invalid ONE identity field")
        row = self._one(
            "SELECT v.report_id, v.version_num, page.value AS one_page FROM txn_report_version v "
            "JOIN json_each(v.definition_json, '$.one_pages') page WHERE " + predicate,
            (identifier,),
        )
        return (row, json.loads(row["one_page"])) if row else None

    def find_by_source(self, domain: str, source: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM report_catalog WHERE domain_cd = ? AND source_cd = ?", (domain, source))

    def get_version(self, report_id: str, version_num: int | None = None) -> dict[str, Any] | None:
        if version_num is None:
            return self._one(
                "SELECT v.* FROM txn_report_version v JOIN report_catalog c "
                "ON c.current_version_id = v.version_id WHERE c.report_id = ?",
                (report_id,),
            )
        return self._one(
            "SELECT * FROM txn_report_version WHERE report_id = ? AND version_num = ?", (report_id, version_num)
        )

    def publish(
        self,
        *,
        domain: str,
        title: str,
        description: str | None,
        source: str,
        owner: str,
        definition: dict[str, Any],
        ingestion_id: str | None,
        report_id: str | None = None,
    ) -> dict[str, Any]:
        now = _now()
        with self._lock, self._db:
            if report_id is None:
                report_id = f"rpt_{uuid.uuid4().hex[:12]}"
                self._db.execute(
                    "INSERT INTO report_catalog (report_id, domain_cd, title_nm, description_tx, source_cd, owner_id, "
                    "ingestion_id, crt_dtz, upd_dtz) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (report_id, domain, title, description, source, owner, ingestion_id, now, now),
                )
            row = self._db.execute(
                "SELECT COALESCE(MAX(version_num), 0) + 1 FROM txn_report_version WHERE report_id = ?", (report_id,)
            ).fetchone()
            version_num = int(row[0])
            body = {**definition, "report_id": report_id, "version": version_num, "title": title, "published_at": now}
            if one_pages := one_widgets.project(body, self.one_library):
                body["one_pages"] = one_pages
            text = json.dumps(body, separators=(",", ":"), default=str)
            etag = hashlib.sha256(text.encode()).hexdigest()[:20]
            version_id = f"{report_id}.v{version_num}"
            self._db.execute(
                "INSERT INTO txn_report_version (version_id, report_id, version_num, definition_json, etag_tx, "
                "crt_by_id, crt_dtz) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (version_id, report_id, version_num, text, etag, owner, now),
            )
            self._db.execute(
                "UPDATE report_catalog SET current_version_id = ?, title_nm = ?, upd_dtz = ? WHERE report_id = ?",
                (version_id, title, now, report_id),
            )
        return {"report_id": report_id, "version": version_num, "etag": etag}

    # Ingestions ------------------------------------------------------------

    def create_ingestion(
        self,
        *,
        owner: str,
        domain: str,
        file_name: str,
        extraction: dict[str, Any],
        overrides: dict[str, Any] | None = None,
        context: str | None = None,
    ) -> str:
        ingestion_id = f"ing_{uuid.uuid4().hex[:12]}"
        now = _now()
        self._write(
            "INSERT INTO txn_report_ingestion (ingestion_id, owner_id, domain_cd, file_nm, status_cd, "
            "extraction_json, overrides_json, context_tx, crt_dtz, upd_dtz) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                ingestion_id,
                owner,
                domain,
                file_name,
                "EXTRACTED",
                json.dumps(extraction),
                json.dumps(overrides or {}),
                context,
                now,
                now,
            ),
        )
        return ingestion_id

    def get_ingestion(self, ingestion_id: str, owner: str) -> dict[str, Any] | None:
        return self._one(
            "SELECT * FROM txn_report_ingestion WHERE ingestion_id = ? AND owner_id = ?", (ingestion_id, owner)
        )

    def list_ingestions(self, owner: str, domain: str) -> list[dict[str, Any]]:
        return self._all(
            "SELECT ingestion_id, file_nm, status_cd, report_id, crt_dtz, upd_dtz "
            "FROM txn_report_ingestion WHERE owner_id = ? AND domain_cd = ? ORDER BY crt_dtz DESC",
            (owner, domain),
        )

    def update_extraction(self, ingestion_id: str, extraction: dict[str, Any]) -> None:
        self._write(
            "UPDATE txn_report_ingestion SET extraction_json = ?, upd_dtz = ? WHERE ingestion_id = ?",
            (json.dumps(extraction), _now(), ingestion_id),
        )

    def update_ingestion(
        self, ingestion_id: str, *, status: str, overrides: dict[str, Any] | None = None, report_id: str | None = None
    ) -> None:
        self._write(
            "UPDATE txn_report_ingestion SET status_cd = ?, overrides_json = COALESCE(?, overrides_json), "
            "report_id = COALESCE(?, report_id), upd_dtz = ? WHERE ingestion_id = ?",
            (status, json.dumps(overrides) if overrides is not None else None, report_id, _now(), ingestion_id),
        )
