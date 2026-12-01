"""Builders for the BYOP tests: tiny PBIR archives, a stub model, a fake S3 client."""

from __future__ import annotations

import io
import json
import zipfile
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, cast

from botocore.exceptions import ClientError

from central_reporting_agent.reports.pbir import SemanticModel
from central_reporting_agent.reports.pbir.model import (
    ModelColumn,
    ModelMeasure,
    ModelRelationship,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

PAGES = "Report/definition/pages"


def column(table: str, name: str) -> dict[str, object]:
    """Return a PBIR column reference."""
    return {"Column": {"Expression": {"SourceRef": {"Entity": table}}, "Property": name}}


def measure(table: str, name: str) -> dict[str, object]:
    """Return a PBIR measure reference."""
    return {"Measure": {"Expression": {"SourceRef": {"Entity": table}}, "Property": name}}


def aggregated(field_ref: dict[str, object], function: int) -> dict[str, object]:
    """Wrap a field in a PBIR aggregation (0 SUM, 3 MIN, ...)."""
    return {"Aggregation": {"Expression": field_ref, "Function": function}}


def visual(
    name: str,
    visual_type: str,
    *,
    box: tuple[float, float, float, float] = (0, 0, 100, 50),
    roles: Mapping[str, Sequence[dict[str, object]]] | None = None,
    title: str | None = None,
) -> dict[str, object]:
    """Return one PBIR visual container; `box` is x, y, width, height."""
    x, y, width, height = box
    body: dict[str, object] = {"visualType": visual_type}
    if roles:
        body["query"] = {
            "queryState": {role: {"projections": [{"field": ref} for ref in refs]} for role, refs in roles.items()},
        }
    if title is not None:
        body["visualContainerObjects"] = {
            "title": [{"properties": {"text": {"expr": {"Literal": {"Value": f"'{title}'"}}}}}],
        }
    return {
        "name": name,
        "position": {"x": x, "y": y, "z": 1000, "width": width, "height": height},
        "visual": body,
    }


def textbox(name: str, *lines: str) -> dict[str, object]:
    """Return a PBIR textbox with one paragraph per line."""
    paragraphs = [{"textRuns": [{"value": line}]} for line in lines]
    return {
        "name": name,
        "position": {"x": 0, "y": 0, "z": 0, "width": 200, "height": 40},
        "visual": {
            "visualType": "textbox",
            "objects": {"general": [{"properties": {"paragraphs": paragraphs}}]},
        },
    }


def group(name: str, *, x: float, y: float, parent: str | None = None) -> dict[str, object]:
    """Return a PBIR visual group."""
    container: dict[str, object] = {
        "name": name,
        "position": {"x": x, "y": y, "z": 0, "width": 300, "height": 300},
        "visualGroup": {"displayName": f"Group {name}", "groupMode": "ScaleMode"},
    }
    if parent:
        container["parentGroupName"] = parent
    return container


@dataclass
class PageSpec:
    """One page for `build_pbix`."""

    page_id: str
    name: str
    visuals: list[dict[str, object]] = field(default_factory=list)
    hidden: bool = False
    width: int = 1280
    height: int = 720
    filters: list[dict[str, object]] = field(default_factory=list)
    drillthrough: bool = False
    # Written as the page's `pageBinding` and `type` when set.
    binding: dict[str, object] | None = None
    page_type: str | None = None


def _page_part(page: PageSpec) -> dict[str, object]:
    payload: dict[str, object] = {
        "name": page.page_id,
        "displayName": page.name,
        "width": page.width,
        "height": page.height,
    }
    if page.hidden:
        payload["visibility"] = "HiddenInViewMode"
    if page.filters:
        payload["filterConfig"] = {"filters": page.filters}
    if page.drillthrough:
        payload["pageBinding"] = {"name": "b1", "type": "Drillthrough", "parameters": []}
    if page.binding is not None:
        payload["pageBinding"] = page.binding
    if page.page_type is not None:
        payload["type"] = page.page_type
    return payload


def build_pbix(
    pages: Sequence[PageSpec],
    *,
    page_order: Sequence[str] | None = None,
    with_model: bool = True,
    report_filters: Sequence[dict[str, object]] = (),
    parts: Mapping[str, object] | None = None,
) -> bytes:
    """Return the bytes of a tiny PBIR PBIX; the model part is a placeholder.

    `parts` adds members by path: bytes as they are, anything else as JSON.
    """
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Report/definition/version.json", json.dumps({"version": "2.0.0"}))
        if report_filters:
            report = {"filterConfig": {"filters": list(report_filters)}}
            archive.writestr("Report/definition/report.json", json.dumps(report))
        order = list(page_order or [page.page_id for page in pages])
        archive.writestr(f"{PAGES}/pages.json", json.dumps({"pageOrder": order}))
        for page in pages:
            archive.writestr(f"{PAGES}/{page.page_id}/page.json", json.dumps(_page_part(page)))
            for item in page.visuals:
                path = f"{PAGES}/{page.page_id}/visuals/{item['name']}/visual.json"
                archive.writestr(path, json.dumps(item).encode("utf-16"))
        for path, content in (parts or {}).items():
            archive.writestr(path, content if isinstance(content, bytes) else json.dumps(content))
        if with_model:
            archive.writestr("DataModel", b"placeholder")
    return buffer.getvalue()


def build_legacy_pbix(layout: Mapping[str, object] | None = None) -> bytes:
    """Return a PBIX with only the legacy `Report/Layout` part; by default it has no pages."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        payload = json.dumps(layout or {"sections": []})
        archive.writestr("Report/Layout", payload.encode("utf-16-le"))
        archive.writestr("DataModel", b"placeholder")
    return buffer.getvalue()


# PBIR names `howCreated`; a legacy layout numbers it.
_HOW_CREATED_CODES = {"User": 1, "Drilling": 2, "Include": 3, "Exclude": 4, "Drillthrough": 5}


def _aliased(node: object, aliases: dict[str, str]) -> object:
    """Rewrite each `SourceRef.Entity` as a `Source` alias, the way a legacy query names it."""
    if isinstance(node, list):
        return [_aliased(item, aliases) for item in node]
    if not isinstance(node, dict):
        return node
    entity = _object(node.get("SourceRef")).get("Entity")
    if isinstance(entity, str):
        alias = aliases.setdefault(entity, f"t{len(aliases)}")
        return {**node, "SourceRef": {"Source": alias}}
    return {key: _aliased(value, aliases) for key, value in node.items()}


def _object(value: object) -> dict[str, Any]:
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def _legacy_filters(filters: Sequence[object]) -> str:
    legacy = []
    for raw in filters:
        entry = dict(_object(raw))
        if "field" in entry:
            entry["expression"] = entry.pop("field")
        how = entry.get("howCreated")
        if isinstance(how, str):
            entry["howCreated"] = _HOW_CREATED_CODES.get(how, 0)
        legacy.append(entry)
    return json.dumps(legacy)


def _legacy_visual(raw: dict[str, object]) -> dict[str, object]:
    """Write one PBIR visual part as a legacy visual container (no groups)."""
    body = _object(raw.get("visual"))
    query = _object(body.get("query"))
    aliases: dict[str, str] = {}
    selects: list[dict[str, object]] = []
    projections: dict[str, list[dict[str, object]]] = {}
    # A field renamed in the visual: PBIR's projection `displayName`, keyed by query name here.
    renamed: dict[str, dict[str, object]] = {}
    for role, spec in _object(query.get("queryState")).items():
        for projection in _object(spec).get("projections", []):
            name = f"{role}.{len(selects)}"
            field = _aliased(projection["field"], aliases)
            selects.append({**_object(field), "Name": name})
            projections.setdefault(role, []).append({"queryRef": name, "active": True})
            if projection.get("displayName"):
                renamed[name] = {"displayName": projection["displayName"]}
    sort = _object(query.get("sortDefinition"))
    order_by = [
        {
            "Direction": 2 if entry["direction"] == "Descending" else 1,
            "Expression": _aliased(entry["field"], aliases),
        }
        for entry in sort.get("sort", [])
    ]
    prototype: dict[str, object] = {
        "Version": 2,
        "From": [{"Name": alias, "Entity": entity, "Type": 0} for entity, alias in aliases.items()],
        "Select": selects,
    }
    if order_by:
        prototype["OrderBy"] = order_by
    single: dict[str, object] = {
        "visualType": body.get("visualType"),
        "projections": projections,
        "prototypeQuery": prototype,
        "objects": body.get("objects", {}),
        "vcObjects": body.get("visualContainerObjects", {}),
    }
    if renamed:
        single["columnProperties"] = renamed
    if sort.get("isDefaultSort"):
        single["hasDefaultSort"] = True
    if raw.get("isHidden"):
        single["display"] = {"mode": "hidden"}
    box = _object(raw.get("position"))
    filter_config = _object(raw.get("filterConfig"))
    return {
        "x": box["x"],
        "y": box["y"],
        "z": box["z"],
        "width": box["width"],
        "height": box["height"],
        "config": json.dumps({"name": raw["name"], "singleVisual": single}),
        "filters": _legacy_filters(filter_config.get("filters", [])),
    }


def legacy_layout(
    pages: Sequence[PageSpec],
    *,
    report_filters: Sequence[dict[str, object]] = (),
    bookmarks: Sequence[dict[str, object]] = (),
    public_custom_visuals: Sequence[str] = (),
) -> dict[str, object]:
    """Return the legacy `Report/Layout` of the report `build_pbix` writes as PBIR parts.

    Sections are stored out of order and the first page carries no ordinal, as Desktop does.
    """
    sections = []
    for ordinal, page in enumerate(pages):
        section: dict[str, object] = {
            "name": page.page_id,
            "displayName": page.name,
            "width": page.width,
            "height": page.height,
            "filters": _legacy_filters(page.filters),
            "config": json.dumps({"visibility": 1} if page.hidden else {}),
            "visualContainers": [_legacy_visual(item) for item in page.visuals],
        }
        if ordinal:
            section["ordinal"] = ordinal
        sections.append(section)
    return {
        "sections": list(reversed(sections)),
        "filters": _legacy_filters(report_filters),
        "config": json.dumps({"bookmarks": list(bookmarks)}),
        "publicCustomVisuals": list(public_custom_visuals),
    }


def sales_model() -> SemanticModel:
    """Return a small model: a fact, a dimension, a measures table, an auto date table."""
    return SemanticModel(
        tables=("sales", "product", "_Measures", "LocalDateTable_1", "Targets", "Summary"),
        columns=(
            ModelColumn("sales", "order_id", "string"),
            ModelColumn("sales", "amount", "Float64"),
            ModelColumn("sales", "product_id", "string"),
            ModelColumn("sales", "order_date", "datetime64[ns]"),
            ModelColumn("product", "product_id", "string"),
            ModelColumn("product", "product_name", "string"),
            ModelColumn("_Measures", "Column", "string"),
            ModelColumn("LocalDateTable_1", "Date", "datetime64[ns]"),
            ModelColumn("Targets", "target", "Int64"),
            ModelColumn("Summary", "total", "Float64"),
        ),
        measures=(
            ModelMeasure("_Measures", "Total amount", "SUM ( sales[amount] )"),
            ModelMeasure(
                "_Measures",
                "Amount per product",
                "DIVIDE ( [Total amount], DISTINCTCOUNT ( 'product'[product_id] ) )",
            ),
            ModelMeasure("_Measures", "Brand colour", '"#4D6A92" // not a table: sales'),
            ModelMeasure("sales", "Long", "x" * 2500),
        ),
        relationships=(
            ModelRelationship("sales", "product_id", "product", "product_id", active=True),
            ModelRelationship("sales", "order_date", "LocalDateTable_1", "Date", active=True),
        ),
        calculated_tables=frozenset({"_Measures", "Summary"}),
        queries={
            "sales": 'let\n    Source = sales_view,\n    #"Kept" = Source\nin\n    #"Kept"',
            "sales_view": (
                'let Source = DatabricksMultiCloud.Catalogs("host", "/sql/1.0/warehouses/w", []),'
                ' db = Source{[Name="cat",Kind="Database"]}[Data],'
                ' sc = db{[Name="sch",Kind="Schema"]}[Data],'
                ' v = sc{[Name="sales_vw",Kind="View"]}[Data] in v'
            ),
            "product": 'SharePoint.Tables("https://example.test/sites/x/", []){[Id="list-1"]}',
            "Targets": 'Table.FromRows(Json.Document(Binary.FromText("x")))',
        },
    )


@dataclass
class StubModelReader:
    """Returns a fixed model, or fails with a reason, and records the path it was given."""

    model: SemanticModel | None = None
    failure: Exception | None = None
    paths: list[Path] = field(default_factory=list)

    def read(self, path: Path) -> SemanticModel:
        """Return the model, as the metadata reader would."""
        self.paths.append(path)
        if self.failure is not None:
            raise self.failure
        if self.model is None:
            message = "no model configured"
            raise AssertionError(message)
        return self.model


def client_error(code: str) -> ClientError:
    """Return a botocore ClientError with this error code."""
    operation = "Operation"
    return ClientError({"Error": {"Code": code, "Message": code}}, operation)


@dataclass
class _Body:
    """A streaming body: each read continues where the last one stopped."""

    raw: bytes
    failure: Exception | None = None
    position: int = 0
    closed: bool = False

    def close(self) -> None:
        self.closed = True

    def read(self, size: int = -1) -> bytes:
        if self.failure is not None:
            raise self.failure
        end = len(self.raw) if size < 0 else self.position + size
        chunk = self.raw[self.position : end]
        self.position += len(chunk)
        return chunk


@dataclass
class FakeS3:
    """An in-memory bucket with boto3's call shapes."""

    objects: dict[str, bytes] = field(default_factory=dict)
    sizes: dict[str, int] = field(default_factory=dict)
    failures: dict[str, Exception] = field(default_factory=dict)
    # Raised while the body streams, after get_object itself succeeded.
    read_failures: dict[str, Exception] = field(default_factory=dict)
    # A key's version tag; an object rewritten after its HEAD gets a new one.
    etags: dict[str, str] = field(default_factory=dict)
    downloads: list[str] = field(default_factory=list)
    bodies: list[_Body] = field(default_factory=list)

    def _lookup(self, key: str) -> bytes:
        if key in self.failures:
            raise self.failures[key]
        if key not in self.objects:
            missing = "NoSuchKey"
            raise client_error(missing)
        return self.objects[key]

    def get_object(self, **kwargs: str) -> dict[str, object]:
        """Return the object body."""
        key = kwargs["Key"]
        data = self._lookup(key)
        if "IfMatch" in kwargs:
            if kwargs["IfMatch"] != self.etags.get(key, f'"{len(data)}"'):
                changed = "PreconditionFailed"
                raise client_error(changed)
            self.downloads.append(key)
        body = _Body(data, self.read_failures.get(key))
        self.bodies.append(body)
        return {"Body": body}

    def head_object(self, **kwargs: str) -> dict[str, object]:
        """Return the object size."""
        key = kwargs["Key"]
        data = self._lookup(key)
        return {
            "ContentLength": self.sizes.get(key, len(data)),
            "ETag": self.etags.get(key, f'"{len(data)}"'),
        }
