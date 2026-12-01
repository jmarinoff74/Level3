# Capability framework — capabilities vs. domains

The platform is a **framework**, not a metric-reporting app that happens to
have an agent. The stakeholder architecture deck states the target directly
(`Central_Reporting_Architecture.pptx`, slide 3):

> **CAPABILITIES, NOT ONE-OFF REPORTS** — Use cases plug into a set of reusable
> platform capabilities. Today's metric reporting pilot exists to prove those
> capabilities — **it is the first passenger, not the vehicle.**

This page is the contract that keeps the code honest to that sentence. See
[ADR-0010](../adr/0010-capabilities-vs-domains.md) for the decision and its
alternatives, and [platform-vision-and-roadmap.md](./platform-vision-and-roadmap.md)
for the wider vision this serves.

## The rule

**A capability is what the platform can do for anyone.** Canvas, Dynamic
Dashboards, BYOP, Persona & Memory, and (next) Always-on Alerts. Capabilities
live in `apps/agent-orchestrator` and **must not name a domain** — no
`ref_metric`, no `po_adh`, no `if kind == "dbxChart"`.

**A domain is a passenger.** Its data, its schema knowledge, its MCP server,
its widget kinds, its lineage provider. Domains live in `domains/<id>/`, one uv
workspace member each, and **must not import each other**.

Both halves are enforced by `tools/python/check_domain_isolation.py` in the
`lint` target, not by discipline. A framework whose boundary is a convention
is a framework only until the next deadline.

## Why it matters

`ai/insight-center-dev-ai-mcp-services` already ships nine MCP services (core,
po-adh, erm, quality, metric, ingestion, nmt, batches, pam). Two are wired
here, both by hand. Every additional passenger — another Takeda service, an
EDB-backed site dataset, or a completely foreign MCP such as GitHub for
contribution analytics — should cost a folder, not a refactor of Canvas.

The same rule is what makes the roadmap's connector sequence (EDB in Phase 1;
Databricks, Dataverse, Excel/SharePoint, SAP in Phase 2) a series of drop-ins
rather than four rewrites of BYOP.

## Layout

```
apps/
  agent-orchestrator/          FRAMEWORK — capabilities only
    src/central_reporting_agent/
      framework/               contracts + registry (the only domain-aware code)
      canvas_builder.py        layout, report params, cache, note; kinds come
                               from the registry
      dashboard_readiness.py   asks the owning domain to preflight a widget
      bridge/                  BYOP capability shell; lineage_pg.py is the
                               default LineageProvider (ADR-0004 confines the
                               connector here)
      persona*.py, main.py, chat_server.py, provider.py, …
  frontend/
  mcp-services/                in-repo MCP servers (metric, po_adh, dbx)
domains/                       one folder per passenger, each a uv member
  metriqhub/                   ref_metric/txn_metric_dtl + metric MCP + kinds
  po-adh/                      po_adh schema, packs, skill, steering, MCP
  bridge-datasets/             ingested BYOP datasets (bridgeChart/Table/Card)
  dbx/                         Databricks/EDB — deferred at runtime (ADR-0003)
packages/python/platform-core/ data access only: db, cache, auth, connectors
```

`platform-core` is a **data-access** package. Domain knowledge does not belong
there — `po_adherence.py`, `po_adherence_packs.py` and `dbx_connector/` are
there today for historical reasons and move to their domains.

## Discovery

The framework never imports a domain by name. Registration is by Python entry
point:

```toml
# domains/po-adh/pyproject.toml
[project.entry-points."central_reporting.domains"]
po_adh = "central_reporting_domain_po_adh:DOMAIN"
```

An **MCP-only domain needs no package at all** — an entry in `config/domains.json`
(gitignored, like `takgen.local.json`) is materialized into a `DataDomain` by
`framework/external.py`. Copy `config/domains.example.json`, which carries a
working GitHub entry:

```json
{
  "domains": [
    {
      "id": "github",
      "label": "GitHub",
      "mcp": {"url": "https://api.githubcopilot.com/mcp/", "token_env": "GITHUB_MCP_TOKEN"},
      "assistant": {"label": "GitHub Analytics", "icon": "lucide:git-branch"},
      "skill_path": "domains/github.md"
    }
  ]
}
```

