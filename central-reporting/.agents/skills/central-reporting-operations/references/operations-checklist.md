# Operations checklist

## Local stack

```bash
pnpm nx run mcp-services:serve-metric
pnpm nx run mcp-services:serve-dbx
pnpm nx run agent-orchestrator:serve
pnpm nx run frontend:serve
```

Verify:

```bash
curl --fail http://127.0.0.1:8000/api/health
curl --fail http://127.0.0.1:8000/api/mcp/manifest
curl --fail http://127.0.0.1:8000/api/summary
curl --fail http://127.0.0.1:8000/api/dbx/summary
curl --fail http://127.0.0.1:3000/api/summary
```

## Local artifacts

```bash
git check-ignore -v .env config/takgen.local.json data/takgen.db data/vector_store_id.txt
# Use only when DATABASE_MODE=sqlite:
sqlite3 data/takgen.db 'PRAGMA quick_check;'
```

## Dependency alerts

```bash
pnpm why <package>
pnpm install --frozen-lockfile=false
pnpm audit --prod --audit-level=moderate
pnpm nx run-many -t lint,typecheck,build,test
```
