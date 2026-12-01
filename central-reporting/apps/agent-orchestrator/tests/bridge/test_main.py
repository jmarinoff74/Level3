"""FastAPI route tests via ASGI transport (AUTH_MODE=disabled, local-dev
identity) — the background orchestration task is stubbed out so these never
parse a real file or touch the Claude provider.

Builds a minimal standalone app around ``bridge_router`` (the shared Entra
middleware plus the bridge routes) rather than booting the full
agent-orchestrator app, which would also require an OpenAI key, MCP
connections, and RDS access just to test a mapping-resolution route.
"""

from __future__ import annotations

import asyncio

import pytest
from central_reporting_core import db as db_module
from central_reporting_core.auth import EntraAuthenticationMiddleware, EntraSettings, EntraTokenValidator
from central_reporting_core.pg_bridge_connector import AgentSqlResult, introspection, scope
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from central_reporting_agent.bridge import chat_surface, mappings, questions, routes as routes_module, uploads


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATABASE_MODE", "sqlite")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "bridge_main_test.db")
    monkeypatch.setattr(uploads, "UPLOAD_ROOT", tmp_path / "bridge_uploads")


@pytest.fixture(autouse=True)
def _stub_orchestrator(monkeypatch: pytest.MonkeyPatch):
    """The upload/resolve routes fire background asyncio tasks that call the
    real orchestrator; replace it with a no-op so route tests never touch
    PBIX parsing or the Claude provider."""

    async def _noop_start(*, owner_id: str, session_id: str) -> None:
        return None

    async def _noop_resume(*, owner_id: str, session_id: str, field_id: str) -> None:
        return None

    async def _noop_resume_after_answer(*, owner_id: str, session_id: str, question_id: str) -> None:
        return None

    async def _noop_resume_after_note(*, owner_id: str, session_id: str, note_text: str) -> None:
        return None

    async def _noop_resume_after_context_doc(*, owner_id: str, session_id: str, filename: str) -> None:
        return None

    monkeypatch.setattr(routes_module.orchestrator, "start_session", _noop_start)
    monkeypatch.setattr(routes_module.orchestrator, "resume_after_resolution", _noop_resume)
    monkeypatch.setattr(routes_module.orchestrator, "resume_after_answer", _noop_resume_after_answer)
    monkeypatch.setattr(routes_module.orchestrator, "resume_after_note", _noop_resume_after_note)
    monkeypatch.setattr(routes_module.orchestrator, "resume_after_context_doc", _noop_resume_after_context_doc)


def _build_app() -> FastAPI:
    app = FastAPI()
    app.state.entra_validator = EntraTokenValidator(EntraSettings.from_environment())
    app.add_middleware(EntraAuthenticationMiddleware)
    app.include_router(routes_module.router)
    return app


async def _client():
    app = _build_app()
    transport = ASGITransport(app=app)
    return AsyncClient(transport=transport, base_url="http://test"), app


def test_upload_creates_a_session_and_returns_it() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            files = {"file": ("report.pbix", b"fake pbix bytes", "application/octet-stream")}
            response = await client.post("/api/bridge/uploads", files=files)

            assert response.status_code == 200
            body = response.json()
            assert body["status"] == "uploaded"
            assert body["owner_id"] == "local-dev"

    asyncio.run(run())


def test_upload_rejects_unsupported_file_type() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            files = {"file": ("report.xlsx", b"data", "application/octet-stream")}
            response = await client.post("/api/bridge/uploads", files=files)

            assert response.status_code == 400

    asyncio.run(run())


def test_upload_accepts_supplementary_context_documents() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            files = [
                ("file", ("report.pbix", b"fake pbix bytes", "application/octet-stream")),
                ("context_files", ("readme.md", b"# Days Late\n\nactual - expected", "text/markdown")),
            ]
            response = await client.post("/api/bridge/uploads", files=files)

            assert response.status_code == 200
            session_id = response.json()["id"]

            docs_response = await client.get(f"/api/bridge/sessions/{session_id}/context-docs")
            assert docs_response.status_code == 200
            docs = docs_response.json()
            assert len(docs) == 1
            assert docs[0]["original_filename"] == "readme.md"
            assert "actual - expected" in docs[0]["extracted_text"]

    asyncio.run(run())


def test_upload_rejects_an_unsupported_context_document_type() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            files = [
                ("file", ("report.pbix", b"fake pbix bytes", "application/octet-stream")),
                ("context_files", ("data.csv", b"a,b\n1,2", "text/csv")),
            ]
            response = await client.post("/api/bridge/uploads", files=files)

            assert response.status_code == 400

    asyncio.run(run())


def test_context_docs_route_404s_for_unknown_session() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            response = await client.get("/api/bridge/sessions/sess_missing/context-docs")

            assert response.status_code == 404

    asyncio.run(run())


async def _upload_session(client) -> str:
    files = {"file": ("report.pbix", b"fake pbix bytes", "application/octet-stream")}
    response = await client.post("/api/bridge/uploads", files=files)
    return response.json()["id"]


