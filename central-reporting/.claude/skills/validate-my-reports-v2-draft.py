#!/usr/bin/env python3
"""Check an authoring draft without connecting to Power BI, takOS or Dashboarding."""

import argparse
import json
from pathlib import Path
from typing import Any


def nonempty_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def index_records(
    value: Any, location: str, errors: list[str], key_field: str = "key"
) -> dict[str, dict[str, Any]]:
    if not isinstance(value, list):
        errors.append(f"{location} must be an array")
        return {}

    indexed = {}
    for position, record in enumerate(value):
        key = record.get(key_field) if isinstance(record, dict) else None
        if not nonempty_text(key):
            errors.append(f"{location}[{position}].{key_field} must be a nonempty string")
        elif key in indexed:
            errors.append(f"{location} has a duplicate key {key!r}")
        else:
            indexed[key] = record
    return indexed


def validate(draft: Any) -> list[str]:
    if not isinstance(draft, dict):
        return ["The draft must be a JSON object"]

    errors: list[str] = []
    for field in ("title", "source"):
        if not nonempty_text(draft.get(field)):
            errors.append(f"{field} must be a nonempty string")
    gaps = draft.get("gaps")
    if not isinstance(gaps, list) or any(not isinstance(gap, dict) for gap in gaps):
        errors.append("gaps must be an array of objects")

    pages = index_records(draft.get("pages"), "pages", errors)
    default = draft.get("default_page_key")
    if not nonempty_text(default) or default not in pages:
        errors.append("default_page_key must reference an existing page")

    filters_by_page = {
        page_key: index_records(page.get("filters"), f"{page_key}.filters", errors)
        for page_key, page in pages.items()
    }
    for page_key, page in pages.items():
        if not nonempty_text(page.get("title")):
            errors.append(f"{page_key}.title must be a nonempty string")
        widgets = index_records(page.get("widgets"), f"{page_key}.widgets", errors)
        for widget_key, widget in widgets.items():
            for field in ("title", "widget_definition_id"):
                if not nonempty_text(widget.get(field)):
                    errors.append(f"{page_key}.{widget_key}.{field} must be a nonempty string")
            definition = widget.get("widget_definition_id", "")
            if isinstance(definition, str) and nonempty_text(definition):
                kind, separator, version = definition.rpartition("@")
                if not separator or not kind.strip() or not version.isdecimal() or int(version) < 1:
                    errors.append(f"{page_key}.{widget_key}.widget_definition_id must use TYPE@version")
            if not isinstance(widget.get("layout"), dict) or not widget["layout"]:
                errors.append(f"{page_key}.{widget_key}.layout must be a nonempty object")
            if "data_binding" in widget and not isinstance(widget["data_binding"], dict):
                errors.append(f"{page_key}.{widget_key}.data_binding must be an object")

        actions = index_records(page.get("actions"), f"{page_key}.actions", errors, "action_id")
        for action_id, action in actions.items():
            label = f"{page_key}.{action_id}"
            source_key = action.get("source_widget_key")
            if not nonempty_text(source_key) or source_key not in widgets:
                errors.append(f"{label}.source_widget_key must reference a widget on {page_key}")
            if not nonempty_text(action.get("event")):
                errors.append(f"{label}.event must be a nonempty string")

            effect = action.get("effect")
            if effect == "navigate":
                destination = action.get("destination_page_key")
                if not nonempty_text(destination) or destination not in pages:
                    errors.append(f"{label}.destination_page_key must reference an existing page")
                    continue
                bindings = index_records(
                    action.get("filter_bindings", []), f"{label}.filter_bindings", errors, "destination_filter"
                )
                for filter_key, binding in bindings.items():
                    if filter_key not in filters_by_page[destination]:
                        errors.append(f"{label} targets unknown filter {destination}.{filter_key}")
                    if not nonempty_text(binding.get("source_field")) or not nonempty_text(binding.get("type")):
                        errors.append(f"{label}.{filter_key} needs a source field and type")
                    if "required" in binding and not isinstance(binding["required"], bool):
                        errors.append(f"{label}.{filter_key}.required must be a boolean")
            elif effect in ("cross_filter", "highlight"):
                targets = action.get("target_widget_keys")
                if not isinstance(targets, list) or not targets or any(
                    not nonempty_text(target) or target not in widgets for target in targets
                ):
                    errors.append(f"{label}.target_widget_keys must reference widgets on {page_key}")
            else:
                errors.append(f"{label}.effect must be navigate, cross_filter or highlight")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("draft", type=Path)
    args = parser.parse_args()
    try:
        errors = validate(json.loads(args.draft.read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    if errors:
        parser.exit(1, "\n".join(errors) + "\n")
    print("Draft structure and action references are valid.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
