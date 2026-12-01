"""A persona's watchlist in terms an alert engine could evaluate — the
Exception half of the EDA loop, one evaluator for every installed domain."""

from __future__ import annotations

from central_reporting_agent.framework import watchlist


def _declared(*entries):
    return {"watchlist": list(entries)}


def test_entries_parse_from_the_users_own_words() -> None:
    (entry,) = watchlist.parse(
        _declared({"metric": "Deviation Closure Rate", "threshold": 95, "direction": "below", "unit": "%"})
    )
    assert entry.metric == "Deviation Closure Rate"
    assert entry.threshold == 95.0
    assert entry.direction == "below"
    assert entry.phrase() == "Deviation Closure Rate (alert below 95%)"


def test_a_whole_number_threshold_keeps_no_decimal_tail() -> None:
    (entry,) = watchlist.parse(_declared({"metric": "m", "threshold": 95, "direction": "below", "unit": "%"}))
    assert entry.threshold_label == "95"
    (half,) = watchlist.parse(_declared({"metric": "m", "threshold": 95.5, "direction": "below"}))
    assert half.threshold_label == "95.5"


def test_junk_entries_are_dropped_rather_than_breaking_the_surface() -> None:
    assert watchlist.parse(_declared("not a dict", {"threshold": 1}, {"metric": "  "})) == []
    assert watchlist.parse({"watchlist": "nope"}) == []
    assert watchlist.parse(None) == []


def test_an_unknown_direction_is_ignored_not_guessed() -> None:
    (entry,) = watchlist.parse(_declared({"metric": "m", "threshold": 1, "direction": "sideways"}))
    assert entry.direction is None
    assert not entry.evaluable


def test_an_entry_is_only_evaluable_once_pinned_to_data() -> None:
    (unpinned,) = watchlist.parse(_declared({"metric": "m", "threshold": 95, "direction": "below"}))
    assert not unpinned.evaluable

    (pinned,) = watchlist.parse(
        _declared(
            {
                "metric": "m",
                "threshold": 95,
                "direction": "below",
                "domain": "po_adh",
                "query": {"dataset": "txn_event_dtl_glbl", "dimensions": ["batch_num"]},
            }
        )
    )
    assert pinned.evaluable
    spec = watchlist.query_spec(pinned)
    assert spec is not None and spec.dataset == "txn_event_dtl_glbl"


def test_breach_direction_is_respected() -> None:
    (below,) = watchlist.parse(
        _declared({"metric": "m", "threshold": 95, "direction": "below", "domain": "d", "query": {"dataset": "x"}})
    )
    assert below.breached(94.9)
    assert not below.breached(95.0)
    assert not below.breached(None)

    (above,) = watchlist.parse(
        _declared({"metric": "m", "threshold": 5, "direction": "above", "domain": "d", "query": {"dataset": "x"}})
    )
    assert above.breached(5.1)
    assert not above.breached(4.9)


def test_an_unevaluable_entry_never_reports_a_breach() -> None:
    (entry,) = watchlist.parse(_declared({"metric": "m", "threshold": 95, "direction": "below"}))
    assert not entry.breached(0)


def test_a_malformed_pinned_query_yields_no_spec_rather_than_raising() -> None:
    (entry,) = watchlist.parse(
        _declared({"metric": "m", "threshold": 1, "direction": "below", "domain": "d", "query": {"limit": -1}})
    )
    assert watchlist.query_spec(entry) is None