def test_add_note_persists_it_and_returns_it_as_a_context_doc() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            session_id = await _upload_session(client)

            response = await client.post(
                f"/api/bridge/sessions/{session_id}/notes", json={"text": "Days Late = actual minus expected"}
            )

            assert response.status_code == 200
            body = response.json()
            assert body["file_kind"] == "note"
            assert body["extracted_text"] == "Days Late = actual minus expected"
            assert body["original_filename"] == "Note 1"

            docs = (await client.get(f"/api/bridge/sessions/{session_id}/context-docs")).json()
            assert len(docs) == 1
            assert docs[0]["extracted_text"] == "Days Late = actual minus expected"

    asyncio.run(run())


def test_add_note_numbers_multiple_notes_in_order() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            session_id = await _upload_session(client)

            await client.post(f"/api/bridge/sessions/{session_id}/notes", json={"text": "first note"})
            second = await client.post(f"/api/bridge/sessions/{session_id}/notes", json={"text": "second note"})

            assert second.json()["original_filename"] == "Note 2"

    asyncio.run(run())


def test_add_note_rejects_empty_text() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            session_id = await _upload_session(client)

            response = await client.post(f"/api/bridge/sessions/{session_id}/notes", json={"text": "   "})

            assert response.status_code == 400

    asyncio.run(run())


def test_add_note_404s_for_unknown_session() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            response = await client.post("/api/bridge/sessions/sess_missing/notes", json={"text": "hi"})

            assert response.status_code == 404

    asyncio.run(run())


def test_add_context_doc_persists_it_and_returns_it() -> None:
    """Attaching a supplementary document mid-session (not just at upload
    time) — the frontend's paperclip button on NoteComposer."""

    async def run() -> None:
        client, _ = await _client()
        async with client:
            session_id = await _upload_session(client)

            files = {"file": ("notes.txt", b"Days Late = actual minus expected", "text/plain")}
            response = await client.post(f"/api/bridge/sessions/{session_id}/context-docs", files=files)

            assert response.status_code == 200
            body = response.json()
            assert body["file_kind"] == "txt"
            assert body["original_filename"] == "notes.txt"
            assert body["extracted_text"] == "Days Late = actual minus expected"

            docs = (await client.get(f"/api/bridge/sessions/{session_id}/context-docs")).json()
            assert len(docs) == 1
            assert docs[0]["original_filename"] == "notes.txt"

    asyncio.run(run())


def test_add_context_doc_rejects_unsupported_extension() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            session_id = await _upload_session(client)

            files = {"file": ("evil.exe", b"binary", "application/octet-stream")}
            response = await client.post(f"/api/bridge/sessions/{session_id}/context-docs", files=files)

            assert response.status_code == 400

    asyncio.run(run())


def test_add_context_doc_404s_for_unknown_session() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            files = {"file": ("notes.txt", b"hi", "text/plain")}
            response = await client.post("/api/bridge/sessions/sess_missing/context-docs", files=files)

            assert response.status_code == 404

    asyncio.run(run())


def test_get_session_404s_for_unknown_session() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            response = await client.get("/api/bridge/sessions/sess_missing")

            assert response.status_code == 404

    asyncio.run(run())


def test_list_sessions_and_get_session_round_trip() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            files = {"file": ("report.pbix", b"fake pbix bytes", "application/octet-stream")}
            created = (await client.post("/api/bridge/uploads", files=files)).json()

            listed = await client.get("/api/bridge/sessions")
            assert listed.status_code == 200
            assert any(s["id"] == created["id"] for s in listed.json())

            fetched = await client.get(f"/api/bridge/sessions/{created['id']}")
            assert fetched.status_code == 200
            assert fetched.json()["id"] == created["id"]

    asyncio.run(run())


def test_delete_session_removes_it() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            files = {"file": ("report.pbix", b"fake pbix bytes", "application/octet-stream")}
            session = (await client.post("/api/bridge/uploads", files=files)).json()

            delete_response = await client.delete(f"/api/bridge/sessions/{session['id']}")
            assert delete_response.status_code == 200
            assert delete_response.json() == {"ok": True}

            fetched = await client.get(f"/api/bridge/sessions/{session['id']}")
            assert fetched.status_code == 404

    asyncio.run(run())


def test_delete_session_404s_for_unknown_session() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            response = await client.delete("/api/bridge/sessions/sess_missing")

            assert response.status_code == 404

    asyncio.run(run())


def test_resolve_mapping_persists_and_lists_candidates() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            files = {"file": ("report.pbix", b"fake pbix bytes", "application/octet-stream")}
            session = (await client.post("/api/bridge/uploads", files=files)).json()

            await mappings.create_candidates(
                session["id"],
                "my_table",
                dax_expression=None,
                candidates=[{"source_kind": "ambiguous", "schema_name": "lims", "table_name": "sample"}],
            )

            candidates_response = await client.get(f"/api/bridge/sessions/{session['id']}/candidates")
            assert candidates_response.status_code == 200
            assert len(candidates_response.json()) == 1

            resolve_response = await client.post(
                f"/api/bridge/sessions/{session['id']}/mappings/my_table/resolve",
                json={"resolved_schema": "lims", "resolved_table": "sample", "resolved_column": "value"},
            )
            assert resolve_response.status_code == 200
            assert resolve_response.json()["resolved_table"] == "sample"

            unresolved = await mappings.unresolved_field_count(session["id"])
            assert unresolved == 0

    asyncio.run(run())


