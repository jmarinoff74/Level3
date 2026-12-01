"""Create (or refresh) the OpenAI Vector Store that powers RAG for the demo.

Indexes every `*.md` in `data/docs/` — both the metric-warehouse guides
(`metric_*.md`) and the Databricks/EDB guides (`dbx_*.md`) — into one shared
vector store used by `file_search` for both domains.

Run once after supplying the generic/local RAG documents. Metric data is read
from the configured RDS store; DBX reads live/mock data independently:
    uv run python scripts/bootstrap_vector_store.py

The resulting vector-store ID is written to `data/vector_store_id.txt` and
read at runtime by the chat backend.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

from central_reporting_core.openai_secrets import resolve_openai_api_key

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DOCS_DIR = ROOT / "data" / "knowledge" / "generic"
ID_FILE = ROOT / "data" / "vector_store_id.txt"
STORE_NAME = "takgen-knowledge"


def main() -> None:
    load_dotenv(ROOT / ".env")
    docs_dir = Path(os.getenv("RAG_DOCS_DIR", str(DEFAULT_DOCS_DIR))).resolve()
    if not resolve_openai_api_key():
        sys.exit(
            "OPENAI_API_KEY missing — set it in .env or make sure the "
            "OPEN_AI_API_KEY AWS Secrets Manager secret is reachable."
        )
    if not docs_dir.exists():
        sys.exit(f"No docs at {docs_dir}. Set RAG_DOCS_DIR or use data/knowledge/generic.")

    client = OpenAI()
    files = sorted(docs_dir.glob("*.md"))
    if not files:
        sys.exit(f"No markdown docs in {docs_dir}.")

    print(f"Creating vector store '{STORE_NAME}' from {len(files)} docs…")
    vs = client.vector_stores.create(name=STORE_NAME)
    handles = [open(p, "rb") for p in files]
    try:
        client.vector_stores.file_batches.upload_and_poll(
            vector_store_id=vs.id,
            files=handles,
        )
    finally:
        for h in handles:
            h.close()

    ID_FILE.write_text(vs.id, encoding="utf-8")
    print(f"Vector store ready: {vs.id}")
    print(f"Wrote ID to {ID_FILE}")


if __name__ == "__main__":
    main()
