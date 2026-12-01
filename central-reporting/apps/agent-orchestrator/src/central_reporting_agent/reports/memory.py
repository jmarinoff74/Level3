"""BYOP answers remembered as the user's preferences, on the core MCP memory contract.

The core MCP's memory tools (``store_memory`` / ``obtain_memory``) keep
``txn_user_memory`` in Postgres, resolve the user from Entra and check access
against ONE. This PoC keeps the same table shape and rules in its own SQLite
file instead, so the data could move across unchanged:

- One row per revision. A change supersedes the current row and inserts
  ``revision_num + 1``; the etag is ``"memory-<revision_num>"``.
- ``kind_cd`` PREFERENCE, ``scope_cd`` USER, ``purpose_cd`` BYOP_MAPPING, and
  ``topic_cd`` TABLE / COLUMN / MEASURE. ``memory_key_tx`` is the Power BI name
  (``Lab Tests.Reviewer``), ``resource_id`` the target domain, and
  ``value_json_obj`` ``{"target": ...}`` (null when the user left it out).
- ``operation_id`` makes a write idempotent.

BYOP stores one when the user answers a follow-up and reads them back on the
next upload, so the same field is mapped without asking again.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from threading import Lock
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS txn_user_memory (
  memory_version_id TEXT PRIMARY KEY, memory_id TEXT NOT NULL, revision_num INTEGER NOT NULL,
  tenant_id TEXT NOT NULL, owner_emp_id TEXT NOT NULL, kind_cd TEXT NOT NULL, scope_cd TEXT NOT NULL,
  resource_id TEXT, scope_key_tx TEXT NOT NULL, purpose_cd TEXT NOT NULL, topic_cd TEXT NOT NULL,
  memory_key_tx TEXT NOT NULL, value_json_obj TEXT NOT NULL, source_cd TEXT NOT NULL, source_message_ref_tx TEXT,
  status_cd TEXT NOT NULL, superseded_at TEXT, operation_id TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL,
  recorded_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS txn_user_memory_active ON txn_user_memory (owner_emp_id, purpose_cd, status_cd);
"""

TENANT = "central-reporting-poc"
PURPOSE = "BYOP_MAPPING"
TOPICS = {"tables": "TABLE", "columns": "COLUMN", "measures": "MEASURE"}
GROUPS = {topic: group for group, topic in TOPICS.items()}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class MappingMemory:
    def __init__(self, db: sqlite3.Connection, lock: Lock) -> None:
        self._db, self._lock = db, lock
        with self._lock:
            self._db.executescript(SCHEMA)

    def store(self, owner: str, domain: str, group: str, key: str, target: str | None, *, source_ref: str) -> str:
        """Create or correct one preference; returns its etag."""
        topic = TOPICS[group]
        scope_key = f"{domain}:{topic}:{key}"
        now = _now()
        with self._lock, self._db:
            current = self._db.execute(
                "SELECT memory_version_id, memory_id, revision_num, value_json_obj FROM txn_user_memory "
                "WHERE owner_emp_id = ? AND scope_key_tx = ? AND purpose_cd = ? AND status_cd = 'ACTIVE'",
                (owner, scope_key, PURPOSE),
            ).fetchone()
            value = json.dumps({"target": target})
            if current and current[3] == value:
                return f"memory-{current[2]}"
            if current:
                self._db.execute(
                    "UPDATE txn_user_memory SET status_cd = 'SUPERSEDED', superseded_at = ? "
                    "WHERE memory_version_id = ?",
                    (now, current[0]),
                )
            memory_id, revision = (current[1], current[2] + 1) if current else (f"mem_{uuid.uuid4().hex[:16]}", 1)
            self._db.execute(
                "INSERT INTO txn_user_memory (memory_version_id, memory_id, revision_num, tenant_id, owner_emp_id, "
                "kind_cd, scope_cd, resource_id, scope_key_tx, purpose_cd, topic_cd, memory_key_tx, value_json_obj, "
                "source_cd, source_message_ref_tx, status_cd, operation_id, created_at, recorded_at) "
                "VALUES (?, ?, ?, ?, ?, 'PREFERENCE', 'USER', ?, ?, ?, ?, ?, ?, 'BYOP_ANSWER', ?, 'ACTIVE', ?, ?, ?)",
                (
                    f"{memory_id}.r{revision}",
                    memory_id,
                    revision,
                    TENANT,
                    owner,
                    domain,
                    scope_key,
                    PURPOSE,
                    topic,
                    key,
                    value,
                    source_ref,
                    str(uuid.uuid4()),
                    now,
                    now,
                ),
            )
        return f"memory-{revision}"

    def obtain(self, owner: str, domain: str) -> dict[str, dict[str, Any]]:
        """The user's active BYOP answers for a domain, as ``{group: {key: target}}``."""
        with self._lock:
            rows = self._db.execute(
                "SELECT topic_cd, memory_key_tx, value_json_obj FROM txn_user_memory WHERE owner_emp_id = ? "
                "AND resource_id = ? AND purpose_cd = ? AND status_cd = 'ACTIVE'",
                (owner, domain, PURPOSE),
            ).fetchall()
        remembered: dict[str, dict[str, Any]] = {}
        for topic, key, value in rows:
            remembered.setdefault(GROUPS[topic], {})[key] = json.loads(value).get("target")
        return remembered