def test_search_mapping_returns_fuzzy_matches(monkeypatch: pytest.MonkeyPatch) -> None:
    from central_reporting_agent.bridge import fuzzy_search

    async def fake_search(term: str, *, limit: int = 8):
        assert term == "samle tabel"
        return [fuzzy_search.Match(schema_name="lims", table_name="sample", column_name=None, score=0.82)]

    from central_reporting_agent.bridge import chat_session_surface

    monkeypatch.setattr(chat_session_surface.fuzzy_search, "search", fake_search)

    async def run() -> None:
        client, _ = await _client()
        async with client:
            files = {"file": ("report.pbix", b"fake pbix bytes", "application/octet-stream")}
            session = (await client.post("/api/bridge/uploads", files=files)).json()

            response = await client.post(
                f"/api/bridge/sessions/{session['id']}/mappings/my_table/search",
                json={"query": "samle tabel"},
            )

            assert response.status_code == 200
            body = response.json()
            assert body == [{"schema_name": "lims", "table_name": "sample", "column_name": None, "score": 0.82}]

    asyncio.run(run())


def test_list_questions_and_answer_question() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            files = {"file": ("report.pbix", b"fake pbix bytes", "application/octet-stream")}
            session = (await client.post("/api/bridge/uploads", files=files)).json()

            asked = await questions.ask(session["id"], "my_table", "Which schema should I look in?")

            list_response = await client.get(f"/api/bridge/sessions/{session['id']}/questions")
            assert list_response.status_code == 200
            assert len(list_response.json()) == 1
            assert list_response.json()[0]["status"] == "open"

            answer_response = await client.post(
                f"/api/bridge/sessions/{session['id']}/questions/{asked['id']}/answer",
                json={"answer": "the lims schema"},
            )
            assert answer_response.status_code == 200
            assert answer_response.json()["status"] == "answered"
            assert answer_response.json()["answer"] == "the lims schema"

            assert await questions.open_question_count(session["id"]) == 0

    asyncio.run(run())


def test_answer_question_404s_for_unknown_question() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            files = {"file": ("report.pbix", b"fake pbix bytes", "application/octet-stream")}
            session = (await client.post("/api/bridge/uploads", files=files)).json()

            response = await client.post(
                f"/api/bridge/sessions/{session['id']}/questions/q_missing/answer",
                json={"answer": "anything"},
            )

            assert response.status_code == 404

    asyncio.run(run())


def test_resolve_measure_persists_and_never_touches_the_field_mapping() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            files = {"file": ("report.pbix", b"fake pbix bytes", "application/octet-stream")}
            session = (await client.post("/api/bridge/uploads", files=files)).json()

            await mappings.resolve_field(
                session_id=session["id"],
                field_id="On Time",
                resolved_schema="po_adh",
                resolved_table="txn_event_dtl_glbl",
                resolved_column=None,
                confirmed_by="local-dev",
            )

            response = await client.post(
                f"/api/bridge/sessions/{session['id']}/mappings/On Time/measures/Days Late Measure v3/resolve",
                json={"resolved_column": "days_late_power_bi", "sql_expression": "MAX(days_late_power_bi::numeric)"},
            )

            assert response.status_code == 200
            body = response.json()
            assert body["measure_name"] == "Days Late Measure v3"
            assert body["resolved_schema"] == "po_adh"
            assert body["sql_expression"] == "MAX(days_late_power_bi::numeric)"

            # A measure-level confirmation must never touch/duplicate the field's own table mapping.
            field_level = await mappings.list_mappings(session["id"])
            assert len(field_level) == 1
            assert field_level[0]["field_id"] == "On Time"

    asyncio.run(run())


def test_resolve_measure_409s_when_the_field_table_is_not_yet_confirmed() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            files = {"file": ("report.pbix", b"fake pbix bytes", "application/octet-stream")}
            session = (await client.post("/api/bridge/uploads", files=files)).json()

            response = await client.post(
                f"/api/bridge/sessions/{session['id']}/mappings/On Time/measures/Days Late Measure v3/resolve",
                json={"resolved_column": "days_late_power_bi", "sql_expression": "MAX(days_late_power_bi::numeric)"},
            )

            assert response.status_code == 409

    asyncio.run(run())


def test_reject_measure_leaves_it_unconfirmed() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            files = {"file": ("report.pbix", b"fake pbix bytes", "application/octet-stream")}
            session = (await client.post("/api/bridge/uploads", files=files)).json()

            await mappings.resolve_field(
                session_id=session["id"],
                field_id="On Time",
                resolved_schema="po_adh",
                resolved_table="txn_event_dtl_glbl",
                resolved_column=None,
                confirmed_by="local-dev",
            )
            await mappings.create_candidates(
                session["id"],
                "On Time",
                dax_expression=None,
                candidates=[
                    {
                        "source_kind": "postgres_table",
                        "schema_name": "po_adh",
                        "table_name": "txn_event_dtl_glbl",
                        "column_name": "days_late_power_bi",
                    }
                ],
                measure_name="Days Late Measure v3",
            )

            response = await client.post(
                f"/api/bridge/sessions/{session['id']}/mappings/On Time/measures/Days Late Measure v3/reject",
            )

            assert response.status_code == 200
            assert response.json() == {"ok": True}
            assert await mappings.list_measure_mappings(session["id"]) == []
            candidates = await mappings.list_candidates(session["id"])
            assert all(c["status"] == "rejected" for c in candidates if c["measure_name"] == "Days Late Measure v3")

    asyncio.run(run())


