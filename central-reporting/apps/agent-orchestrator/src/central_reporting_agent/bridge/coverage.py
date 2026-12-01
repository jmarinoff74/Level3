"""Field-level congruency between a parsed PBIX report and what actually got
confirmed and (eventually) ingested — "how much of the original report did
we faithfully carry over?"

A pure, dependency-free computation over data the rest of ``bridge`` already
persists (``mappings.list_mappings``/``list_candidates``,
``questions.list_questions``, and the ``traceable_field_ids`` this module's
caller adds to session state at parse time) — no new storage of its own, kept
consistent with how ``orchestrator._settle_status_after_turn`` already
derives status live from those same tables rather than a persisted counter.

Surfaces a gap that isn't visible anywhere else today: a Claude turn can end
(hit max_turns, or error) having never looked at some traceable table at all
— no candidate, no question, no mapping. That field is invisible to
``mappings.unresolved_field_count``/``questions.open_question_count`` (both
only count fields that already have *some* row), so a session can reach
``resolved`` status and be ingested while silently dropping tables the agent
never got to. ``"not_reached"`` below is exactly that bucket.
"""

from __future__ import annotations

from typing import Any, Literal

FieldStatus = Literal["confirmed", "needs_input", "not_reached"]


def compute_coverage(
    *,
    traceable_field_ids: list[str],
    confirmed_mappings: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    open_question_field_ids: list[str],
) -> dict[str, Any]:
    mapping_by_field = {m["field_id"]: m for m in confirmed_mappings}
    unsupported_fields = {c["field_id"] for c in candidates if c.get("source_kind") == "unsupported_source"}
    candidate_field_ids = {c["field_id"] for c in candidates}
    open_question_fields = set(open_question_field_ids)

    # Older sessions (started before this module existed) never persisted
    # traceable_field_ids — fall back to every field this session has *any*
    # record of, so coverage still renders something rather than "0 total".
    field_ids = (
        list(traceable_field_ids)
        if traceable_field_ids
        else sorted(candidate_field_ids | set(mapping_by_field) | open_question_fields)
    )

    fields: list[dict[str, Any]] = []
    counts: dict[FieldStatus, int] = {"confirmed": 0, "needs_input": 0, "not_reached": 0}
    for field_id in field_ids:
        mapping = mapping_by_field.get(field_id)
        if mapping is not None:
            status: FieldStatus = "confirmed"
        elif field_id in candidate_field_ids or field_id in open_question_fields:
            status = "needs_input"
        else:
            status = "not_reached"
        counts[status] += 1
        fields.append(
            {
                "field_id": field_id,
                "status": status,
                "resolved_schema": mapping.get("resolved_schema") if mapping else None,
                "resolved_table": mapping.get("resolved_table") if mapping else None,
                "resolved_column": mapping.get("resolved_column") if mapping else None,
                "unsupported": field_id in unsupported_fields,
            }
        )

    total = len(field_ids)
    congruency_pct = round(counts["confirmed"] / total * 100, 1) if total else 0.0

    return {
        "total": total,
        "confirmed": counts["confirmed"],
        "needs_input": counts["needs_input"],
        "not_reached": counts["not_reached"],
        "unsupported_count": sum(1 for f in fields if f["unsupported"]),
        "congruency_pct": congruency_pct,
        "fields": fields,
    }
