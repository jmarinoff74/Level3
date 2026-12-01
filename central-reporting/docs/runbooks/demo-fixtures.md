# GSQ synthetic demo fixtures

## When to use

Use for the GSQ Leadership/Quality PoC and the isolated QC Workspace showcase when their deterministic synthetic rows
should live in SQLite under `data/`. The regular metric database, chat history,
saved dashboards and authentication retain their existing configuration.

## Configure and start

Install workspace dependencies and set these non-secret values in the ignored
local `.env`, or in the demo deployment's environment:

```dotenv
DEMO_DATA_STORAGE=sqlite
DEMO_DATA_DIR=./data/demo
```

`DEMO_DATA_STORAGE` defaults to `memory`, preserving the existing generator
behavior when unset. Only the synthetic demo providers consume these settings.
Relative directories resolve against `CENTRAL_REPORTING_ROOT`, the detected
checkout root, or the process working directory in an installed image
(`/app` in the current agent image).

Start the API normally (`pnpm nx run agent-orchestrator:serve`, or its container
entrypoint). The API prepares enabled domain providers before opening its chat
connections or accepting requests. The first SQLite start creates:

```text
data/demo/gsq_leadership-v1.sqlite3
data/demo/gsq_quality-v1.sqlite3
data/demo/qc_showcase-v2.sqlite3
```

Each file contains one table per dataset plus fixture metadata. Values come
directly from the committed generators; the downloaded PostgreSQL SQL exports
are not needed. Dates remain ISO text and booleans round-trip as booleans.
The existing QuerySpec filtering/aggregation and synthetic provenance remain
unchanged. This is a storage change, not a new arbitrary-SQL tool.

Existing files are validated and reused. A completed temporary database is
published atomically, so concurrent workers never see half an import. A domain
enabled by a feature flag after startup initializes on its first read.

## Versioning and recovery

Bump the fixture version in the domain's `datasets.py` whenever its generator
values or schema change. A new filename is built; old workers can continue
reading their old version during a rollout. Restarts never reset an existing
version. No automatic deletion of old versions is performed.

A corrupt/unrelated file or unwritable directory fails startup with an error;
the app does not silently overwrite it or switch back to memory. To regenerate,
stop the API, move the affected synthetic fixture aside, and start again.
To roll back the storage choice, set `DEMO_DATA_STORAGE=memory` and restart.
The files can remain in place for later reuse.

## Verification

```bash
git check-ignore data/demo/gsq_leadership-v1.sqlite3 data/demo/gsq_quality-v1.sqlite3
sqlite3 data/demo/gsq_leadership-v1.sqlite3 'PRAGMA quick_check; SELECT count(*) FROM projects;'
sqlite3 data/demo/gsq_quality-v1.sqlite3 'PRAGMA quick_check; SELECT count(*) FROM lots;'
```

Expected: `ok` and 60 projects, `ok` and 28 lots. After authentication, the
existing `/api/domain/gsq_leadership/query` and `/api/domain/gsq_quality/query`
routes should return the same rows as memory mode and retain `meta.demo=true`.

The separate [QC Workspace walkthrough](qc-showcase.md) uses three cases and
15 linked case and operational tables, served by `/api/domain/qc_showcase/query`. It leaves the
Leadership and Quality fixture values unchanged.

## Kubernetes PoC

Each pod needs its own writable local directory. For a read-only root
filesystem, mount a disk-backed `emptyDir` at `/app/data/demo` with ownership
writable by the image's `app` user. Regeneration after pod replacement is
expected. Do not share these files across pods or store user writes in them.
Pod manifests and environment configuration remain owned by the deployment
repository; this change does not deploy or seed a shared database.

The generated directory (including temporary files) is excluded from Git and
the Docker build context. Keep only the generator/storage code under version
control. See [local stack](local-stack.md) for the rest of startup and
[data policy](../onboarding/data-and-local-artifacts.md) for other local files.
