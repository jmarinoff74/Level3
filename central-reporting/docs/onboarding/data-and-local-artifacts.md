# Data and local artifacts onboarding

## Committed versus local material

| Material | Location | Git status | Rule |
| --- | --- | --- | --- |
| Generic RAG docs | `data/knowledge/generic` | Committed | Keep generic and non-sensitive |
| Optional local SQLite data/backups | `data/*.db`, `data/*.bak` | Ignored | Explicit local fallback only; do not stage |
| Local application labels/prompts | `config/takgen.local.json` | Ignored | Start from the example; do not stage |
| Secrets/config | `.env` | Ignored | Environment first; do not print or commit |
| Vector-store ID | `data/vector_store_id.txt` | Ignored | Local-only pointer |
| Interview/PBIX/derived material | sibling `central-reporting` repo | External | Read-only input; never duplicate into this repo |

## Storage and access

- RDS is the standard app-state and metric-data store (`DATABASE_MODE=rds`).
- SQLite is permitted only as a private local fallback (`DATABASE_MODE=sqlite`) with a pre-supplied ignored database file; no seed script or sample database is committed.
- GSQ synthetic demo datasets have a separate PoC option, `DEMO_DATA_STORAGE=sqlite`: the committed generators build ignored `data/demo/` files at API startup. This does not switch app-state storage. See [demo fixtures](../runbooks/demo-fixtures.md).
- RDS credentials resolve from explicit environment variables first, then AWS Secrets Manager.

## Safe checks

```bash
git check-ignore -v .env config/takgen.local.json data/takgen.db data/vector_store_id.txt
# Run only when DATABASE_MODE=sqlite:
sqlite3 data/takgen.db 'PRAGMA quick_check;'
```

Read [`../reference-data.md`](../reference-data.md) before handling external
reference material.