`skill_path` is relative to the config file. An id that a `domains/` package
already registered is **replaced** by the config entry, so this file can also
retarget or re-label a built-in without touching code.

A domain is **switched off by configuration** with one flag — no code change,
no redeploy of the domain package:

```json
{"domains": [{"id": "metriqhub", "enabled": false}]}
```

`enabled` defaults to true (fail-open) and the disabling entry needs nothing
but the id: `registry.domains()` drops it, so its MCP tools, composer
assistant, prompt skill, canvas sections, dataset provider and application-rail
entry all disappear at once. REST routes that reach for a disabled domain's
tools answer `503` instead of failing, and `/api/app-config` still serves the
rest of the payload with the domain's fields empty.

### Flipping a domain at runtime (ConfigCat)

The config value is the deployment's decision. When `CONFIGCAT_SDK_KEY` is set,
ConfigCat can override it live — a flip in the ConfigCat dashboard reaches a
running pod in about one poll interval, with no redeploy and no restart.
`framework/flags.py` owns this; precedence is, highest first:

1. the ConfigCat value, when a client is configured **and** the evaluation succeeds
2. the domain's `enabled` field (packaged default or `config/domains.json`)
3. `true` — fail open

Step 2 is the part worth stating explicitly: an unreachable ConfigCat, a
network error or a key that does not exist in ConfigCat falls back to what the
deployment asked for, and logs a warning saying so. It never drops to a
hardcoded per-flag default.

Because ConfigCat can override the config value in *either* direction, a
`{"enabled": false}` config entry keeps the packaged domain's definition and
only flips its flag — so the flag has something to switch back on.

Flag keys follow the platform convention `is<App>Enabled` in camelCase, derived
from the domain's app label:

| Domain | App label | Flag key |
| --- | --- | --- |
| `metriqhub` | `MetriqHub` | `isMetriqHubEnabled` |
| `po_adh` | `Order Adherence` | `isOrderAdherenceEnabled` |

A domain that must not depend on its label sets `DataDomain.flag_key` (or
`"flag_key"` on its `config/domains.json` entry) to pin the key.

Environment, both optional:

| Variable | Default | Effect |
| --- | --- | --- |
| `CONFIGCAT_SDK_KEY` | unset | Unset: no client, no network, no startup cost — config values stand. Provided by the shared `configmap-baseurl`. |
| `CONFIGCAT_POLL_INTERVAL_SECONDS` | `60` | Auto-poll cadence, and the `/api/app-config` cache TTL while a client is live. |

Propagation, once a poll picks up a new value: the SDK's `on_config_changed`
hook fires on its polling thread and calls `registry.clear_cache()`, so the
next caller re-evaluates every flag. `domains()` returns a frozen tuple, so a
clear can never tear a view a request is already holding. `/api/app-config` is
cached for one poll interval instead of the usual hours while a client is live,
and the frontend's `useAppConfig` re-fetches on the same cadence — so a flip
reaches an open tab without a reload.

That entry alone buys the domain's MCP tools in the agent, a composer
assistant chip, its domain knowledge in the system prompt, and chat answers
over its data. What it does **not** buy is native canvas widgets — for those
the domain must satisfy `DatasetProvider` (below), which an MCP-backed domain
can do by normalizing one tool's payload.

## The contracts

Everything a domain may contribute, in `central_reporting_agent/framework/`:

```python
@dataclass(frozen=True)
class DataDomain:
    id: str                                  # "metriqhub" | "po_adh" | "github"
    label: str
    enabled: bool = True                     # config kill switch; false → registry drops it
    flag_key: str = ""                       # pins the ConfigCat key; else is<AppLabel>Enabled
    mcp: McpEndpoint | None                  # url_env, default, server_name, headers_env
    skill: str = ""                          # markdown → system prompt
    steering: str = ""                       # per-assistant turn steering
    assistant: AssistantSpec | None = None   # composer chip: id/label/icon/prompts
    app: AppSpec | None = None               # shell rail entry: id/label/shortLabel/home
    datasets: DatasetProvider | None = None  # query(QuerySpec) -> ResultSet
    section_kinds: Mapping[str, SectionKind] = field(default_factory=dict)
    bindings: BindingResolver | None = None  # live values inside note prose
    binding_sources: tuple[str, ...] = ()    # which note `source` labels it answers
    widget_to_section: ... | None = None     # preflight a saved dashboard widget
    lineage: LineageProvider | None = None   # BYOP tracing over this source
    catalog: CatalogProvider | None = None   # home widgets + prompts (not built)
    router: APIRouter | None = None          # domain-owned REST routes (not built)
```

