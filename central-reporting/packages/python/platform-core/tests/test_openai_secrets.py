from __future__ import annotations

import os

import pytest

from central_reporting_core import openai_secrets


@pytest.fixture(autouse=True)
def _reset_cache() -> None:
    openai_secrets.clear_openai_api_key_cache()
    yield
    openai_secrets.clear_openai_api_key_cache()


def test_resolve_prefers_direct_env_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-direct")

    def _fail(*args: object, **kwargs: object) -> str:
        raise AssertionError("Secrets Manager should not be consulted when OPENAI_API_KEY is set")

    monkeypatch.setattr(openai_secrets, "load_secret", _fail)

    assert openai_secrets.resolve_openai_api_key() == "sk-direct"


def test_resolve_falls_back_to_secrets_manager(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY_SECRET_ID", raising=False)

    seen: dict[str, object] = {}

    def _load_secret(secret_id: str, *, extra_json_keys: tuple[str, ...] = ()) -> str:
        seen["secret_id"] = secret_id
        seen["extra_json_keys"] = extra_json_keys
        return "sk-from-secrets-manager"

    monkeypatch.setattr(openai_secrets, "load_secret", _load_secret)

    resolved = openai_secrets.resolve_openai_api_key()

    assert resolved == "sk-from-secrets-manager"
    assert seen["secret_id"] == "OPEN_AI_API_KEY"
    assert "API_KEY" in seen["extra_json_keys"]
    assert os.environ["OPENAI_API_KEY"] == "sk-from-secrets-manager"


def test_resolve_honours_explicit_secret_id_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY_SECRET_ID", "custom-secret")

    seen: dict[str, object] = {}

    def _load_secret(secret_id: str, *, extra_json_keys: tuple[str, ...] = ()) -> str:
        seen["secret_id"] = secret_id
        return "sk-custom"

    monkeypatch.setattr(openai_secrets, "load_secret", _load_secret)

    assert openai_secrets.resolve_openai_api_key() == "sk-custom"
    assert seen["secret_id"] == "custom-secret"


def test_resolve_caches_secrets_manager_result(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY_SECRET_ID", raising=False)

    calls = {"count": 0}

    def _load_secret(secret_id: str, *, extra_json_keys: tuple[str, ...] = ()) -> str:
        calls["count"] += 1
        return "sk-cached"

    monkeypatch.setattr(openai_secrets, "load_secret", _load_secret)

    first = openai_secrets.resolve_openai_api_key()
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)  # simulate no direct env value still
    second = openai_secrets.resolve_openai_api_key()

    assert first == second == "sk-cached"
    assert calls["count"] == 1


def test_resolve_returns_none_when_secret_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY_SECRET_ID", raising=False)
    monkeypatch.setattr(openai_secrets, "load_secret", lambda *args, **kwargs: None)

    assert openai_secrets.resolve_openai_api_key() is None
    assert "OPENAI_API_KEY" not in os.environ
