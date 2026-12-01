"""Recover a report's saved, generated refresh label without reading fact rows."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping

from kaitaistruct import KaitaiStructError
from pbixray.column_data.dictionary import ColumnDataDictionary

from .datamodel import DataModelError, ModelArchive

_SINGLETON_CLOCK = re.compile(
    r'\A\s*let\s+(?P<source>\w+)\s*=\s*DateTime\.(?:Fixed)?LocalNow\(\s*\)\s*,'
    r'\s*(?:\w+|#"[^"]+")\s*=\s*#table\(\s*1\s*,\s*\{\s*\{\s*(?P=source)\s*\}\s*\}\s*\)',
    re.IGNORECASE,
)
_DATE_LABEL = re.compile(
    r'Table\.AddColumn\(\s*(?:\w+|#"[^"]+")\s*,\s*"([^"]+)"\s*,\s*each\s*'
    r'(?:"[^"]*"\s*&\s*)?DateTime\.ToText\(\s*\[(?:#"([^"]+)"|([^\]]+))\]',
    re.IGNORECASE,
)
_SINGLETON_DICTIONARIES = """
SELECT c.ExplicitName, f.FileName
FROM [Column] c
JOIN [Table] t ON t.ID = c.TableID
JOIN ColumnStorage cs ON cs.ID = c.ColumnStorageID
JOIN DictionaryStorage d ON d.ID = cs.DictionaryStorageID
JOIN StorageFile f ON f.ID = d.StorageFileID
WHERE t.Name = ? AND cs.Statistics_RowCount = 1
  AND cs.Statistics_DistinctStates = 1 AND cs.Statistics_HasNulls = 0
"""


def _read_single_label(archive: ModelArchive, name: str) -> str | None:
    try:
        data = archive.read_file(name, limit=4096)
        if not data or data[:4] != b"\x02\x00\x00\x00":  # xm_type_string
            return None
        dictionary = ColumnDataDictionary.from_bytes(data)
        pages = dictionary.data.dictionary_pages
        if len(pages) != 1 or pages[0].page_compressed:
            return None
        label = pages[0].string_store.uncompressed_character_buffer.strip("\0")
    except (DataModelError, KaitaiStructError, EOFError, ValueError, OverflowError):
        return None
    return label if 0 < len(label) <= 160 and label.isprintable() else None


def saved_refresh_labels(
    connection: sqlite3.Connection, archive: ModelArchive, queries: Mapping[str, str],
) -> dict[str, dict[str, str]]:
    """Map a generated date field to the formatted singleton saved by Power BI."""
    out: dict[str, dict[str, str]] = {}
    for table, query in queries.items():
        if not _SINGLETON_CLOCK.match(query) or not (projections := _DATE_LABEL.findall(query)):
            continue
        try:
            files = dict(connection.execute(_SINGLETON_DICTIONARIES, (table,)))
        except sqlite3.OperationalError:
            # Older models can omit storage tables. Keep their ordinary metadata.
            continue
        for label_column, quoted_date, bare_date in projections:
            name = files.get(label_column)
            if name and (label := _read_single_label(archive, name)):
                out.setdefault(table, {})[quoted_date or bare_date] = label
    return out
