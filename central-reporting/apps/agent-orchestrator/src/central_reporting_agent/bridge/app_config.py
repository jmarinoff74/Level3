"""Local configuration for the Source Bridge service.

Uploaded ``.pbix``/``.dax`` files are governed content per
``docs/engineering/repository-maintenance.md`` (never committed to this
repo) — they land under ``data/runtime/`` by default, which is already
git-ignored, the same way ``data/runtime/`` is used elsewhere in this
workspace for local-only artifacts.
"""

from __future__ import annotations

import os
from pathlib import Path


def _workspace_root() -> Path:
    configured = os.getenv("CENTRAL_REPORTING_ROOT")
    if configured:
        return Path(configured).resolve()
    for parent in Path(__file__).resolve().parents:
        if (parent / "nx.json").exists():
            return parent
    return Path.cwd().resolve()


ROOT = _workspace_root()
UPLOAD_ROOT = Path(os.getenv("BRIDGE_UPLOAD_ROOT", str(ROOT / "data" / "runtime" / "bridge_uploads"))).resolve()

MAX_UPLOAD_BYTES = int(os.getenv("BRIDGE_MAX_UPLOAD_BYTES", str(200 * 1024 * 1024)))  # 200 MiB
ALLOWED_UPLOAD_EXTENSIONS = frozenset({".pbix", ".dax"})

# Supplementary context documents (optional, alongside the .pbix) — the
# source Excel extract, a data dictionary, a README explaining a calculated
# column. A PBIX's DAX/M-code only describes what Power BI itself computes;
# many real reports (see docs/adr/0007-...) load a column that was already
# pre-computed upstream (in Excel, by hand) with no recoverable formula
# anywhere in the PBIX — the human attaching the source doc is the only way
# the agent can ever explain a value like that instead of guessing at it.
ALLOWED_CONTEXT_DOC_EXTENSIONS = frozenset({".xlsx", ".xls", ".docx", ".md", ".txt", ".pdf"})
