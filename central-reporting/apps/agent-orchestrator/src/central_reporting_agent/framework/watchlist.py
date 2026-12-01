"""A persona's watchlist, in terms any domain can evaluate.

"Alert me when deviation closure falls below 95%" is the Exception half of the
EDA operating model. Stored as the user's own words in
``persona.declared.watchlist``, an entry becomes machine-evaluable the moment
it also names the domain and query behind the number — at which point one
evaluator serves every installed domain instead of per-source alerting code.

Entries without a domain still drive prompts and the agent's context; they
just can't be watched automatically yet.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DIRECTIONS = frozenset({"above", "below"})


@dataclass(frozen=True)
class WatchEntry:
    metric: str
    threshold: float | None = None
    direction: str | None = None
    unit: str = ""
    note: str = ""
    # Set once the entry is pinned to real data.
    domain: str | None = None
    query: dict[str, Any] | None = None

    @property
    def evaluable(self) -> bool:
        """Whether an alert engine could check this entry unattended."""
        return bool(self.domain and self.query and self.threshold is not None and self.direction in DIRECTIONS)

    def breached(self, value: float | None) -> bool:
        if value is None or not self.evaluable or self.threshold is None:
            return False
        return value < self.threshold if self.direction == "below" else value > self.threshold

    @property
    def threshold_label(self) -> str:
        """The threshold as the user would write it — a whole number keeps no
        decimal tail, so "below 95%" doesn't render as "below 95.0%"."""
        if self.threshold is None:
            return ""
        return f"{self.threshold:g}"

    def phrase(self) -> str:
        if self.threshold is None or not self.direction:
            return self.metric
        return f"{self.metric} (alert {self.direction} {self.threshold_label}{self.unit})"


def parse(declared: dict[str, Any] | None) -> list[WatchEntry]:
    raw = (declared or {}).get("watchlist")
    if not isinstance(raw, list):
        return []
    return [entry for entry in (_entry(item) for item in raw) if entry is not None]


def query_spec(entry: WatchEntry):
    """The entry's query as a ``QuerySpec``, or None when it isn't pinned to
    data (or the spec is malformed — a bad watch rule must not break the
    surface that renders it)."""
    from central_reporting_agent.framework.datasets import QuerySpec, QuerySpecError

    if not entry.query:
        return None
    try:
        return QuerySpec.from_dict(entry.query)
    except QuerySpecError:
        return None


def _entry(raw: Any) -> WatchEntry | None:
    if not isinstance(raw, dict):
        return None
    metric = str(raw.get("metric") or "").strip()
    if not metric:
        return None
    direction = str(raw.get("direction") or "").strip().lower() or None
    return WatchEntry(
        metric=metric,
        threshold=_number(raw.get("threshold")),
        direction=direction if direction in DIRECTIONS else None,
        unit=str(raw.get("unit") or "").strip(),
        note=str(raw.get("note") or "").strip(),
        domain=str(raw["domain"]).strip() if isinstance(raw.get("domain"), str) and raw["domain"].strip() else None,
        query=raw.get("query") if isinstance(raw.get("query"), dict) else None,
    )


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
