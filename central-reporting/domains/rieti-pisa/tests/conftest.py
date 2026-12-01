from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _synthetic_unless_a_test_connects(monkeypatch: pytest.MonkeyPatch) -> None:
    # A loaded .env may configure the DEV warehouse; tests never reach Databricks.
    monkeypatch.delenv("DBX_DEV_SERVER_HOSTNAME", raising=False)
    monkeypatch.delenv("DBX_DEV_HTTP_PATH", raising=False)
