"""Versioned, disposable SQLite snapshots of committed synthetic generators.

This store is independent of DATABASE_MODE and holds no application/user state.
Only named fixture tables can be read; callers cannot submit SQL.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import tempfile
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from pathlib import Path
from threading import Lock
from typing import Any

LOGGER = logging.getLogger(__name__)


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _data_directory() -> Path:
    configured_root = os.getenv("CENTRAL_REPORTING_ROOT")
    root = (
        Path(configured_root).resolve()
        if configured_root
        else next(
            (parent for parent in Path(__file__).resolve().parents if (parent / "nx.json").exists()),
            Path.cwd(),
        )
    )
    configured = Path(os.getenv("DEMO_DATA_DIR") or "data/demo")
    return (configured if configured.is_absolute() else root / configured).resolve()


def data_directory() -> Path:
    """Where disposable demo SQLite files live (``DEMO_DATA_DIR``, default ``data/demo``)."""
    return _data_directory()


def _column_type(values: Sequence[Any]) -> str:
    types = {type(value) for value in values if value is not None}
    if types == {bool}:
        return "BOOLEAN"
    if types == {int}:
        return "INTEGER"
    if types and types <= {int, float}:
        return "REAL"
    if not types or types == {str}:
        return "TEXT"
    raise ValueError(f"unsupported synthetic fixture column types: {types}")


class DemoFixture:
    """Read generator rows in memory, or a per-domain SQLite snapshot.

    Bump ``version`` whenever generated values/schema change. Versioned filenames
    let old/new workers read their own snapshot during a rollout. Startup builds
    a complete temporary file and publishes it without overwriting an existing
    file. Other workers reuse the winner. Never share this directory across pods.
    """

    def __init__(
        self,
        domain: str,
        version: str,
        datasets: Sequence[str],
        generate: Callable[[str], Sequence[Mapping[str, Any]]],
    ) -> None:
        if not all(re.fullmatch(r"[a-zA-Z0-9_-]+", value) for value in (domain, version)):
            raise ValueError("invalid fixture domain/version")
        self.domain = domain
        self.version = version
        self.datasets = tuple(datasets)
        self.generate = generate
        self._ready: set[Path] = set()
        self._lock = Lock()
        # One read at a time: concurrent threads reading the same file contend so
        # badly that 13 parallel reads took 40x as long as 13 sequential ones.
        self._read_lock = Lock()

    def initialize(self) -> Path | None:
        mode = (os.getenv("DEMO_DATA_STORAGE") or "memory").strip().lower()
        if mode == "memory":
            return None
        if mode != "sqlite":
            raise ValueError("DEMO_DATA_STORAGE must be memory or sqlite")
        path = _data_directory() / f"{self.domain}-v{self.version}.sqlite3"
        with self._lock:
            if path in self._ready:
                return path
            if not path.exists():
                self._build(path)
            self._validate(path)
            self._ready.add(path)
        return path

    def table(self, name: str) -> Sequence[Mapping[str, Any]]:
        if name not in self.datasets:
            raise ValueError(f"unknown dataset {name!r}; available: {', '.join(sorted(self.datasets))}")
        path = self.initialize()
        if path is None:
            return self.generate(name)
        with self._read_lock, closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            boolean_columns = {
                row[1] for row in connection.execute(f"PRAGMA table_info({_quote(name)})") if row[2] == "BOOLEAN"
            }
            rows = [dict(row) for row in connection.execute(f"SELECT * FROM {_quote(name)} ORDER BY rowid")]
            for row in rows:
                for column in boolean_columns:
                    if row[column] is not None:
                        row[column] = bool(row[column])
            # Preserve absent keys separately from explicit nulls in the
            # original sparse dictionaries, keeping response shapes identical.
            for row_number, columns in connection.execute(
                "SELECT row_number, columns_json FROM _fixture_missing WHERE dataset = ?", (name,)
            ):
                for column in json.loads(columns):
                    rows[row_number].pop(column)
            return rows

    def _build(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=".tmp", dir=path.parent)
        os.close(descriptor)
        temporary = Path(temporary_name)
        try:
            with closing(sqlite3.connect(temporary)) as connection, connection:
                connection.execute("CREATE TABLE _fixture_meta (domain TEXT, version TEXT)")
                connection.execute("INSERT INTO _fixture_meta VALUES (?, ?)", (self.domain, self.version))
                connection.execute(
                    "CREATE TABLE _fixture_missing (dataset TEXT, row_number INTEGER, columns_json TEXT)"
                )
                for name in self.datasets:
                    rows = self.generate(name)
                    if not rows:
                        raise ValueError(f"cannot infer columns for empty fixture {self.domain}.{name}")
                    columns = tuple(dict.fromkeys(column for row in rows for column in row))
                    definitions = ", ".join(
                        f"{_quote(column)} {_column_type([row.get(column) for row in rows])}" for column in columns
                    )
                    connection.execute(f"CREATE TABLE {_quote(name)} ({definitions})")
                    placeholders = ", ".join("?" for _ in columns)
                    connection.executemany(
                        f"INSERT INTO {_quote(name)} VALUES ({placeholders})",
                        [tuple(row.get(column) for column in columns) for row in rows],
                    )
                    for index, row in enumerate(rows):
                        missing = [column for column in columns if column not in row]
                        if missing:
                            connection.execute(
                                "INSERT INTO _fixture_missing VALUES (?, ?, ?)", (name, index, json.dumps(missing))
                            )
            self._validate(temporary)
            try:
                # Atomic publish, including on concurrent cold starts. Do not
                # replace an existing file, which may belong to another worker.
                os.link(temporary, path)
                LOGGER.info("Created synthetic demo fixture %s (%d bytes)", path, path.stat().st_size)
            except FileExistsError:
                pass
        finally:
            temporary.unlink(missing_ok=True)

    def _validate(self, path: Path) -> None:
        try:
            with self._read_lock, closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
                metadata = connection.execute("SELECT domain, version FROM _fixture_meta").fetchall()
                tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                healthy = connection.execute("PRAGMA quick_check").fetchall() == [("ok",)]
                expected_tables = {*self.datasets, "_fixture_meta", "_fixture_missing"}
                if metadata != [(self.domain, self.version)] or tables != expected_tables or not healthy:
                    raise ValueError("fixture metadata, table list, or integrity does not match")
        except (sqlite3.DatabaseError, ValueError) as error:
            raise RuntimeError(
                f"Invalid demo fixture {path}; move it aside and restart to regenerate the synthetic data"
            ) from error