def test_ingest_requires_resolved_status() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            files = {"file": ("report.pbix", b"fake pbix bytes", "application/octet-stream")}
            session = (await client.post("/api/bridge/uploads", files=files)).json()

            response = await client.post(f"/api/bridge/sessions/{session['id']}/ingest")

            assert response.status_code == 409

    asyncio.run(run())


# --- POST /api/bridge/dashboards/fetch — the live re-fetch behind ingested
# bridgeTable/bridgeChart/bridgeCard widgets. execute_agent_sql itself needs
# a real Postgres connection (see test_widget_mapper.py's own docstring), so
# the success path stubs it directly; the rejection paths (schema allow-list,
# missing spec, invalid value_expr) run for real and need no DB at all. ---


def test_bridge_dashboard_fetch_rejects_a_disallowed_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "po_adh")
        client, _ = await _client()
        async with client:
            response = await client.post(
                "/api/bridge/dashboards/fetch",
                json={"schema_name": "some_other_team", "table": "secrets", "columns": ["x"]},
            )

            assert response.status_code == 400
            assert "outside the configured allow-list" in response.json()["detail"]

    asyncio.run(run())


def test_bridge_dashboard_fetch_requires_a_query_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "po_adh")
        client, _ = await _client()
        async with client:
            response = await client.post(
                "/api/bridge/dashboards/fetch", json={"schema_name": "po_adh", "table": "txn_po_dtl"}
            )

            assert response.status_code == 400
            assert "one of columns, value_expr" in response.json()["detail"]

    asyncio.run(run())


def test_bridge_dashboard_fetch_rejects_an_invalid_value_expr(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "po_adh")

        async def _fake_describe(_schema: str, _table: str) -> list[introspection.ColumnInfo]:
            return [
                introspection.ColumnInfo(name="days_late", data_type="numeric", is_nullable=True, ordinal_position=0)
            ]

        monkeypatch.setattr(introspection, "describe_table", _fake_describe)
        client, _ = await _client()
        async with client:
            response = await client.post(
                "/api/bridge/dashboards/fetch",
                json={"schema_name": "po_adh", "table": "txn_po_dtl", "value_expr": "days_late"},  # no aggregate at all
            )

            assert response.status_code == 400
            assert "value_expr rejected" in response.json()["detail"]

    asyncio.run(run())


def test_bridge_dashboard_fetch_returns_live_rows_for_a_plain_column_list(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "po_adh")
        captured_sql: list[str] = []

        async def _fake_execute(sql: str, *, session_id: str) -> AgentSqlResult:
            captured_sql.append(sql)
            return AgentSqlResult(ok=True, columns=["brand_nm"], rows=[{"brand_nm": "PANTOPRAZOLE"}], row_count=1)

        monkeypatch.setattr(chat_surface, "execute_agent_sql", _fake_execute)
        client, _ = await _client()
        async with client:
            response = await client.post(
                "/api/bridge/dashboards/fetch",
                json={"schema_name": "po_adh", "table": "txn_po_dtl", "columns": ["brand_nm"], "limit": 50},
            )

            assert response.status_code == 200
            assert response.json() == {"columns": ["brand_nm"], "rows": [{"brand_nm": "PANTOPRAZOLE"}]}
            assert '"po_adh"."txn_po_dtl"' in captured_sql[0]
            assert "brand_nm" in captured_sql[0]
            assert "LIMIT 50" in captured_sql[0]

    asyncio.run(run())


def test_bridge_dashboard_fetch_builds_a_group_by_query_for_a_chart(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "po_adh")

        async def _fake_describe(_schema: str, _table: str) -> list[introspection.ColumnInfo]:
            return [
                introspection.ColumnInfo(name="days_late", data_type="numeric", is_nullable=True, ordinal_position=0)
            ]

        monkeypatch.setattr(introspection, "describe_table", _fake_describe)

        captured_sql: list[str] = []

        async def _fake_execute(sql: str, *, session_id: str) -> AgentSqlResult:
            captured_sql.append(sql)
            return AgentSqlResult(
                ok=True, columns=["brand_nm", "value"], rows=[{"brand_nm": "X", "value": 3.2}], row_count=1
            )

        monkeypatch.setattr(chat_surface, "execute_agent_sql", _fake_execute)
        client, _ = await _client()
        async with client:
            response = await client.post(
                "/api/bridge/dashboards/fetch",
                json={
                    "schema_name": "po_adh",
                    "table": "txn_po_dtl",
                    "group_by": "brand_nm",
                    "value_expr": "AVG(days_late)",
                    "value_alias": "value",
                },
            )

            assert response.status_code == 200
            assert "GROUP BY" in captured_sql[0]
            assert "AVG(days_late)" in captured_sql[0]
            assert "HAVING" in captured_sql[0]

    asyncio.run(run())