Every field is optional except `id` and `label`. A domain contributes only what
it has; capabilities degrade to "this domain doesn't support that" rather than
failing.

Fields land as their capability moves — `catalog` and `router` are declared
above as the shape Home and REST will take, and are not read by anything yet.
See *Current state* below for what each capability actually asks for today.

The data contract every capability speaks:

```
DatasetRef  {domain, dataset}
QuerySpec   {dataset, dimensions[], measures[{column, agg}], filters[],
             time{column, grain, from, to}, order[], limit}
ResultSet   {columns[{name, type, label}], rows[],
             meta{domain, dataset, source, cached_at, trace}}
```

`ResultSet.meta.trace` carries the source identity behind the number — the
data-layer non-negotiable "every number can be followed back to where it came
from" is a field on the result, not a promise in a slide.

The generic canvas kinds `dataChart` / `dataTable` / `dataCard` take
`{domain, query, chartType, x, y}`, call `domain.datasets.query(spec)`, and
reuse `canvas_builder`'s Highcharts/Table/Card assembly — already
source-agnostic once it has rows and columns. The source-specific kinds
(`trend`, `dbxChart`, `bridgeChart`, …) keep their names and behavior; the
generic ones are the path a new domain takes. `build_instructions()`
advertises them only for domains that actually implement `DatasetProvider`,
so the agent is never taught a path that leads nowhere.

A domain's provider should translate `QuerySpec` into whatever governed read
path already exists for that source rather than opening a second one — the
`po_adh` provider compiles to `bridge.chat_surface.run_dataset_fetch`, which
is why the generic kinds inherit its validation, allow-list, audit trail and
cache. Unsupported operators or time grains are refused with a message the
agent can act on; silently dropping a filter renders a confidently wrong
number.

## Current state

Per capability, what the framework owns today:

| Capability | Status |
| --- | --- |
| Chat / agent | Domain-driven: MCP endpoints, prompt skills, steering, composer assistants, and the opening line all come from the registry |
| Canvas | Domain-driven: every data-backed kind belongs to a domain; `canvas_builder.py` went from 2,143 lines to under 300 (layout, report params, cache, `note`) |
| Note bindings | Domain-driven: each binding's `source` is claimed by a domain |
| Dashboards | Domain-driven for the daily health check (`framework/readiness.py`); dashboard templates are still capability config |
| BYOP | Domain-driven for source exploration (`framework/lineage.py`); measure-SQL validation is still Postgres-shaped |
| Persona | `framework/watchlist.py` models an entry that names its domain and query — the shape one alert evaluator will read |
| Alerts | Not built. The seam is the watchlist entry plus `DatasetProvider` |

Known gaps, each with a task:

- **Agent tools can't be contributed by a domain.** Six data tools
  (`discover_metrics`, `list_bridge_datasets`, `describe_bridge_dataset`,
  `query_bridge_dataset`, `query_adherence_pack`, `run_sql_query`) are still
  hardcoded in `agent_definition.build_agent()`. A `DataDomain.tools` surface
  with adapters for both providers is what unblocks the packs move below.
- **The prompt still carries per-domain prose.** The opener is registry-driven,
  but ~250 lines describing the metric warehouse, DBX, ingested datasets and
  the adherence packs still live in `build_instructions()` rather than in each
  domain's `skill`.
- **The adherence packs and `po_adherence.py` are still in `platform-core`**,
  and the packs' `pg_bridge_connector` import is a standing
  `check_pg_bridge_isolation` failure.
- **REST is still capability-resident.** `/api/metric-*`, `/api/entities`,
  `/api/leaderboard`, `/api/summary` and `/api/dbx/*` live in `main.py`; they
  become domain-owned `APIRouter`s, and `dbx_connector` moves with them.
- **`/api/home` is metric-shaped**; composing it from `CatalogProvider` is what
  makes the home page personalize per domain.

## Capability × domain matrix

What a capability asks a domain for, and what happens when the domain doesn't
answer:

| Capability | Asks the domain for | Without it |
| --- | --- | --- |
| Chat / agent | `mcp`, `skill`, `steering`, `assistant` | Domain is invisible to the agent |
| Canvas | `datasets` (generic kinds) or `section_kinds` (native kinds) | No widgets; chat still works |
| Dashboards | `widget_to_section` | Widgets render; the daily check reports `unsupported` |
| Note bindings | `bindings` + `binding_sources` | Live values in prose unavailable; static text fine |
| BYOP | `lineage` | Reports backed by that source can't be traced |
| Home / prompts | `catalog` *(not built)* | Falls back to configured defaults |
| Shell rail | `app` | No rail entry; the frontend hides the rail below two apps |
| Alerts | `datasets` *(engine not built)* | Watchlist entries on that domain can't be evaluated |
| REST | `router` *(not built)* | No domain-specific endpoints |

## Adding a domain — the checklist

1. **MCP-only** (the fast path): add an entry to `config/domains.json` with a
   `skill_path` markdown file. Restart. Done — tools, assistant, prompt
   knowledge, chat.
2. **With widgets**: create `domains/<id>/` (pyproject + `project.json` + entry
   point), implement `DatasetProvider` (`list_datasets`, `query`,
   `cache_tables`), and the `dataChart` / `dataTable` / `dataCard` canvas kinds
   work against it. An MCP-backed domain does this by calling one of its tools
   and normalizing the payload into a `ResultSet` — there is no generic
   QuerySpec-to-MCP-arguments translation, because no two MCP servers agree on
   argument shapes.
3. **With native widget kinds**: register `section_kinds` — a builder per kind,
   returning the same widget-node JSON `canvas_builder` assembles.
4. **With BYOP tracing**: implement `LineageProvider` (`search_tables`,
   `describe_table`, `sample_rows`, `validate_sql`). The session lifecycle
   in `bridge/chat_session_surface.py` is unchanged; only the source changes.
5. **With home personalization**: implement `CatalogProvider` so the persona's
   watchlist and suggested prompts can name this domain's entities.

Never: add a domain name to capability code, import one domain from another,
or put domain knowledge in `platform-core`.

## Domain knowledge lives with the domain

A domain's `skill` is the markdown block appended to the agent's system prompt
— schema facts, code values, business rules, answer style. It is the same
mechanism `skills/` used, moved to where it belongs. Two rules carried over
from that module's hard-won history:

- **One encoding of a fact.** `skills/po_adherence.py` once kept a hand-copied
  second version of `DOMAIN_REFERENCE` and the two drifted into a direct
  contradiction about `po_actl_flg`. A domain's skill imports its own reference
  text; it never re-authors it.
- **Always-on beats on-demand for expensive-to-get-wrong facts.** Whether the
  model calls a `*_domain_reference` tool before writing SQL is a model choice;
  a system-prompt fact is guaranteed present every turn.

## Relationship to existing boundaries

- **ADR-0004/0005 (governed SQL connector isolation)** survives intact:
  `pg_bridge_connector` becomes the first `LineageProvider`, owned by one
  domain, and `check_pg_bridge_isolation.py` keeps enforcing that no other
  code imports it.
- **ADR-0008 (`gxp_gen_ai` app state)** is unaffected: personas, canvases,
  dashboards, chat threads and BYOP sessions are capability state, not domain
  state, and stay where they are.
- **ADR-0009 (BYOP as chat)** is unaffected: `chat_session_surface.py` remains
  the single write-capable seam; the framework changes what it traces
  *against*, not how it is driven.
- **ADR-0003 (Databricks deferred)** still holds: `domains/dbx` exists as the
  place that code belongs, and stays not-started at runtime.

## What is already generic

Do not rebuild these — they were designed source-agnostic and are reused as-is:
persona (`declared.data_sources` already stores arbitrary system names such as
MODA, LabWare, TrackWise), `interaction_events` (with real
`schema_touched`/`domain_touched`/`pack_used` columns), `saved_canvases` /
`saved_dashboards`, `query_cache`, the activity hub, chat attachments, and the
BYOP thread mirror.

## The payoff

Always-on alerts — the one capability in the roadmap not yet built — become a
single evaluator rather than per-source alerting code, because a persona
watchlist entry *is* a `QuerySpec` against a `DatasetRef`. Every domain that
plugs in is alertable the day it lands.
