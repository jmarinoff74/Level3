"""ChatKit widget builders for the in-chat BYOP experience.

Hand-built ``DynamicWidgetRoot.model_validate({...})`` dicts on purpose:
the named widget classes are deprecated upstream, and ``.widget`` templates
add a second source language (Jinja2-in-JSON) for no gain here. Everything
is Card/ListView-shaped — the safest vocabulary the deployed chatkit.js
renders.

Action contract (handled by ``TakGenServer.action()`` / the frontend
``widgets.onAction``): server actions ``byop.pick_candidate``,
``byop.approve_measure``, ``byop.reject_measure``, ``byop.ingest``,
``byop.retry``; client actions ``byop.open_dashboard``,
``byop.prefill_search``. Every payload carries ``session_id``.
"""

from __future__ import annotations

from typing import Any

from chatkit.widgets import DynamicWidgetRoot

# Enough scrollback to see what the agent just did without the card growing
# unbounded in the thread.
_TRACE_LOG_LINES = 12
_MAPPING_LOG_ROWS = 12

_STEPS = ("uploaded", "extracting", "tracing", "awaiting_human", "resolved", "ingesting", "ingested")
_STEP_LABELS = {
    "uploaded": "Uploaded",
    "extracting": "Extracting",
    "tracing": "Tracing",
    "awaiting_human": "Your input",
    "resolved": "Resolved",
    "ingesting": "Ingesting",
    "ingested": "Ingested",
    "failed": "Failed",
}


def _text(
    value: str, *, size: str | None = None, weight: str | None = None, color: str | None = None
) -> dict[str, Any]:
    node: dict[str, Any] = {"type": "Text", "value": value}
    if size:
        node["size"] = size
    if weight:
        node["weight"] = weight
    if color:
        node["color"] = color
    return node


def _markdown(value: str) -> dict[str, Any]:
    """Agent narration arrives as markdown — table names in backticks, emphasis
    on what it decided. A Text node would show the syntax verbatim."""
    return {"type": "Markdown", "value": value}


def _clip(value: str, limit: int) -> str:
    """Trim on a word boundary. Cutting mid-word ("aren't used in any re")
    reads like a rendering bug rather than a deliberate summary."""
    text = " ".join(str(value).split())
    if len(text) <= limit:
        return text
    head = text[:limit].rsplit(" ", 1)[0]
    return f"{head or text[:limit]}…"


def _badge(label: str, color: str = "secondary") -> dict[str, Any]:
    return {"type": "Badge", "label": label, "color": color}


def _button(label: str, action: dict[str, Any], *, style: str = "primary") -> dict[str, Any]:
    return {"type": "Button", "label": label, "style": style, "onClickAction": action}


def _server_action(action_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"type": action_type, "payload": payload, "handler": "server", "loadingBehavior": "self"}


def _client_action(action_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"type": action_type, "payload": payload, "handler": "client"}


def _row(children: list[dict[str, Any]], *, wrap: bool = True) -> dict[str, Any]:
    node: dict[str, Any] = {"type": "Row", "gap": 2, "children": children}
    if wrap:
        node["wrap"] = "wrap"
    return node


def _col(children: list[dict[str, Any]]) -> dict[str, Any]:
    return {"type": "Col", "gap": 2, "children": children}


def _card(children: list[dict[str, Any]], *, status_text: str | None = None) -> DynamicWidgetRoot:
    card: dict[str, Any] = {"type": "Card", "size": "md", "children": children}
    if status_text:
        card["status"] = {"text": status_text}
    return DynamicWidgetRoot.model_validate(card)


def _plain_card(children: list[dict[str, Any]]) -> DynamicWidgetRoot:
    """A card with no status strip — session ids and other plumbing are for
    the server log, not for the person watching their report migrate."""
    return _card(children)


