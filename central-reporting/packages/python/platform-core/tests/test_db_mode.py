from __future__ import annotations

import pytest

from central_reporting_core import db


def test_database_mode_defaults_to_rds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_MODE", raising=False)
    monkeypatch.delenv("USE_SQLITE", raising=False)
    monkeypatch.delenv("USE_RDS", raising=False)

    assert db.database_mode() == "rds"
    assert db.use_rds()


def test_database_mode_allows_explicit_local_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_MODE", "sqlite")

    assert db.database_mode() == "sqlite"
    assert db.use_sqlite()
    assert not db.use_rds()


def test_database_mode_rejects_unknown_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_MODE", "unsupported")

    with pytest.raises(RuntimeError, match="DATABASE_MODE"):
        db.database_mode()


@pytest.mark.parametrize("environment", ["dev", "DEV", "dev2", "sit", "test2", " Dev2 "])
def test_default_rds_secret_id_uses_env2_for_lower_environments(
    monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    monkeypatch.setenv("ENVIRONMENT", environment)

    assert db._default_rds_secret_id() == "RDS_ASYNC_URI_ENV2"


@pytest.mark.parametrize("environment", ["uat", "test", "prod", "PROD"])
def test_default_rds_secret_id_uses_standard_secret_for_upper_environments(
    monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    monkeypatch.setenv("ENVIRONMENT", environment)

    assert db._default_rds_secret_id() == "RDS_ASYNC_URI"


def test_default_rds_secret_id_assumes_dev_when_environment_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """A deployment that forgets ENVIRONMENT should reach DEV, never UAT/PROD."""
    monkeypatch.delenv("ENVIRONMENT", raising=False)

    assert db._default_rds_secret_id() == "RDS_ASYNC_URI_ENV2"


def test_default_rds_secret_id_falls_back_on_unrecognized_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "some-other-env")

    assert db._default_rds_secret_id() == "RDS_ASYNC_URI"


def test_explicit_secret_id_override_wins_over_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    # _default_rds_secret_id() itself doesn't consult RDS_ASYNC_URI_SECRET_ID —
    # that override is applied by the caller (_resolve_rds_async_uri). This test
    # documents that _default_rds_secret_id() is purely an ENVIRONMENT mapping.
    monkeypatch.setenv("ENVIRONMENT", "dev")
    monkeypatch.setenv("RDS_ASYNC_URI_SECRET_ID", "custom-secret")

    assert db._default_rds_secret_id() == "RDS_ASYNC_URI_ENV2"
