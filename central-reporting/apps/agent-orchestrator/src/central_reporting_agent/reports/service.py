"""The report service behind BYOP and My Reports.

The browser gets a report's definition once (no queries in it) and asks for a
page's data with the user's filter state. The server holds every visual's
query plan, adds the filters each visual can take, runs the visuals six at a
time through the domain's QuerySpec provider and returns one result per
visual, each with its own status and the filters it applied or skipped.

Domain-neutral: a domain takes part by offering datasets, and optionally
``report_measures`` (governed measures a PBIX measure name maps to), or, for a
catalog as large as L3, ``report_tables()``, ``describe(table)`` and
``match_report(...)`` (``match_report_to_l3``).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from botocore.exceptions import ClientError

from central_reporting_agent.framework.datasets import QuerySpec
from central_reporting_agent.reports import binding, claude_author, extract, measure_agent, table_agent, widgets
from central_reporting_agent.reports.store import ReportStore
from central_reporting_core.lakebase_mcp import LakebaseError

LOGGER = logging.getLogger(__name__)

CONCURRENCY = 6
CACHE_SECONDS = 600
# The model step gives up after this; what it had not settled stays a follow-up for the user.
MEASURE_STEP_SECONDS = 420
MAX_OPEN_TABLES = 25
MAX_MEASURE_ALTERNATIVES = 3
OPTION_LIMIT = 500
_FETCH_LIMIT = 5000


class ReportError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:24]


def _databricks_objects(source: Mapping[str, Any]) -> str:
    """The Databricks views a table reads, through the queries it is built from."""
    ends = [s for s in source.get("sources") or [] if s.get("type", "").startswith("Databricks")] or [source]
    return ", ".join(dict.fromkeys(str(s.get("object") or "") for s in ends))


def _name_candidates(source: str, served: Sequence[str], limit: int = 8) -> list[str]:
    """Offer name-overlap candidates for review, never as an automatic binding."""
    stop = {"l3", "vw", "view", "api", "synced", "table", "detail", "global", "glbl"}
    words = {w for w in re.findall(r"[a-z0-9]+", source.lower()) if len(w) > 2 and w not in stop}
    ranked = []
    names = set(served)
    for name in names:
        if name.endswith(("_synced", "_api")) and name.rsplit("_", 1)[0] in names:
            continue
        terms = set(re.findall(r"[a-z0-9]+", name.lower())) - stop
        overlap = len(words & terms)
        if overlap >= 2:
            ranked.append((-overlap, len(name), name))
    return [name for _, _, name in sorted(ranked)[:limit]]


class ReportService:
    def __init__(self, store: ReportStore, providers: Callable[[str], Any]) -> None:
        self.store = store
        self._providers = providers
        self._catalogs: dict[str, binding.Catalog] = {}
        self._cache: dict[tuple[str, str, str, str], tuple[float, dict[str, Any]]] = {}
        self._measure_tasks: dict[str, asyncio.Task[None]] = {}

    # Domain ----------------------------------------------------------------

    def _provider(self, domain: str) -> Any:
        provider = self._providers(domain)
        if provider is None:
            raise ReportError(404, f"domain {domain!r} offers no datasets")
        return provider

    async def catalog(
        self, domain: str, tables: Iterable[str | None] = (), *, refresh: bool = False
    ) -> binding.Catalog:
        """The domain's catalog, with the columns of ``tables`` loaded.

        A domain with many tables (L3) offers ``report_tables()`` and ``describe(table)``;
        only the tables a report touches are described, once each.
        """
        provider = self._provider(domain)
        if hasattr(provider, "report_tables") and (refresh or domain not in self._catalogs):
            datasets = tuple(await provider.report_tables(refresh=refresh))
            current = self._catalogs.get(domain)
            columns = {name: current.columns[name] for name in datasets if current and name in current.columns}
            self._catalogs[domain] = binding.Catalog(columns=columns, measures=(), datasets=datasets)
        elif domain not in self._catalogs:
            infos = await provider.list_datasets()
            self._catalogs[domain] = binding.Catalog(
                columns={info.name: {c.name: c.type for c in info.columns} for info in infos},
                measures=tuple(getattr(provider, "report_measures", ()) or ()),
            )
        catalog = self._catalogs[domain]
        if hasattr(provider, "describe"):
            missing = [t for t in dict.fromkeys(tables) if t and t not in catalog.columns and t in catalog.names()]
            if missing:
                described = await asyncio.gather(*(provider.describe(t) for t in missing))
                catalog = self._catalogs[domain]
                served = set(catalog.names())
                columns = {**catalog.columns, **{t: cols for t, cols in zip(missing, described, strict=True) if t in served}}
                catalog = self._catalogs[domain] = binding.Catalog(
                    columns=columns, measures=catalog.measures, datasets=catalog.datasets
                )
        return catalog

    async def _measure_request(self, owner: str, domain: str, extraction: Mapping[str, Any]) -> dict[str, Any] | None:
        """What to ask the model about the measures the DAX reader could not map, or None when nothing is left."""
        if not measure_agent.enabled() or not hasattr(self._provider(domain), "match_report"):
            return None
        catalog = await self._review_catalog(domain, extraction, {})
        mapping = self._auto_map(owner, domain, extraction, catalog, {})
        unread = sorted(
            name
            for name, entry in mapping.measures.items()
            if not entry.get("spec") and not entry.get("measure") and not entry.get("text") and entry["source"] == "auto"
        )
        column_map = {key: entry["column"] for key, entry in mapping.columns.items() if entry.get("column")}
        if not unread:
            return None
        used_with: dict[str, set[str]] = {}
        referenced: dict[str, set[str]] = {}
        for page in extraction["pages"]:
            for visual in page["visuals"]:
                fields = binding.data_fields(visual)
                source_tables = {f["table"] for f in fields if f["kind"] == "COLUMN"}
                here = {mapping.tables.get(table, {}).get("dataset") for table in source_tables}
                for f in fields:
                    if f["kind"] == "MEASURE" and f["name"] in unread:
                        used_with.setdefault(f["name"], set()).update(d for d in here if d)
                        referenced.setdefault(f["name"], set()).update(source_tables)
        by_name = {m["name"]: m for m in extraction.get("measures") or []}
        served = set(catalog.names())
        ranked = {
            entry["pbix_table"]: [
                c["l3_table"] for c in (entry.get("candidates") or [])[:MAX_MEASURE_ALTERNATIVES]
                if c.get("l3_table") in served and float(c.get("score") or 0) >= 0.3 and c.get("matched_columns")
            ]
            for entry in (extraction.get("match") or {}).get("tables") or []
        }
        candidates: dict[str, list[str]] = {}
        datasets: set[str] = set()
        for name in unread:
            model = by_name.get(name, {})
            sources = referenced.get(name, set()) | {ref["table"] for ref in model.get("columns_referenced") or []}
            if home := model.get("table"):
                sources.add(home)
            mapped = {mapping.tables.get(table, {}).get("dataset") for table in sources}
            chosen = used_with.get(name, set()) | {d for d in mapped if d}
            alternatives = {d for table in sources for d in ranked.get(table, [])}
            candidates[name] = sorted(chosen | alternatives)
            datasets.update(candidates[name])
        if not datasets:
            datasets = {c["dataset"] for c in mapping.tables.values() if c.get("dataset")}
        if not datasets:
            return None  # no table maps to L3 yet, so there is nothing to read the measures against
        catalog = await self.catalog(domain, datasets)
        tables = {d: catalog.columns.get(d, {}) for d in sorted(datasets)}
        return measure_agent.request_payload(
            unread, extraction, tables, column_map, {k: sorted(v) for k, v in used_with.items()}, candidates
        )

    def _auto_map(
        self,
        owner: str,
        domain: str,
        extraction: Mapping[str, Any],
        catalog: binding.Catalog,
        overrides: Mapping[str, Any],
    ) -> binding.FieldMapping:
        """Map with the user's answers on this upload first, then their remembered answers from earlier ones."""
        remembered = self.store.memory.obtain(owner, domain)
        effective = {
            group: {**remembered.get(group, {}), **(overrides.get(group) or {})}
            for group in ("tables", "columns", "measures")
        }
        mapping = binding.auto_map(extraction, catalog, effective)
        for group, entries in (
            ("tables", mapping.tables),
            ("columns", mapping.columns),
            ("measures", mapping.measures),
        ):
            for key, entry in entries.items():
                if key in remembered.get(group, {}) and key not in (overrides.get(group) or {}):
                    entry["source"] = "memory"
        return mapping

    async def _review_catalog(
        self, domain: str, extraction: Mapping[str, Any], overrides: Mapping[str, Any]
    ) -> binding.Catalog:
        """Load the tables an ingestion can map to: its match candidates and the user's picks."""
        tables: set[str | None] = set((overrides.get("tables") or {}).values())
        tables.update(r.get("dataset") for r in (extraction.get("table_readings") or {}).values())
        tables.update(r.get("dataset") for r in extraction.get("measure_readings") or [])
        for entry in (extraction.get("match") or {}).get("tables") or []:
            tables.update(c.get("l3_table") for c in (entry.get("candidates") or [])[:MAX_MEASURE_ALTERNATIVES])
        return await self.catalog(domain, tables)

    async def _definition_catalog(self, definition: Mapping[str, Any]) -> binding.Catalog:
        datasets = {v.get("dataset") for p in definition["pages"] for v in p["visuals"]}
        datasets |= {f.get("dataset") for p in definition["pages"] for f in p["filters"]}
        return await self.catalog(definition["domain"], datasets)

    # BYOP ------------------------------------------------------------------

    async def ingest(
        self, owner: str, domain: str, file_name: str, data: bytes, context: str | None = None
    ) -> dict[str, Any]:
        await self.catalog(domain, refresh=True)
        directory = Path(await asyncio.to_thread(tempfile.mkdtemp, prefix="byop-"))
        path = directory / "upload.pbix"
        try:
            await asyncio.to_thread(path.write_bytes, data)
            extraction = await asyncio.to_thread(extract.extract_pbix, path, file_name)
        except extract.ExtractionError as error:
            raise ReportError(422, f"{file_name} could not be read as a Power BI report: {error}") from error
        finally:
            await asyncio.to_thread(shutil.rmtree, directory, ignore_errors=True)
        if not extraction["pages"]:
            raise ReportError(422, f"{file_name} has no report pages")
        provider = self._provider(domain)
        if hasattr(provider, "match_report"):
            try:
                match = await provider.match_report(file_name, extraction.get("fingerprint"), _match_tables(extraction))
            except Exception as error:  # reported to the user; mapping falls back to names
                raise ReportError(502, f"the Databricks MCP could not match the report to L3: {error}") from error
            extraction["match"] = {k: match.get(k) for k in ("report_match", "tables", "catalog_unavailable")}
        agent = hasattr(provider, "match_report") and measure_agent.enabled()
        if agent:
            extraction["measure_step"] = {
                "status": "running", "phase": "tables", "count": 0,
                "runtime": "claude" if domain == "l3" else "openai",
            }
        ingestion_id = self.store.create_ingestion(
            owner=owner,
            domain=domain,
            file_name=file_name,
            extraction=extraction,
            context=(context or "").strip() or None,
        )
        if agent:
            # The model can take minutes; the upload answers now and the page waits for the step.
            self._measure_tasks[ingestion_id] = asyncio.create_task(self._finish_agent(ingestion_id, owner, domain))
        return await self.ingestion(owner, ingestion_id)

    def _save_step(self, ingestion_id: str, owner: str, **changes: Any) -> dict[str, Any] | None:
        row = self.store.get_ingestion(ingestion_id, owner)
        if row is None:
            return None
        extraction = json.loads(row["extraction_json"])
        step = changes.pop("step", None)
        extraction.update(changes)
        if step:
            extraction["measure_step"] = {**(extraction.get("measure_step") or {}), **step}
        self.store.update_extraction(ingestion_id, extraction)
        return extraction

    async def _finish_agent(self, ingestion_id: str, owner: str, domain: str) -> None:
        """Tables first, then measures: the measures read against the tables the first pass settled."""
        try:
            await asyncio.wait_for(self._agent_steps(ingestion_id, owner, domain), MEASURE_STEP_SECONDS)
            status = "done"
        except Exception as error:  # the open tables and measures stay follow-ups for the user
            LOGGER.warning("BYOP model step for %s failed: %s", ingestion_id, error)
            status = "failed"
        self._save_step(ingestion_id, owner, step={"status": status})
        self._measure_tasks.pop(ingestion_id, None)

    async def _agent_steps(self, ingestion_id: str, owner: str, domain: str) -> None:
        row = self.store.get_ingestion(ingestion_id, owner)
        if row is None:
            return
        extraction = json.loads(row["extraction_json"])
        entries, candidates = await self._table_request(owner, domain, extraction)
        if entries:
            self._save_step(ingestion_id, owner, step={"phase": "tables", "count": len(entries)})
            if domain == "l3":
                result = await claude_author.structured(
                    table_agent.INSTRUCTIONS, {"tables": entries}, table_agent.TableAnswers, skill="report-source-binding"
                )
                answers = [answer.model_dump() for answer in result.tables]
            else:
                answers = await table_agent.read_tables(entries)
            asked = {e["pbix_table"]: e for e in entries}
            readings = {}
            for answer in answers:
                table = answer.get("pbix_table") or ""
                checked = table_agent.validate(answer, candidates.get(table, {}))
                if checked and table in asked:
                    readings[table] = await self._checked_in_l3(domain, extraction, asked[table], checked)
            extraction = self._save_step(ingestion_id, owner, table_readings=readings) or extraction
        payload = await self._measure_request(owner, domain, extraction)
        if payload is not None:
            self._save_step(ingestion_id, owner, step={"phase": "measures", "count": len(payload["measures"])})
            if domain == "l3":
                result = await claude_author.structured(
                    measure_agent.instructions(), payload, measure_agent.Readings, skill="report-measure-review"
                )
                measure_readings = [reading.model_dump() for reading in result.measures]
            else:
                measure_readings = await measure_agent.read_measures(payload)
            offered = {item["name"]: set(item["l3_candidates"] or payload["l3_tables"]) for item in payload["measures"]}
            measure_readings = [
                reading for reading in measure_readings
                if reading["name"] in offered
                and (reading.get("dataset") is None or reading["dataset"] in offered[reading["name"]])
            ]
            extraction = self._save_step(ingestion_id, owner, measure_readings=measure_readings) or extraction
        if domain == "l3":
            self._save_step(ingestion_id, owner, step={"phase": "design", "count": len(extraction["pages"])})
            overrides = json.loads(row["overrides_json"])
            definition, _ = await self._draft(owner, domain, extraction, overrides)
            design = await claude_author.author_presentation(definition)
            self._save_step(ingestion_id, owner, presentation=design)

    async def _checked_in_l3(
        self,
        domain: str,
        extraction: Mapping[str, Any],
        entry: Mapping[str, Any],
        reading: dict[str, Any],
    ) -> dict[str, Any]:
        """Check whether a tentative source has rows without treating that as proof of a match."""
        if reading["confident"]:
            return reading
        table = entry["pbix_table"]
        unmapped = [
            c
            for c in entry["used_columns"]
            if c not in reading["columns"] and binding.not_in_l3(extraction, table, c) is None
        ]
        if unmapped:
            return reading
        spec = QuerySpec.from_dict(
            {
                "dataset": reading["dataset"],
                "measures": [{"column": "*", "agg": "count", "label": "rows"}],
                "filters": reading["filters"],
                "limit": 1,
            }
        )
        try:
            result = await self._provider(domain).query(spec)
        except Exception as error:  # an unreadable table stays a question for the user
            LOGGER.warning("BYOP data check of %s failed: %s", reading["dataset"], error)
            return reading
        rows = int((result.rows[0] if result.rows else {}).get("rows") or 0)
        if rows == 0:
            return reading
        note = f"{reading['note']} Checked in L3: {rows:,} rows match the proposed filters; the source is still unverified.".strip()
        return {**reading, "checked_rows": rows, "note": note[:400]}

    async def _table_request(
        self, owner: str, domain: str, extraction: Mapping[str, Any]
    ) -> tuple[list[dict[str, Any]], dict[str, dict[str, dict[str, str]]]]:
        """Each table the matcher left open, with L3 candidates from discover and the matcher, described."""
        provider = self._provider(domain)
        catalog = await self._review_catalog(domain, extraction, {})
        mapping = self._auto_map(owner, domain, extraction, catalog, {})
        used: dict[str, set[str]] = {}
        for page in extraction["pages"]:
            for visual in page["visuals"]:
                if visual["category"] in ("DATA", "FILTER"):
                    for f in binding.data_fields(visual):
                        if f["kind"] == "COLUMN":
                            used.setdefault(f["table"], set()).add(f["name"])
        for ref in binding.filter_fields(extraction):
            if ref.get("kind") == "COLUMN":
                used.setdefault(ref["table"], set()).add(ref["name"])
        sources = {t["name"]: _databricks_objects(t.get("source") or {}) for t in extraction.get("tables") or []}
        queries = extraction.get("queries") or {}
        open_tables = []
        for table, choice in mapping.tables.items():
            if choice.get("snapshot_refresh") or choice.get("source") != "auto" or not used.get(table):
                continue
            if choice.get("via") and binding.table_not_in_l3(extraction, table) == "it is a Power BI calendar column":
                continue
            missing = [n for n in used[table] if not mapping.columns.get(binding.field_key(table, n), {}).get("column")]
            if choice.get("dataset") is None or missing:
                open_tables.append((table, choice))
        open_tables = open_tables[:MAX_OPEN_TABLES]
        if not open_tables or not hasattr(provider, "discover"):
            return [], {}

        async def candidates_for(table: str, choice: Mapping[str, Any]) -> tuple[str, dict[str, dict[str, str]]]:
            text = f"{table}. Columns: {', '.join(sorted(used[table])[:15])}. Source: {sources.get(table) or ''}"
            found = [c.get("l3_table") for c in await provider.discover(text, 4)]
            entry = next(
                (t for t in (extraction.get("match") or {}).get("tables") or [] if t.get("pbix_table") == table), {}
            )
            found += [c.get("l3_table") for c in (entry.get("candidates") or [])[:2]] + [choice.get("dataset")]
            found += _name_candidates(f"{table} {sources.get(table) or ''}", catalog.names())
            names = [n for n in dict.fromkeys(found) if n and n in catalog.names()]
            described = await asyncio.gather(*(provider.describe(n) for n in names))
            return table, dict(zip(names, described, strict=True))

        found = dict(await asyncio.gather(*(candidates_for(t, c) for t, c in open_tables)))
        entries = [
            table_agent.request_entry(
                table,
                sorted(used[table]),
                table_agent.lineage(table, queries),
                choice.get("dataset"),
                found[table],
                (extraction.get("calculated_columns") or {}).get(table),
            )
            for table, choice in open_tables
            if found.get(table)
        ]
        return entries, found

    async def wait_for_measures(self, ingestion_id: str) -> None:
        """Wait for an upload's model step, if one is running (tests, scripts)."""
        task = self._measure_tasks.get(ingestion_id)
        if task is not None:
            await task

    async def _draft(
        self, owner: str, domain: str, extraction: Mapping[str, Any], overrides: Mapping[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        catalog = await self._review_catalog(domain, extraction, overrides)
        mapping = self._auto_map(owner, domain, extraction, catalog, overrides)
        definition = binding.build(extraction, mapping, catalog)
        await self._check_join_keys(domain, definition)
        binding.apply_presentation(definition, extraction.get("presentation") or [])
        return definition, binding.review(extraction, mapping, definition, catalog)

    async def _check_join_keys(self, domain: str, definition: Mapping[str, Any]) -> None:
        """A lookup with duplicate keys must not be advertised as a ready visual."""
        visuals = [v for page in definition["pages"] for v in page["visuals"] if v.get("join") and v.get("status") == "READY"]
        if not visuals:
            return
        provider = self._provider(domain)
        checked: dict[tuple[str, str], str | None] = {}
        for visual in visuals:
            join = visual["join"]
            key = (join["dataset"], join["right_key"])
            if key not in checked:
                try:
                    query = QuerySpec.from_dict({"dataset": key[0], "filters": [{"column": key[1], "op": "notnull"}],
                        "measures": [{"column": "*", "agg": "count", "label": "rows"},
                                     {"column": key[1], "agg": "count_distinct", "label": "keys"}], "limit": 1})
                    result = await provider.query(query)
                    row = result.rows[0] if result.rows else {}
                    if "rows" not in row or "keys" not in row:
                        checked[key] = "the lookup key could not be verified"
                    else:
                        checked[key] = None if row["rows"] == row["keys"] else "the lookup key has duplicate values"
                except Exception:
                    checked[key] = "the lookup key could not be verified"
            if checked[key]:
                visual.update(status="UNBOUND", reason=checked[key])

    async def ingestion(self, owner: str, ingestion_id: str) -> dict[str, Any]:
        row = self.store.get_ingestion(ingestion_id, owner)
        if row is None:
            raise ReportError(404, "ingestion not found")
        extraction, overrides = json.loads(row["extraction_json"]), json.loads(row["overrides_json"])
        step = extraction.get("measure_step") or {}
        if step.get("status") == "running" and ingestion_id not in self._measure_tasks:
            # The process restarted during the step: its measures fall back to questions.
            extraction["measure_step"] = {**step, "status": "failed"}
            self.store.update_extraction(ingestion_id, extraction)
        _, review = await self._draft(owner, row["domain_cd"], extraction, overrides)
        return {
            "id": row["ingestion_id"],
            "file_name": row["file_nm"],
            "domain": row["domain_cd"],
            "status": row["status_cd"],
            "report_id": row["report_id"],
            "created_at": row["crt_dtz"],
            "updated_at": row["upd_dtz"],
            "overrides": overrides,
            "context": row.get("context_tx"),
            "measure_step": extraction.get("measure_step"),
            "publish_blocker": _publication_blocker(extraction, review),
            "review": review,
        }

    async def list_ingestions(self, owner: str, domain: str) -> list[dict[str, Any]]:
        """The caller's uploads for the BYOP rail, each with whether a follow-up waits on them.

        A field the user chose to leave out is answered; only automatic misses still wait.
        """
        out = []
        for row in self.store.list_ingestions(owner, domain):
            review = (await self.ingestion(owner, row["ingestion_id"]))["review"]
            waiting = any(
                f["status"] == "UNMAPPED" and f["source"] == "auto" and not f.get("not_in_l3") for f in review["fields"]
            )
            waiting = waiting or any(
                t["dataset"] is None and t["source"] == "auto" and not t.get("not_in_l3") for t in review["tables"]
            )
            out.append({**row, "verdict": review["verdict"], "needs_input": waiting})
        return out

    async def remap(self, owner: str, ingestion_id: str, overrides: Mapping[str, Any]) -> dict[str, Any]:
        row = self.store.get_ingestion(ingestion_id, owner)
        if row is None:
            raise ReportError(404, "ingestion not found")
        merged = json.loads(row["overrides_json"])
        for group in ("tables", "columns", "measures"):
            for key, value in (overrides.get(group) or {}).items():
                merged.setdefault(group, {})[key] = value
        status = "PUBLISHED" if row["status_cd"] == "PUBLISHED" else "MAPPED"
        self.store.update_ingestion(ingestion_id, status=status, overrides=merged)
        for group in ("tables", "columns", "measures"):
            for key, value in (overrides.get(group) or {}).items():
                self.store.memory.store(owner, row["domain_cd"], group, key, value, source_ref=ingestion_id)
        return await self.ingestion(owner, ingestion_id)

    async def publish(
        self,
        owner: str,
        ingestion_id: str,
        *,
        title: str | None = None,
        description: str | None = None,
        source: str = "BYOP",
    ) -> dict[str, Any]:
        row = self.store.get_ingestion(ingestion_id, owner)
        if row is None:
            raise ReportError(404, "ingestion not found")
        extraction, overrides = json.loads(row["extraction_json"]), json.loads(row["overrides_json"])
        status = (extraction.get("measure_step") or {}).get("status")
        if status == "running":
            raise ReportError(409, "Claude is still authoring this report")
        definition, review = await self._draft(owner, row["domain_cd"], extraction, overrides)
        if blocker := _publication_blocker(extraction, review):
            raise ReportError(409, blocker)
        definition.update(
            domain=row["domain_cd"],
            source={
                "kind": "PBIX",
                "file_name": row["file_nm"],
                "format": extraction["format"],
                "ingestion_id": ingestion_id,
            },
        )
        published = self.store.publish(
            domain=row["domain_cd"],
            title=title or Path(row["file_nm"]).stem,
            description=description,
            source=source,
            owner=owner,
            definition=definition,
            ingestion_id=ingestion_id,
            report_id=row["report_id"],
        )
        self.store.update_ingestion(ingestion_id, status="PUBLISHED", report_id=published["report_id"])
        return published

    # My Reports ------------------------------------------------------------

    async def list_reports(self, domain: str) -> list[dict[str, Any]]:
        out = []
        for row in self.store.list_reports(domain):
            definition = json.loads(row["definition_json"])
            visuals = [v for p in definition["pages"] for v in p["visuals"]]
            out.append(
                {
                    "id": row["report_id"],
                    "title": row["title_nm"],
                    "description": row["description_tx"],
                    "catalog": definition.get("catalog"),
                    "source": row["source_cd"],
                    "owner": row["owner_id"],
                    "version": row["version_num"],
                    "file_name": definition.get("source", {}).get("file_name"),
                    "updated_at": row["upd_dtz"],
                    "pages": [p["name"] for p in definition["pages"]],
                    "visuals": len(visuals),
                    "ready": sum(v["status"] == "READY" for v in visuals),
                    "filters": sum(len(p["filters"]) for p in definition["pages"]),
                }
            )
        return out

    def _version(self, report_id: str, version: int | None = None) -> dict[str, Any]:
        row = self.store.get_version(report_id, version)
        if row is None:
            raise ReportError(404, "report not found" if version is None else f"version {version} not found")
        return row

    async def definition(self, report_id: str) -> tuple[dict[str, Any], str | None]:
        row = self._version(report_id)
        definition = json.loads(row["definition_json"])
        try:
            catalog = await self._definition_catalog(definition)
        except (LakebaseError, ClientError, TimeoutError) as error:
            LOGGER.warning("Report catalogue unavailable for %s (%s)", report_id, type(error).__name__)
            return {**public_definition(definition, binding.Catalog(columns={}, measures=())), "data_unavailable": True}, None
        return public_definition(definition, catalog), row["etag_tx"]

    async def page_data(self, report_id: str, page_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        row = self._version(report_id, body.get("version"))
        definition = json.loads(row["definition_json"])
        page = next((p for p in definition["pages"] if p["id"] == page_id), None)
        if page is None:
            raise ReportError(404, f"page {page_id!r} not found")
        catalog = await self._definition_catalog(definition)
        provider = self._provider(definition["domain"])
        state = _filter_state(body.get("filter_state"))
        cross = body.get("cross_filter") or None
        cross_source = _cross_source(page, cross)
        wanted = set(body.get("visual_ids") or [])
        visuals = [
            v for v in page["visuals"]
            if v["kind"] not in ("NAVIGATION_BUTTON", "NOTE") and (not wanted or v["id"] in wanted)
        ]
        semaphore = asyncio.Semaphore(CONCURRENCY)

        async def one(plan: dict[str, Any]) -> tuple[str, dict[str, Any]]:
            async with semaphore:
                return plan["id"], await self._visual(
                    row["version_id"], plan, page, state, cross, cross_source, catalog, provider
                )

        results = dict(await asyncio.gather(*(one(v) for v in visuals)))
        return {
            "report_id": report_id,
            "version": row["version_num"],
            "page_id": page_id,
            "cross_filter": cross if cross_source else None,
            "visuals": results,
        }

    async def dispatch(self, report_id: str, page_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        widget_id = body.get("widget_id")
        if body.get("drill") is not None and not widget_id:
            raise ReportError(422, "A row drill-through requires a source widget")
        if widget_id is None:
            return await self.page_data(report_id, page_id, body)
        row = self._version(report_id, body.get("version"))
        pages = {page["id"]: page for page in json.loads(row["definition_json"])["pages"]}
        page = pages.get(page_id)
        if page is None:
            raise ReportError(404, "report page not found")
        visual = next((item for item in page["visuals"] if item["id"] == widget_id), None)
        if drill := body.get("drill"):
            target_action = next(
                (item for item in (visual or {}).get("row_actions", []) if item["id"] == drill["action_id"]), None
            )
            if not target_action or not visual or visual["status"] != "READY":
                raise ReportError(422, "This widget has no matching row drill-through action")
            target = pages.get(target_action["page_id"])
            target_filter = next((item for item in (target or {}).get("filters", [])
                                  if item["id"] == target_action["filter_id"] and item["status"] == "READY"), None)
            if not target or not target_filter or drill["value"] in (None, ""):
                raise ReportError(422, "The drill-through selection or destination is unavailable")
            defaults = {item["id"]: item["default"] for item in target["filters"] if item.get("default")}
            remembered = _filter_state(body.get("destination_filter_state"))
            filter_state = {
                **defaults, **{item["id"]: remembered[item["id"]] for item in target["filters"]
                               if item["id"] in remembered and item["status"] == "READY"},
                target_filter["id"]: [drill["value"]],
            }
            result = await self.page_data(report_id, target["id"], {
                "version": row["version_num"], "filter_state": filter_state,
            })
            return {**result, "filter_state": filter_state}
        action = (visual or {}).get("config", {}).get("action")
        if not action:
            raise ReportError(422, "this widget has no supported button action")
        target_id = action.get("page_id")
        if action["type"] == "back":
            previous = body.get("previous_page_id")
            target_id = previous if previous in pages and previous != page_id else next(iter(pages))
        elif action["type"] == "apply_filters":
            target_id = page_id
        target = pages.get(target_id)
        if target is None:
            raise ReportError(422, "the button target is unavailable in this report version")
        if action["type"] == "apply_filters":
            filter_state = {**_filter_state(body.get("filter_state")), **action["filter_state"]}
        else:
            filter_state = {item["id"]: item["default"] for item in target["filters"] if item.get("default")}
        result = await self.page_data(report_id, target["id"], {
            "version": row["version_num"],
            "filter_state": filter_state,
        })
        return {**result, "filter_state": filter_state}

    async def _visual(
        self,
        version_id: str,
        plan: dict[str, Any],
        page: Mapping[str, Any],
        state: Mapping[str, list[Any]],
        cross: Mapping[str, Any] | None,
        cross_source: Mapping[str, Any] | None,
        catalog: binding.Catalog,
        provider: Any,
    ) -> dict[str, Any]:
        if plan["status"] != "READY":
            return {
                "status": plan["status"].lower(),
                "message": plan.get("reason"),
                "rows": [],
                "columns": [],
                "row_count": 0,
                "truncated": False,
                "cached": False,
                "applied_filters": [],
                "skipped_filters": [],
            }
        filters, applied, skipped = [], [], []
        for item in page["filters"]:
            values = state.get(item["id"])
            if item["status"] != "READY" or not values:
                continue
            column = catalog.column(plan["dataset"], item["column"])
            if column is None:
                skipped.append(
                    {
                        "filter": item["id"],
                        "label": item["label"],
                        "reason": f"no {item['column']} column in {plan['dataset']}",
                    }
                )
                continue
            filters.append({"column": column, "op": "in", "value": values})
            applied.append(item["id"])
        cross_applied = False
        if cross_source and cross and plan["id"] != cross_source["id"]:
            column = catalog.column(plan["dataset"], cross_source["category"])
            grain = cross_source.get("grains", {}).get(cross_source["category"])
            selected = _cross_filters(column, cross.get("value"), grain)
            if selected:
                filters.extend(selected)
                cross_applied = True
            else:
                skipped.append(
                    {
                        "filter": "cross_filter",
                        "label": cross_source["title"],
                        "reason": "invalid date selection" if column else f"no {cross_source['category']} column in {plan['dataset']}",
                    }
                )
        key = (version_id, page["id"], plan["id"], _hash(filters))
        hit = self._cache.get(key)
        if hit and hit[0] > time.monotonic():
            return {
                **hit[1],
                "cached": True,
                "applied_filters": applied,
                "skipped_filters": skipped,
                "cross_filtered": cross_applied,
            }
        try:
            result = await run_plan(provider, plan, filters)
        except (ValueError, LakebaseError, TimeoutError) as error:
            LOGGER.warning("Report widget %s query failed: %s", plan["id"], type(error).__name__)
            return {
                "status": "error",
                "message": str(error) if isinstance(error, ValueError) else "The data source could not load this widget.",
                "rows": [],
                "columns": [],
                "row_count": 0,
                "truncated": False,
                "cached": False,
                "applied_filters": applied,
                "skipped_filters": skipped,
            }
        self._cache[key] = (time.monotonic() + CACHE_SECONDS, result)
        if len(self._cache) > 2000:
            self._cache.clear()
        return {
            **result,
            "cached": False,
            "applied_filters": applied,
            "skipped_filters": skipped,
            "cross_filtered": cross_applied,
        }

    async def filter_options(self, report_id: str, filter_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        row = self._version(report_id, body.get("version"))
        definition = json.loads(row["definition_json"])
        page, item = next(
            ((p, f) for p in definition["pages"] for f in p["filters"] if f["id"] == filter_id), (None, None)
        )
        if page is None or item is None:
            raise ReportError(404, f"filter {filter_id!r} not found")
        if item["status"] != "READY":
            return {"filter_id": filter_id, "values": [], "truncated": False, "message": item.get("reason")}
        catalog = await self._definition_catalog(definition)
        state = _filter_state(body.get("filter_state"))
        filters: list[dict[str, Any]] = []
        narrowed_by = []
        for other in page["filters"]:
            values = state.get(other["id"])
            column = catalog.column(item["dataset"], other.get("column") or "")
            if other["id"] == filter_id or other["status"] != "READY" or not values or column is None:
                continue
            filters.append({"column": column, "op": "in", "value": values})
            narrowed_by.append(other["id"])
        filters.extend(item.get("table_filters") or [])
        search = str(body.get("search") or "").strip()
        if search:
            filters.append({"column": item["column"], "op": "like", "value": search})
        spec = QuerySpec.from_dict(
            {
                "dataset": item["dataset"],
                "dimensions": [item["column"]],
                "measures": [{"column": item["column"], "agg": "count", "label": "count"}],
                "filters": filters,
                "order": [item["column"]],
                "limit": OPTION_LIMIT + 1,
            }
        )
        result = await self._provider(definition["domain"]).query(spec)
        rows = [dict(r) for r in result.rows]
        return {
            "filter_id": filter_id,
            "narrowed_by": narrowed_by,
            "truncated": len(rows) > OPTION_LIMIT,
            "values": [
                {"value": r[item["column"]], "count": r["count"]}
                for r in rows[:OPTION_LIMIT]
                if r[item["column"]] is not None
            ],
        }


_NOT_DATA_TABLES = frozenset({"AUTO_DATE", "FIELD_PARAMETER", "CALCULATION_GROUP", "MEASURES_ONLY"})


def _publication_blocker(extraction: Mapping[str, Any], review: Mapping[str, Any]) -> str | None:
    if review["verdict"] == "NOTHING_TO_SHOW":
        return "No data visual is mapped yet."
    if (extraction.get("measure_step") or {}).get("runtime") == "claude" and review["counts"]["needs_review"]:
        return "Resolve the report's unmapped visuals before publishing."
    return None


def _match_tables(extraction: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The report's tables for ``match_report_to_l3``: each with the columns its visuals use, else all."""
    used: dict[str, set[str]] = {}
    for page in extraction["pages"]:
        for visual in page["visuals"]:
            for f in visual["fields"]:
                if f["kind"] == "COLUMN":
                    used.setdefault(f["table"], set()).add(f["name"])
    for ref in binding.filter_fields(extraction):
        if ref.get("kind") == "COLUMN":
            used.setdefault(ref["table"], set()).add(ref["name"])
    tables = []
    for table in extraction.get("tables") or []:
        columns = sorted(used.get(table["name"], set())) or [c["name"] for c in table.get("columns", [])]
        if table.get("kind") not in _NOT_DATA_TABLES and columns:
            tables.append({"name": table["name"], "columns": columns[:2000]})
    known = {t["name"] for t in tables}
    tables += [{"name": t, "columns": sorted(c)} for t, c in used.items() if t not in known]
    return tables


def _filter_state(raw: Any) -> dict[str, list[Any]]:
    if not isinstance(raw, dict):
        return {}
    return {str(k): list(v) if isinstance(v, list) else [v] for k, v in raw.items() if v not in (None, [], "")}


def _cross_source(page: Mapping[str, Any], cross: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not cross:
        return None
    source = next((v for v in page["visuals"] if v["id"] == cross.get("visual_id")), None)
    if source is None or source["status"] != "READY":
        return None
    if source["kind"] == "TABLE":
        column = cross.get("column")
        if any(item["source_column"] == column for item in source.get("row_actions", [])):
            return {**source, "category": column}
        return None
    return source if source.get("category") else None


# ---------------------------------------------------------------------------
# Running one visual's plan
# ---------------------------------------------------------------------------


def _cross_filters(column: str | None, value: Any, grain: str | None) -> list[dict[str, Any]]:
    if column is None:
        return []
    if not grain:
        return [{"column": column, "op": "eq", "value": value}]
    try:
        start = date.fromisoformat(str(value)[:10])
        if grain in ("day", "week"):
            end = start + timedelta(days=7 if grain == "week" else 1)
        else:
            offset = {"month": 1, "quarter": 3, "year": 12}[grain]
            year, month = divmod(start.month - 1 + offset, 12)
            end = date(start.year + year, month + 1, 1)
    except (ValueError, OverflowError, KeyError):
        return []
    return [
        {"column": column, "op": "gte", "value": start.isoformat()},
        {"column": column, "op": "lt", "value": end.isoformat()},
    ]


async def _aggregate(
    provider: Any,
    dataset: str,
    dims: Sequence[str],
    column: str,
    agg: str,
    filters: Sequence[Mapping[str, Any]],
    grains: Mapping[str, str] | None = None,
    join: Mapping[str, Any] | None = None,
    figure_filters: Sequence[Mapping[str, Any]] = (),
) -> dict[tuple[Any, ...], Any]:
    figure_filter_support = (
        getattr(provider, "supports_measure_filters", False)
        and (os.getenv("BYOP_MCP_FILTERED_AGGREGATES") or "").lower() in ("1", "true", "yes", "on")
    )
    raw: dict[str, Any] = {
        "dataset": dataset,
        "dimensions": list(dims),
        "measures": [{"column": column, "agg": agg, "label": "__v", "filters": list(figure_filters) if figure_filter_support else []}],
        "filters": list(filters) if figure_filter_support else [*filters, *figure_filters],
        "limit": _FETCH_LIMIT,
        "join": join,
    }
    # One date dimension can be grouped at a period (a Power BI date table's Month or Year).
    grains = grains or {}
    timed = next((d for d in dims if grains.get(d)), None)
    if timed:
        raw["time"] = {"column": timed, "grain": grains[timed]}
    spec = QuerySpec.from_dict(raw)
    result = await provider.query(spec)
    if result.meta.get("truncated"):
        raise ValueError("The data source returned too many groups for this visual; narrow the filters.")
    return {tuple(row.get(d) for d in dims): row.get("__v") for row in result.rows}


async def _value(
    provider: Any,
    plan: Mapping[str, Any],
    value: Mapping[str, Any],
    dims: Sequence[str],
    filters: Sequence[Mapping[str, Any]],
) -> dict[tuple[Any, ...], Any]:
    if value.get("kind") == "ratio":
        top, bottom = value["numerator"], value["denominator"]
        numerator, denominator = await asyncio.gather(
            _aggregate(
                provider,
                plan["dataset"],
                dims,
                top["column"],
                top["agg"],
                filters,
                plan.get("grains"),
                plan.get("join"),
                top.get("filters", []),
            ),
            _aggregate(
                provider,
                plan["dataset"],
                dims,
                bottom["column"],
                bottom["agg"],
                filters,
                plan.get("grains"),
                plan.get("join"),
                bottom.get("filters", []),
            ),
        )
        scale = 100 if value.get("format") == "percent" else 1
        return {
            key: round(scale * (numerator.get(key) or 0) / den, 2) if den else None for key, den in denominator.items()
        }
    return await _aggregate(
        provider,
        plan["dataset"],
        dims,
        value["column"],
        value["agg"],
        filters,
        plan.get("grains"),
        plan.get("join"),
        value.get("filters", []),
    )


def _sort_key(value: Any) -> tuple[int, Any]:
    if value is None:
        return (2, 0)
    return (0, value) if isinstance(value, int | float) else (1, str(value))


async def run_plan(provider: Any, plan: Mapping[str, Any], extra: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    filters = [*plan["fixed_filters"], *extra]
    kind = plan["kind"]
    if kind == "TABLE" and not plan["values"]:
        spec = QuerySpec.from_dict(
            {
                "dataset": plan["dataset"],
                "dimensions": plan["columns"],
                "filters": filters,
                "order": plan["order"],
                "limit": plan["limit"] + 1,
                "join": plan.get("join"),
            }
        )
        result = await provider.query(spec)
        rows = [{c: row.get(c) for c in plan["columns"]} for row in result.rows]
        columns = [{"key": c, "label": c, "role": "column"} for c in plan["columns"]]
        finished = _finish(rows, columns, plan)
        if result.meta.get("truncated") and not plan.get("top_n"):
            finished.update(status="truncated", truncated=True)
        return finished
    dims = list(dict.fromkeys(plan["columns"] if kind == "TABLE" else (d for d in (plan.get("category"), plan.get("series")) if d)))
    series = await asyncio.gather(*(_value(provider, plan, v, dims, filters) for v in plan["values"]))
    keys: list[tuple[Any, ...]] = []
    for found in series:
        keys.extend(k for k in found if k not in keys)
    if not dims and not keys:
        keys = [()]
    rows = []
    for key in keys:
        row = dict(zip(dims, key, strict=True))
        for value, found in zip(plan["values"], series, strict=True):
            row[value["label"]] = found.get(key)
        rows.append(row)
    for item in reversed(plan["order"] or []):
        name = item.lstrip("-")
        rows.sort(key=lambda r, n=name: _sort_key(r.get(n)), reverse=item.startswith("-"))
    columns = []
    if kind == "TABLE":
        columns = [{"key": c, "label": c, "role": "column"} for c in plan["columns"]]
    else:
        if category := plan.get("category"):
            columns.append({"key": category, "label": category, "role": "category"})
            if grain := (plan.get("grains") or {}).get(category):
                columns[-1]["grain"] = grain
        if plan.get("series") and plan["series"] != plan.get("category"):
            columns.append({"key": plan["series"], "label": plan["series"], "role": "series"})
    columns += [
        {
            "key": v["label"],
            "label": v["label"],
            "role": "value",
            "format": v.get("format", "number"),
            **({"chart_type": v["chart_type"]} if v.get("chart_type") else {}),
            "target": v.get("target"),
            "higher_is_better": v.get("higher_is_better"),
        }
        for v in plan["values"]
    ]
    return _finish(rows, columns, plan)


def _finish(rows: list[dict[str, Any]], columns: list[dict[str, Any]], plan: Mapping[str, Any]) -> dict[str, Any]:
    # A Top N visual is cut on purpose; only a cut past the row limit is a truncation.
    truncated = len(rows) > plan["limit"] and not plan.get("top_n")
    rows = rows[: plan["limit"]]
    has_values = any(c["role"] == "value" for c in columns)
    empty = not rows or (
        has_values and all(r.get(c["key"]) is None for r in rows for c in columns if c["role"] == "value")
    )
    return {
        "status": "empty" if empty else "truncated" if truncated else "ok",
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "truncated": truncated,
    }


def public_definition(definition: Mapping[str, Any], catalog: binding.Catalog) -> dict[str, Any]:
    """The definition the browser gets: layout, labels and interactions, never the queries."""
    pages = []
    one_pages = {page["page_id"]: page for page in definition.get("one_pages", [])}
    definitions = dict(definition.get("widget_definitions", {}))
    for page in definition["pages"]:
        one_page = one_pages.get(page["id"], {})
        one_records = {entry["visual_id"]: entry for entry in one_page.get("records", [])}
        ready_filters = [f for f in page["filters"] if f["status"] == "READY"]
        visuals = []
        for plan in page["visuals"]:
            ready = plan["status"] == "READY"
            takes = [f["id"] for f in ready_filters if ready and catalog.column(plan["dataset"], f["column"])]
            targets = []
            row_actions = plan.get("row_actions", [])
            cross_columns = (
                [item["source_column"] for item in row_actions] if plan["kind"] == "TABLE" else [plan.get("category")]
            )
            if ready and any(cross_columns):
                targets = [
                    o["id"]
                    for o in page["visuals"]
                    if o["id"] != plan["id"]
                    and o["status"] == "READY"
                    and any(column and catalog.column(o["dataset"], column) for column in cross_columns)
                ]
            one_record = one_records.get(plan["id"])
            if one_record:
                widget_kind = one_record["widget"]["widget_kind"]
                definitions[widget_kind] = one_record["definition"]
            else:
                widget_kind = plan.get("widget_kind", widgets.pin(plan["kind"]))
            visuals.append(
                {
                    "id": plan["id"],
                    "title": plan["title"],
                    "kind": plan["kind"],
                    "widget_kind": widget_kind,
                    "widget_id": one_record["widget"]["widget_id"] if one_record else None,
                    "row_actions": row_actions,
                    "config": plan.get("config", {}),
                    "config_metadata": {"layouts": [plan["grid"]]},
                    "source_type": plan["source_type"],
                    "fit": plan["fit"],
                    "grid": plan["grid"],
                    "status": plan["status"],
                    "reason": plan.get("reason"),
                    "horizontal": plan.get("horizontal", False),
                    "donut": plan.get("donut", False),
                    "category": plan.get("category"),
                    "series": plan.get("series"),
                    "values": [
                        {
                            "label": v["label"],
                            "format": v.get("format", "number"),
                            "target": v.get("target"),
                            "higher_is_better": v.get("higher_is_better"),
                        }
                        for v in plan.get("values", [])
                    ],
                    "accepts_filters": takes,
                    "cross_filter_targets": targets,
                    "top_n": plan.get("top_n"),
                    "approximate": plan.get("approximate", False),
                    "notes": [
                        *(
                            f"Power BI tooltip '{name}' is unavailable in My Reports"
                            for name in plan.get("ignored_tooltips", [])
                        ),
                        *(
                            f"'{name}' is not in the dataset, so the column is left out"
                            for name in plan.get("skipped_fields", [])
                        ),
                        *(
                            f"A {i['scope'].lower()} filter is not applied: {i['reason']}"
                            for i in plan.get("ignored_filters", [])
                        ),
                        *(f"Read from its DAX by the model: {note}" for note in plan.get("value_notes", [])),
                        *(f"{note}, the figure's own table" for note in plan.get("conformed", [])),
                    ],
                }
            )
        pages.append(
            {
                "id": page["id"],
                "name": page["name"],
                "dashboard_id": one_page.get("dashboard_id"),
                "notes": page.get("notes", []),
                "filters": [
                    {
                        "id": f["id"],
                        "label": f["label"],
                        "widget_kind": f.get("widget_kind", widgets.pin("SLICER")),
                        "default": f.get("default", []),
                        "status": f["status"],
                        "reason": f.get("reason"),
                    }
                    for f in page["filters"]
                ],
                "visuals": visuals,
            }
        )
    return {
        "report_id": definition["report_id"],
        "version": definition["version"],
        "title": definition["title"],
        "domain": definition["domain"],
        "published_at": definition["published_at"],
        "source": definition.get("source"),
        "pages": pages,
        "widget_definitions": definitions,
    }