def build_progress_card(snapshot: dict[str, Any]) -> DynamicWidgetRoot:
    """The one pinned, replaced-in-place session progress card."""
    session = snapshot["session"]
    status = session["status"]
    state = session.get("state") or {}
    session_id = session["id"]
    title = state.get("report_title") or "PowerBI report"
    coverage = snapshot.get("coverage") or {}

    step_children: list[dict[str, Any]] = []
    reached = _STEPS.index(status) if status in _STEPS else None
    for i, step in enumerate(_STEPS):
        if status == "failed":
            color = "danger" if step == "tracing" else "secondary"
        elif reached is None:
            color = "secondary"
        elif i < reached:
            color = "success"
        elif i == reached:
            color = "info"
        else:
            color = "secondary"
        step_children.append(_badge(_STEP_LABELS[step], color))

    children: list[dict[str, Any]] = [
        _row(
            [
                _text(f"Report migration — {title}", weight="semibold"),
                _badge(_STEP_LABELS.get(status, status), "danger" if status == "failed" else "info"),
            ]
        ),
        _row(step_children),
    ]

    confirmed = coverage.get("confirmed")
    needs_input = coverage.get("needs_input")
    not_reached = coverage.get("not_reached")
    if confirmed is not None:
        children.append(
            _text(
                f"Fields: {confirmed} confirmed · {needs_input or 0} need input · {not_reached or 0} not reached",
                size="sm",
                color="secondary",
            )
        )
    if session.get("error_text"):
        children.append(_text(str(session["error_text"])[:300], size="sm", color="danger"))
        children.append(_row([_button("Retry", _server_action("byop.retry", {"session_id": session_id}))]))
    return _plain_card(children)


def build_trace_log_card(session_id: str, lines: list[str], *, status: str) -> DynamicWidgetRoot:
    """The live trace log — what the agent is doing right now, replaced in
    place. The /bridge page's most-watched panel; without it a chat-driven
    trace looks like nothing is happening for minutes at a time."""
    body: list[dict[str, Any]] = [
        _row(
            [
                _text("Lineage trace", weight="semibold"),
                _badge(_STEP_LABELS.get(status, status), "danger" if status == "failed" else "info"),
            ]
        )
    ]
    if not lines:
        body.append(_text("Waiting for the first step…", size="sm", color="secondary"))
    for line in lines[-_TRACE_LOG_LINES:]:
        body.append(_markdown(f"· {_clip(line, 320)}"))
    return _plain_card(body)


def build_mapping_log_card(snapshot: dict[str, Any]) -> DynamicWidgetRoot:
    """Every confirmed mapping so far — the audit trail the /bridge page shows
    as a table. Rendered from durable rows, so it survives a restart."""
    mappings = snapshot.get("mappings") or []
    body: list[dict[str, Any]] = [
        _row(
            [
                _text("Confirmed mappings", weight="semibold"),
                _badge(f"{len(mappings)}", "success" if mappings else "secondary"),
            ]
        )
    ]
    if not mappings:
        body.append(_text("Nothing confirmed yet.", size="sm", color="secondary"))
    for mapping in mappings[:_MAPPING_LOG_ROWS]:
        target = ".".join(part for part in (mapping.get("resolved_schema"), mapping.get("resolved_table")) if part)
        column = mapping.get("resolved_column")
        if column:
            target = f"{target}.{column}"
        label = mapping.get("measure_name") or mapping.get("field_id") or "field"
        body.append(
            _row(
                [
                    _badge("measure" if mapping.get("measure_name") else "table", "secondary"),
                    _text(str(label)[:60], size="sm"),
                    _text(f"→ {target or 'unresolved'}"[:90], size="sm", color="secondary"),
                ]
            )
        )
    if len(mappings) > _MAPPING_LOG_ROWS:
        body.append(_text(f"… and {len(mappings) - _MAPPING_LOG_ROWS} more", size="sm", color="secondary"))
    return _plain_card(body)


def build_candidate_card(
    session_id: str, field_id: str, candidates: list[dict[str, Any]], *, resolved: dict[str, Any] | None = None
) -> DynamicWidgetRoot:
    """Pick-a-table card for one awaiting field; ``resolved`` renders the
    post-click confirmed state (PR4 replaces the widget in place)."""
    if resolved is not None:
        target = f"{resolved.get('schema')}.{resolved.get('table')}"
        if resolved.get("column"):
            target += f".{resolved['column']}"
        return _card(
            [
                _row([_text(f"{field_id}", weight="semibold"), _badge("Confirmed", "success")]),
                _text(f"Mapped to {target}", size="sm"),
            ]
        )

    children: list[dict[str, Any]] = [
        _row([_text(f"Where does “{field_id}” live?", weight="semibold"), _badge("Needs input", "warning")]),
    ]
    for candidate in candidates[:3]:
        target = f"{candidate.get('schema_name')}.{candidate.get('table_name')}"
        if candidate.get("column_name"):
            target += f".{candidate['column_name']}"
        confidence = candidate.get("confidence")
        label = f"{target} · {round(float(confidence) * 100)}%" if confidence is not None else target
        children.append(
            _row(
                [
                    _button(
                        label[:80],
                        _server_action(
                            "byop.pick_candidate",
                            {
                                "session_id": session_id,
                                "field_id": field_id,
                                "candidate_id": candidate.get("id"),
                                "schema": candidate.get("schema_name"),
                                "table": candidate.get("table_name"),
                                "column": candidate.get("column_name"),
                            },
                        ),
                        style="secondary",
                    )
                ]
            )
        )
    children.append(
        _row(
            [
                _button(
                    "Search for something else…",
                    _client_action(
                        "byop.prefill_search",
                        {
                            "session_id": session_id,
                            "field_id": field_id,
                            "hint": f"Search tables for {field_id}: ",
                        },
                    ),
                    style="secondary",
                )
            ]
        )
    )
    return _card(children)