def test_bridge_dashboard_fetch_excludes_categories_whose_value_is_entirely_filtered_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real bug: grouping by po_num while the value_expr's own FILTER
    excludes a whole document-type range (stock-transfer-order rows mixed
    into the same table as genuine purchase orders) left those categories in
    the result set with a null value — since they're ordered by the group key
    rather than the value, they could fill an entire LIMIT with blank bars
    before a single real value ever appeared. The HAVING clause must drop
    them from the query itself, not rely on the frontend to skip nulls."""

    async def run() -> None:
        monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "po_adh")

        async def _fake_describe(_schema: str, _table: str) -> list[introspection.ColumnInfo]:
            return [
                introspection.ColumnInfo(name="po_num", data_type="bigint", is_nullable=True, ordinal_position=0),
                introspection.ColumnInfo(
                    name="event_actual_dt", data_type="date", is_nullable=True, ordinal_position=1
                ),
            ]

        monkeypatch.setattr(introspection, "describe_table", _fake_describe)
        captured_sql: list[str] = []

        async def _fake_execute(sql: str, *, session_id: str) -> AgentSqlResult:
            captured_sql.append(sql)
            return AgentSqlResult(ok=True, columns=["po_num", "value"], rows=[], row_count=0)

        monkeypatch.setattr(chat_surface, "execute_agent_sql", _fake_execute)
        client, _ = await _client()
        async with client:
            response = await client.post(
                "/api/bridge/dashboards/fetch",
                json={
                    "schema_name": "po_adh",
                    "table": "txn_event_dtl_glbl",
                    "group_by": "po_num",
                    "value_expr": "MAX(event_actual_dt) FILTER (WHERE po_num > 1000000000)",
                    "value_alias": "value",
                },
            )

            assert response.status_code == 200
            assert "HAVING" in captured_sql[0]
            assert captured_sql[0].index("HAVING") < captured_sql[0].index("ORDER BY")

    asyncio.run(run())


# --- date_column/date_start/date_end — the dashboard's global date-range
# filter (see FiltersBar), scoped to whichever real column one widget names
# as its own date_column. ---


def test_bridge_dashboard_fetch_applies_a_date_range_to_a_plain_column_fetch(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "po_adh")

        async def _fake_describe(_schema: str, _table: str) -> list[introspection.ColumnInfo]:
            return [
                introspection.ColumnInfo(name="brand_nm", data_type="text", is_nullable=True, ordinal_position=0),
                introspection.ColumnInfo(
                    name="event_actual_dt", data_type="date", is_nullable=True, ordinal_position=1
                ),
            ]

        monkeypatch.setattr(introspection, "describe_table", _fake_describe)
        captured_sql: list[str] = []

        async def _fake_execute(sql: str, *, session_id: str) -> AgentSqlResult:
            captured_sql.append(sql)
            return AgentSqlResult(ok=True, columns=["brand_nm"], rows=[], row_count=0)

        monkeypatch.setattr(chat_surface, "execute_agent_sql", _fake_execute)
        client, _ = await _client()
        async with client:
            response = await client.post(
                "/api/bridge/dashboards/fetch",
                json={
                    "schema_name": "po_adh",
                    "table": "txn_po_dtl",
                    "columns": ["brand_nm"],
                    "date_column": "event_actual_dt",
                    "date_start": "2026-01-01",
                    "date_end": "2026-06-30",
                },
            )

            assert response.status_code == 200
            # Qualified with OUTER_ROW_ALIAS (_bridge_row) — required so this
            # reference stays unambiguous once a lookup_value(...) join adds
            # its own same-named column to the FROM clause elsewhere in this
            # route; harmless here where there's no join at all.
            assert (
                "WHERE _bridge_row.\"event_actual_dt\" >= '2026-01-01'::date "
                "AND _bridge_row.\"event_actual_dt\" <= '2026-06-30'::date"
            ) in captured_sql[0]

    asyncio.run(run())


def test_bridge_dashboard_fetch_rejects_a_date_column_that_does_not_exist(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "po_adh")

        async def _fake_describe(_schema: str, _table: str) -> list[introspection.ColumnInfo]:
            return [introspection.ColumnInfo(name="brand_nm", data_type="text", is_nullable=True, ordinal_position=0)]

        monkeypatch.setattr(introspection, "describe_table", _fake_describe)
        client, _ = await _client()
        async with client:
            response = await client.post(
                "/api/bridge/dashboards/fetch",
                json={
                    "schema_name": "po_adh",
                    "table": "txn_po_dtl",
                    "columns": ["brand_nm"],
                    "date_column": "not_a_real_column",
                    "date_start": "2026-01-01",
                },
            )

            assert response.status_code == 400
            assert "is not a real column" in response.json()["detail"]

    asyncio.run(run())


def test_bridge_dashboard_fetch_rejects_a_malformed_date_value(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "po_adh")

        async def _fake_describe(_schema: str, _table: str) -> list[introspection.ColumnInfo]:
            return [
                introspection.ColumnInfo(name="event_actual_dt", data_type="date", is_nullable=True, ordinal_position=0)
            ]

        monkeypatch.setattr(introspection, "describe_table", _fake_describe)
        client, _ = await _client()
        async with client:
            response = await client.post(
                "/api/bridge/dashboards/fetch",
                json={
                    "schema_name": "po_adh",
                    "table": "txn_po_dtl",
                    "columns": ["event_actual_dt"],
                    "date_column": "event_actual_dt",
                    "date_start": "2026-01-01'; DROP TABLE foo; --",
                },
            )

            assert response.status_code == 400
            assert "must be a yyyy-mm-dd date" in response.json()["detail"]

    asyncio.run(run())


def test_bridge_dashboard_fetch_applies_only_a_start_date_when_end_is_omitted(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "po_adh")

        async def _fake_describe(_schema: str, _table: str) -> list[introspection.ColumnInfo]:
            return [
                introspection.ColumnInfo(name="event_actual_dt", data_type="date", is_nullable=True, ordinal_position=0)
            ]

        monkeypatch.setattr(introspection, "describe_table", _fake_describe)
        captured_sql: list[str] = []

        async def _fake_execute(sql: str, *, session_id: str) -> AgentSqlResult:
            captured_sql.append(sql)
            return AgentSqlResult(ok=True, columns=["event_actual_dt"], rows=[], row_count=0)

        monkeypatch.setattr(chat_surface, "execute_agent_sql", _fake_execute)
        client, _ = await _client()
        async with client:
            response = await client.post(
                "/api/bridge/dashboards/fetch",
                json={
                    "schema_name": "po_adh",
                    "table": "txn_po_dtl",
                    "columns": ["event_actual_dt"],
                    "date_column": "event_actual_dt",
                    "date_start": "2026-01-01",
                },
            )

            assert response.status_code == 200
            assert "event_actual_dt\" >= '2026-01-01'::date" in captured_sql[0]
            assert "<=" not in captured_sql[0]

    asyncio.run(run())


def test_bridge_dashboard_fetch_with_no_date_column_skips_describe_table(monkeypatch: pytest.MonkeyPatch) -> None:
    """The common case (no date filter configured on this widget) must not
    pay for a describe_table round-trip it doesn't need — matches the
    pre-existing plain-columns-fetch behavior."""

    async def run() -> None:
        monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "po_adh")

        async def _unexpected_describe(_schema: str, _table: str) -> list[introspection.ColumnInfo]:
            raise AssertionError("describe_table should not be called when no date_column/value_expr is set")

        monkeypatch.setattr(introspection, "describe_table", _unexpected_describe)

        async def _fake_execute(sql: str, *, session_id: str) -> AgentSqlResult:
            return AgentSqlResult(ok=True, columns=["brand_nm"], rows=[], row_count=0)

        monkeypatch.setattr(chat_surface, "execute_agent_sql", _fake_execute)
        client, _ = await _client()
        async with client:
            response = await client.post(
                "/api/bridge/dashboards/fetch",
                json={"schema_name": "po_adh", "table": "txn_po_dtl", "columns": ["brand_nm"]},
            )

            assert response.status_code == 200

    asyncio.run(run())


# --- GET /api/bridge/dashboards/describe — real columns for PropertiesPanel's
# date_column picker. ---


def test_bridge_dashboard_describe_returns_real_columns(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "po_adh")

        async def _fake_describe(_schema: str, _table: str) -> list[introspection.ColumnInfo]:
            return [
                introspection.ColumnInfo(name="brand_nm", data_type="text", is_nullable=True, ordinal_position=0),
                introspection.ColumnInfo(
                    name="event_actual_dt", data_type="date", is_nullable=True, ordinal_position=1
                ),
            ]

        monkeypatch.setattr(introspection, "describe_table", _fake_describe)
        client, _ = await _client()
        async with client:
            response = await client.get(
                "/api/bridge/dashboards/describe",
                params={"schema_name": "po_adh", "table": "txn_po_dtl"},
            )

            assert response.status_code == 200
            assert response.json() == {
                "columns": [
                    {"name": "brand_nm", "data_type": "text"},
                    {"name": "event_actual_dt", "data_type": "date"},
                ]
            }

    asyncio.run(run())


def test_bridge_dashboard_describe_rejects_a_disallowed_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "po_adh")
        client, _ = await _client()
        async with client:
            response = await client.get(
                "/api/bridge/dashboards/describe",
                params={"schema_name": "some_other_team", "table": "secrets"},
            )

            assert response.status_code == 400
            assert "outside the configured allow-list" in response.json()["detail"]

    asyncio.run(run())


def test_filter_candidates_returns_live_seeded_chips_for_po_adh(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        async def _fake_candidates() -> list[dict]:
            return [
                {
                    "id": "cf_brand",
                    "label": "Brand",
                    "column": "batch_num",
                    "via": {
                        "schema": "po_adh",
                        "table": "ref_batch_dtl_glbl",
                        "key": "batch_num",
                        "target": "glbl_brand_nm",
                    },
                    "options": ["IXAZOMIB"],
                    "seeded": True,
                },
            ]

        monkeypatch.setattr(routes_module.orchestrator, "po_adherence_filter_candidates", _fake_candidates)
        client, _ = await _client()
        async with client:
            response = await client.get(
                "/api/bridge/dashboards/filter-candidates",
                params={"schema_name": "po_adh"},
            )

            assert response.status_code == 200
            payload = response.json()
            assert payload["filters"][0]["label"] == "Brand"
            assert payload["filters"][0]["seeded"] is True

    asyncio.run(run())


def test_dependent_filter_options_accepts_context_and_preserves_empty_facets(monkeypatch) -> None:
    async def run():
        received = {}

        async def options(**kwargs):
            received.update(kwargs)
            return {
                "cf_brand": ["MARIBAVIR"],
                "cf_stage": ["S"],
                "cf_plant": [],
                "cf_plant_id": [],
                "cf_status": ["Complete"],
            }

        monkeypatch.setattr(routes_module.filter_options, "get_options", options)
        client, _ = await _client()
        async with client:
            response = await client.post(
                "/api/bridge/dashboards/filter-options",
                json={
                    "schema_name": "po_adh",
                    "family": "ud",
                    "brand": "MARIBAVIR",
                    "date_start": "2026-01-01",
                },
            )
            assert response.status_code == 200
            assert response.json()["cache_ttl_seconds"] == 21600
            chips = {chip["id"]: chip for chip in response.json()["filters"]}
            assert chips["cf_plant"]["options"] == []  # zero matches must not remove the control
            assert chips["cf_status"]["presence"] == {"Pending": "null", "Complete": "notnull"}
            assert received["selections"] == {"brand": "MARIBAVIR"}
            assert received["family"] == "ud"
            assert received["dates"].date_start == "2026-01-01"
            assert received["owner"]
            for bad in (
                {"schema_name": "private"},
                {"table": "secret"},
                {"family": "other"},
                {"date_start": "invalid"},
                {"date_start": "2026-02-01", "date_end": "2026-01-01"},
            ):
                response = await client.post("/api/bridge/dashboards/filter-options", json=bad)
                assert response.status_code == 422

    asyncio.run(run())


def test_dashboard_read_deadline_returns_an_actionable_504(monkeypatch) -> None:
    real_wait_for = asyncio.wait_for
    cancelled = []

    async def short_deadline(operation, timeout):
        assert timeout == 35
        return await real_wait_for(operation, timeout=0.01)

    async def stalled_options(**kwargs):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.append(True)

    async def run():
        monkeypatch.setattr(routes_module.asyncio, "wait_for", short_deadline)
        monkeypatch.setattr(routes_module.filter_options, "get_options", stalled_options)
        client, _ = await _client()
        async with client:
            response = await client.post("/api/bridge/dashboards/filter-options", json={"schema_name": "po_adh"})
            assert response.status_code == 504
            assert "Please retry" in response.json()["detail"]
            assert cancelled == [True]

    asyncio.run(run())


def test_filter_candidates_is_empty_for_an_unknown_schema() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            response = await client.get(
                "/api/bridge/dashboards/filter-candidates",
                params={"schema_name": "some_other_domain"},
            )

            assert response.status_code == 200
            assert response.json() == {"filters": []}

    asyncio.run(run())


def test_bridge_dashboard_fetch_applies_a_presence_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    """The adherence Status chip (Pending/Complete) sends op null/notnull on
    event_actual_dt instead of an equality value — the WHERE must be a
    NULL-ness check, not a literal comparison."""

    async def run() -> None:
        monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "po_adh")
        captured_sql: list[str] = []

        async def _fake_execute(sql: str, *, session_id: str) -> AgentSqlResult:
            captured_sql.append(sql)
            return AgentSqlResult(ok=True, columns=["batch_num"], rows=[], row_count=0)

        async def _fake_describe(_schema: str, _table: str) -> list[introspection.ColumnInfo]:
            return [
                introspection.ColumnInfo(name="batch_num", data_type="text", is_nullable=True, ordinal_position=0),
                introspection.ColumnInfo(
                    name="event_actual_dt", data_type="date", is_nullable=True, ordinal_position=1
                ),
            ]

        monkeypatch.setattr(chat_surface, "execute_agent_sql", _fake_execute)
        monkeypatch.setattr(introspection, "describe_table", _fake_describe)
        client, _ = await _client()
        async with client:
            response = await client.post(
                "/api/bridge/dashboards/fetch",
                json={
                    "schema_name": "po_adh",
                    "table": "txn_event_dtl_glbl",
                    "columns": ["batch_num"],
                    "equals": [{"column": "event_actual_dt", "op": "null"}],
                },
            )
            assert response.status_code == 200
            assert '"event_actual_dt" IS NULL' in captured_sql[0]

            response = await client.post(
                "/api/bridge/dashboards/fetch",
                json={
                    "schema_name": "po_adh",
                    "table": "txn_event_dtl_glbl",
                    "columns": ["batch_num"],
                    "equals": [{"column": "event_actual_dt", "op": "notnull"}],
                },
            )
            assert response.status_code == 200
            assert '"event_actual_dt" IS NOT NULL' in captured_sql[1]

    asyncio.run(run())


def test_bridge_dashboard_fetch_rejects_an_unknown_presence_op(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        monkeypatch.setenv(scope.ALLOWED_SCHEMAS_ENV_KEY, "po_adh")

        async def _fake_describe(_schema: str, _table: str) -> list[introspection.ColumnInfo]:
            return [
                introspection.ColumnInfo(name="event_actual_dt", data_type="date", is_nullable=True, ordinal_position=0)
            ]

        monkeypatch.setattr(introspection, "describe_table", _fake_describe)
        client, _ = await _client()
        async with client:
            response = await client.post(
                "/api/bridge/dashboards/fetch",
                json={
                    "schema_name": "po_adh",
                    "table": "txn_event_dtl_glbl",
                    "columns": ["event_actual_dt"],
                    "equals": [{"column": "event_actual_dt", "op": "like"}],
                },
            )
            assert response.status_code == 400
            assert "must be 'null' or 'notnull'" in response.json()["detail"]

    asyncio.run(run())


def test_po_adherence_filter_candidates_status_chip_is_derived_presence(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Status chip must be the report's own Pending/Complete (delivery /
    usage decision made), mapped to NULL-ness on event_actual_dt — never the
    urgent/priority workflow statuses from batch_stat_desc."""

    async def run() -> None:
        from central_reporting_agent.bridge import orchestrator as orchestrator_module

        async def _fake_entity_lookup() -> dict:
            return {
                "brands": [{"value": "IXAZOMIB"}],
                "plants": [{"value": "Bray", "attribute": "1501"}],
                "stages": [{"value": "DP"}],
                "batch_statuses": [{"value": "urgent"}, {"value": "in_progress"}],
            }

        monkeypatch.setattr(orchestrator_module.po_adherence_tools, "entity_lookup", _fake_entity_lookup)
        chips = await orchestrator_module.po_adherence_filter_candidates()

        assert chips is not None
        status_chips = [c for c in chips if c["id"] == "cf_status"]
        assert len(status_chips) == 1
        status = status_chips[0]
        assert status["label"] == "Status"
        assert status["options"] == ["Pending", "Complete"]
        assert status["presence"] == {"Pending": "null", "Complete": "notnull"}
        assert status["column"] == "event_actual_dt"
        # The workflow statuses must not leak into any chip's options.
        assert all("urgent" not in c.get("options", []) for c in chips)

    asyncio.run(run())


