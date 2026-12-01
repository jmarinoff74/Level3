"""QuerySpec -> the governed fetch the rest of the platform already uses.

The point of these assertions is that the generic canvas kinds inherit the
bridge's validation and audit trail rather than opening a second SQL path.
"""

from __future__ import annotations

import asyncio

import pytest

from central_reporting_agent.bridge import chat_surface
from central_reporting_agent.framework.datasets import QuerySpec, ResultSet
from central_reporting_domain_po_adh import datasets


def _kwargs(raw: dict) -> dict:
    spec = QuerySpec.from_dict(raw)
    schema_name, table = datasets._split_dataset(spec.dataset)
    return datasets._fetch_kwargs(spec, schema_name=schema_name, table=table)


def test_bare_dataset_name_defaults_to_the_po_adh_schema() -> None:
    assert datasets._split_dataset("txn_event_dtl_glbl") == ("po_adh", "txn_event_dtl_glbl")
    assert datasets._split_dataset("other.tbl") == ("other", "tbl")


def test_dimensions_and_measures_become_a_grouped_fetch() -> None:
    kwargs = _kwargs(
        {
            "dataset": "txn_event_dtl_glbl",
            "dimensions": ["event_nm"],
            "measures": [{"column": "event_actual_dt", "agg": "count"}],
        }
    )
    assert kwargs["group_by_columns"] == ["event_nm"]
    assert kwargs["value_exprs"] == [{"alias": "count_event_actual_dt", "expr": "COUNT(event_actual_dt)"}]


def test_measure_labels_win_so_two_measures_stay_distinct() -> None:
    kwargs = _kwargs(
        {
            "dataset": "txn_event_dtl_glbl",
            "dimensions": ["batch_num"],
            "measures": [
                {"column": "a", "agg": "avg", "label": "avg_a"},
                {"column": "b", "agg": "max", "label": "max_b"},
            ],
        }
    )
    assert [expr["alias"] for expr in kwargs["value_exprs"]] == ["avg_a", "max_b"]


def test_dimensions_alone_become_a_plain_column_fetch() -> None:
    kwargs = _kwargs({"dataset": "txn_event_dtl_glbl", "dimensions": ["batch_num", "po_num"]})
    assert kwargs["columns"] == ["batch_num", "po_num"]
    assert "value_exprs" not in kwargs


def test_a_query_with_nothing_to_select_is_rejected() -> None:
    with pytest.raises(chat_surface.BridgeChatSurfaceError):
        _kwargs({"dataset": "txn_event_dtl_glbl"})


def test_equality_and_presence_filters_map_to_the_governed_shapes() -> None:
    kwargs = _kwargs(
        {
            "dataset": "txn_event_dtl_glbl",
            "dimensions": ["batch_num"],
            "filters": [
                {"column": "event_nm", "op": "eq", "value": "material_delivered"},
                {"column": "event_actual_dt", "op": "notnull"},
            ],
        }
    )
    assert kwargs["equals"] == [
        {"column": "event_nm", "value": "material_delivered"},
        {"column": "event_actual_dt", "op": "notnull"},
    ]


def test_an_unsupported_filter_op_is_refused_not_silently_dropped() -> None:
    with pytest.raises(chat_surface.BridgeChatSurfaceError):
        _kwargs(
            {
                "dataset": "txn_event_dtl_glbl",
                "dimensions": ["batch_num"],
                "filters": [{"column": "c", "op": "like", "value": "x%"}],
            }
        )


def test_a_time_window_becomes_the_governed_date_filter() -> None:
    kwargs = _kwargs(
        {
            "dataset": "txn_event_dtl_glbl",
            "dimensions": ["batch_num"],
            "time": {"column": "event_actual_dt", "start": "2026-01-01", "end": "2026-06-30"},
        }
    )
    assert kwargs["date_column"] == "event_actual_dt"
    assert (kwargs["date_start"], kwargs["date_end"]) == ("2026-01-01", "2026-06-30")


def test_time_grain_is_refused_rather_than_silently_ignored() -> None:
    with pytest.raises(chat_surface.BridgeChatSurfaceError):
        _kwargs(
            {
                "dataset": "txn_event_dtl_glbl",
                "dimensions": ["batch_num"],
                "time": {"column": "event_actual_dt", "grain": "month"},
            }
        )


def test_query_goes_through_the_shared_governed_fetch(monkeypatch) -> None:
    seen: dict = {}

    async def fake_fetch(**kwargs):
        seen.update(kwargs)
        return chat_surface.DatasetFetchResult(columns=["batch_num", "n"], rows=[{"batch_num": "B1", "n": 3}])

    monkeypatch.setattr(chat_surface, "run_dataset_fetch_cached", fake_fetch)
    provider = datasets.PoAdherenceDatasets()
    spec = QuerySpec.from_dict(
        {"dataset": "txn_event_dtl_glbl", "dimensions": ["batch_num"], "measures": [{"column": "x", "agg": "count"}]}
    )
    result = asyncio.run(provider.query(spec))

    assert isinstance(result, ResultSet)
    assert result.column_names == ["batch_num", "n"]
    assert result.rows[0]["n"] == 3
    assert result.meta["source"] == "po_adh.txn_event_dtl_glbl"
    assert seen["schema_name"] == "po_adh"


def test_cache_tables_name_the_real_table() -> None:
    provider = datasets.PoAdherenceDatasets()
    spec = QuerySpec.from_dict({"dataset": "txn_event_dtl_glbl", "dimensions": ["batch_num"]})
    assert provider.cache_tables(spec) == ("po_adh.txn_event_dtl_glbl",)