def build_measure_card(session_id: str, candidate: dict[str, Any], *, decided: str | None = None) -> DynamicWidgetRoot:
    """Approve/keep-as-table card for one proposed DAX→SQL translation."""
    measure_name = str(candidate.get("measure_name") or "")
    field_id = str(candidate.get("field_id") or "")
    evidence = candidate.get("evidence_json") or {}
    sql_expression = str(evidence.get("sql_expression") or "")
    notes = str(evidence.get("notes") or "")

    if decided is not None:
        badge = _badge("Approved", "success") if decided == "approved" else _badge("Kept as table", "secondary")
        return _card(
            [
                _row([_text(f"Measure “{measure_name}”", weight="semibold"), badge]),
                _text(sql_expression[:200], size="sm", color="secondary"),
            ]
        )

    children: list[dict[str, Any]] = [
        _row([_text(f"Measure “{measure_name}” → SQL", weight="semibold"), _badge("Review", "warning")]),
        _text(sql_expression[:300], size="sm"),
    ]
    if notes:
        children.append(_text(notes[:200], size="sm", color="secondary"))
    payload = {
        "session_id": session_id,
        "field_id": field_id,
        "measure_name": measure_name,
        "resolved_column": candidate.get("column_name"),
        "sql_expression": sql_expression,
        "candidate_id": candidate.get("id"),
    }
    children.append(
        _row(
            [
                _button("Approve", _server_action("byop.approve_measure", payload)),
                _button("Keep as table", _server_action("byop.reject_measure", payload), style="secondary"),
            ]
        )
    )
    return _card(children)


def build_question_card(question: dict[str, Any]) -> DynamicWidgetRoot:
    """The migration agent asked something — free-text reply in the thread."""
    return _card(
        [
            _row([_text("The migration agent asks", weight="semibold"), _badge("Question", "warning")]),
            _text(str(question.get("question") or "")[:500]),
            _text("Just reply here in the chat — I'll record your answer.", size="sm", color="secondary"),
        ]
    )


def build_ingest_ready_card(snapshot: dict[str, Any]) -> DynamicWidgetRoot:
    session = snapshot["session"]
    coverage = snapshot.get("coverage") or {}
    confirmed = coverage.get("confirmed")
    return _card(
        [
            _row([_text("Every field has a confirmed mapping", weight="semibold"), _badge("Ready", "success")]),
            _text(
                f"{confirmed} field(s) traced to governed sources."
                if confirmed is not None
                else "The report is fully traced.",
                size="sm",
                color="secondary",
            ),
            _row([_button("Ingest as live dashboard", _server_action("byop.ingest", {"session_id": session["id"]}))]),
        ]
    )


def build_ingest_pending_card(session_id: str) -> DynamicWidgetRoot:
    """Replaces the ingest-ready card the moment the button is clicked —
    the mirror's ``ingested`` event delivers the final card with the link."""
    return _plain_card(
        [
            _row([_text("Ingesting…", weight="semibold"), _badge("Working", "info")]),
            _text("Building the live dashboard — the link will appear here shortly.", size="sm", color="secondary"),
        ]
    )


def build_ingested_card(session_id: str, dashboard_id: str, title: str | None = None) -> DynamicWidgetRoot:
    return _card(
        [
            _row([_text("Report rebuilt as a live dashboard", weight="semibold"), _badge("Ingested", "success")]),
            _text(title or "Your report now refreshes with everything else on the platform.", size="sm"),
            _row(
                [
                    _button(
                        "Open dashboard",
                        _client_action("byop.open_dashboard", {"session_id": session_id, "dashboard_id": dashboard_id}),
                    )
                ]
            ),
        ]
    )
