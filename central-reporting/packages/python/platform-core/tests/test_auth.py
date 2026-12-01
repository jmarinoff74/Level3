"""Unit tests for the fail-closed Central Reporting Entra boundary."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from jwt.exceptions import PyJWKClientConnectionError, PyJWKClientError

from central_reporting_core.auth import (
    EntraAuthenticationMiddleware,
    LOCAL_AUTH_MODE,
    AuthenticationError,
    AuthenticationUnavailableError,
    EntraSettings,
    EntraTokenValidator,
)


def _entra_settings() -> EntraSettings:
    return EntraSettings(mode="entra", tenant_id="tenant-id", api_app_id="api://api-id")


def test_entra_is_the_default_and_requires_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AUTH_MODE", raising=False)
    monkeypatch.delenv("ENTRA_TENANT_ID", raising=False)
    monkeypatch.delenv("ENTRA_API_APP_ID", raising=False)

    with pytest.raises(RuntimeError, match="Entra authentication is required"):
        EntraSettings.from_environment()


def test_disabled_mode_is_explicit_and_uses_only_the_local_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUTH_MODE", LOCAL_AUTH_MODE)
    settings = EntraSettings.from_environment()

    identity = asyncio.run(EntraTokenValidator(settings).authenticate(None))

    assert identity.subject == "local-dev"
    assert identity.tenant_id == "local"


def test_validated_claims_require_the_delegated_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    validator = EntraTokenValidator(_entra_settings())
    monkeypatch.setattr(
        validator,
        "_decode",
        lambda _token: {
            "tid": "tenant-id",
            "oid": "user-object-id",
            "preferred_username": "person@takeda.com",
            "scp": "User.Read",
        },
    )

    with pytest.raises(AuthenticationError, match="required application scope"):
        asyncio.run(validator.authenticate("Bearer a-token"))


def test_validated_claims_produce_a_token_derived_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    validator = EntraTokenValidator(_entra_settings())
    monkeypatch.setattr(
        validator,
        "_decode",
        lambda _token: {
            "tid": "tenant-id",
            "oid": "user-object-id",
            "preferred_username": "person@takeda.com",
            "name": "Takeda Person",
            "scp": "access_as_user User.Read",
        },
    )

    identity = asyncio.run(validator.authenticate("Bearer a-token"))

    assert identity.subject == "user-object-id"
    assert identity.username == "person@takeda.com"


def test_object_id_is_never_used_as_a_display_name(monkeypatch: pytest.MonkeyPatch) -> None:
    validator = EntraTokenValidator(_entra_settings())
    monkeypatch.setattr(
        validator,
        "_decode",
        lambda _token: {
            "tid": "tenant-id",
            "oid": "93bfe1ab-811f-4e03-9d4e-ad68b52c0eb1",
            "name": "93bfe1ab-811f-4e03-9d4e-ad68b52c0eb1",
            "preferred_username": "person@takeda.com",
            "scp": "access_as_user",
        },
    )

    identity = asyncio.run(validator.authenticate("Bearer a-token"))

    assert identity.subject == "93bfe1ab-811f-4e03-9d4e-ad68b52c0eb1"
    assert identity.display_name == "person@takeda.com"


def test_middleware_keeps_only_probe_endpoints_public() -> None:
    app = FastAPI()
    app.state.entra_validator = EntraTokenValidator(_entra_settings())
    app.add_middleware(EntraAuthenticationMiddleware)

    @app.get("/api/health")
    async def health() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/api/summary")
    async def summary() -> dict[str, bool]:
        return {"ok": True}

    async def check() -> tuple[int, int, str | None]:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            health_response = await client.get("/api/health")
            protected_response = await client.get("/api/summary")
        return (
            health_response.status_code,
            protected_response.status_code,
            protected_response.headers.get("www-authenticate"),
        )

    health_status, protected_status, authenticate_header = asyncio.run(check())
    assert health_status == 200
    assert protected_status == 401
    assert authenticate_header == "Bearer"


# ---------------------------------------------------------------------------
# ENTRA_* values may be literal ids or the name of a Secrets Manager secret.
# The deployed helm charts pass the secret name, so the literal-only read this
# module used to do made every authenticated request fail with an opaque JWKS
# error against ``https://login.microsoftonline.com/IC_ENTRA_AUTH_V2/...``.
# ---------------------------------------------------------------------------

_TENANT = "57fdf63b-7e22-45a3-83dc-d37003163aae"
_CLIENT = "2c8aa679-cd2c-4132-b702-4e2912bfe35f"


def _set_entra_env(monkeypatch: pytest.MonkeyPatch, tenant: str, api_app: str) -> None:
    monkeypatch.setenv("AUTH_MODE", "entra")
    monkeypatch.setenv("ENTRA_TENANT_ID", tenant)
    monkeypatch.setenv("ENTRA_API_APP_ID", api_app)
    monkeypatch.delenv("ENTRA_ALLOWED_CLIENT_IDS", raising=False)
    monkeypatch.delenv("ENTRA_REQUIRED_SCOPE", raising=False)


def test_literal_guids_are_used_without_touching_secrets_manager(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_entra_env(monkeypatch, _TENANT, f"api://{_CLIENT}")

    def _fail(*_args: object, **_kwargs: object) -> str:
        raise AssertionError("Secrets Manager must not be called for a literal id")

    monkeypatch.setattr("central_reporting_core.auth.load_secret", _fail)

    settings = EntraSettings.from_environment()

    assert settings.tenant_id == _TENANT
    assert settings.api_app_id == f"api://{_CLIENT}"
    assert settings.jwks_url == f"https://login.microsoftonline.com/{_TENANT}/discovery/v2.0/keys"


def test_secret_names_are_resolved_from_secrets_manager(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_entra_env(monkeypatch, "IC_ENTRA_AUTH_V2", "IC_ENTRA_AUTH_V2")
    blob = {"AUTH_ENTRA_TENANT_ID": _TENANT, "AUTH_ENTRA_CLIENT_ID": _CLIENT}
    calls: list[tuple[str, tuple[str, ...]]] = []

    def _load(secret_id: str, *, extra_json_keys: tuple[str, ...] = ()) -> str | None:
        calls.append((secret_id, extra_json_keys))
        return blob[extra_json_keys[0]]

    monkeypatch.setattr("central_reporting_core.auth.load_secret", _load)

    settings = EntraSettings.from_environment()

    assert settings.tenant_id == _TENANT
    assert settings.api_app_id == _CLIENT
    assert settings.audiences == [_CLIENT, f"api://{_CLIENT}"]
    assert settings.issuer == f"https://login.microsoftonline.com/{_TENANT}/v2.0"
    assert calls == [
        ("IC_ENTRA_AUTH_V2", ("AUTH_ENTRA_TENANT_ID",)),
        ("IC_ENTRA_AUTH_V2", ("AUTH_ENTRA_CLIENT_ID",)),
    ]


def test_an_unresolvable_secret_name_fails_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_entra_env(monkeypatch, "IC_ENTRA_AUTH_V2", "IC_ENTRA_AUTH_V2")
    monkeypatch.setattr("central_reporting_core.auth.load_secret", lambda *a, **k: None)

    with pytest.raises(RuntimeError, match="AUTH_ENTRA_TENANT_ID"):
        EntraSettings.from_environment()


def test_unreachable_jwks_is_reported_as_unavailable_not_as_a_bad_token() -> None:
    validator = EntraTokenValidator(_entra_settings())

    def _decode(_token: str) -> dict[str, object]:
        raise PyJWKClientConnectionError("boom")

    validator._decode = _decode  # type: ignore[method-assign]

    with pytest.raises(AuthenticationUnavailableError, match="temporarily unavailable"):
        asyncio.run(validator.authenticate("Bearer a-token"))


def test_a_missing_signing_key_is_still_a_rejected_token() -> None:
    validator = EntraTokenValidator(_entra_settings())

    def _decode(_token: str) -> dict[str, object]:
        raise PyJWKClientError("no matching kid")

    validator._decode = _decode  # type: ignore[method-assign]

    with pytest.raises(AuthenticationError, match="invalid or expired"):
        asyncio.run(validator.authenticate("Bearer a-token"))


def test_middleware_maps_verification_outage_to_503() -> None:
    app = FastAPI()
    validator = EntraTokenValidator(_entra_settings())

    def _decode(_token: str) -> dict[str, object]:
        raise PyJWKClientConnectionError("boom")

    validator._decode = _decode  # type: ignore[method-assign]
    app.state.entra_validator = validator
    app.add_middleware(EntraAuthenticationMiddleware)

    @app.get("/api/summary")
    async def summary() -> dict[str, bool]:
        return {"ok": True}

    async def check() -> int:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/summary", headers={"Authorization": "Bearer t"})
        return response.status_code

    assert asyncio.run(check()) == 503


def test_readiness_is_public_so_the_kubelet_probe_can_reach_it() -> None:
    from central_reporting_core.auth import PUBLIC_PATHS

    # Probes carry no bearer token; if readiness were protected it would 401
    # and the pod would never join the load balancer.
    assert "/api/ready" in PUBLIC_PATHS
    assert "/api/health" in PUBLIC_PATHS