def test_pack_fetch_passes_the_days_late_basis_and_tolerance_through(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        from central_reporting_agent.bridge.canvas import adherence_packs

        captured: list[tuple[str, str, int, list | None]] = []

        async def _fake_run_pack_cached(
            pack_id: str,
            *,
            basis: str = "orig",
            tolerance: int = 0,
            filters: list | None = None,
            months_back: int | None = None,
        ) -> dict:
            captured.append((pack_id, basis, tolerance, filters))
            return {"columns": ["value"], "rows": [{"value": 1}]}

        monkeypatch.setattr(adherence_packs, "run_pack_cached", _fake_run_pack_cached)
        client, _ = await _client()
        async with client:
            response = await client.post(
                "/api/bridge/dashboards/pack-fetch",
                json={
                    "pack": "md_avg_days_late_card",
                    "basis": "upd",
                    "tolerance": 15,
                    "filters": [{"column": "batch_num", "value": "13049195"}],
                },
            )
            assert response.status_code == 200
            pack_id, basis, tolerance, filters = captured[0]
            assert (pack_id, basis, tolerance) == ("md_avg_days_late_card", "upd", 15)
            assert filters and filters[0]["column"] == "batch_num" and filters[0]["value"] == "13049195"

            response = await client.post(
                "/api/bridge/dashboards/pack-fetch",
                json={"pack": "md_avg_days_late_card"},
            )
            assert response.status_code == 200
            assert captured[-1] == ("md_avg_days_late_card", "orig", 0, None)

            response = await client.post(
                "/api/bridge/dashboards/pack-fetch",
                json={"pack": "md_avg_days_late_card", "date_start": "2026-01-01", "date_end": "2026-03-31"},
            )
            assert response.status_code == 200
            date_filters = captured[-1][3]
            assert isinstance(date_filters, adherence_packs.PackFilters)
            assert date_filters.date_start == "2026-01-01"
            assert date_filters.date_end == "2026-03-31"

    asyncio.run(run())


def test_pack_fetch_rejects_an_out_of_range_tolerance() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            for bad in (-1, 31):
                response = await client.post(
                    "/api/bridge/dashboards/pack-fetch",
                    json={"pack": "md_on_time_pct_card", "tolerance": bad},
                )
                assert response.status_code == 422

    asyncio.run(run())


def test_pack_fetch_rejects_an_unknown_basis() -> None:
    async def run() -> None:
        client, _ = await _client()
        async with client:
            response = await client.post(
                "/api/bridge/dashboards/pack-fetch",
                json={"pack": "md_avg_days_late_card", "basis": "whenever"},
            )
            assert response.status_code == 404
            assert "basis" in response.json()["detail"]

    asyncio.run(run())
