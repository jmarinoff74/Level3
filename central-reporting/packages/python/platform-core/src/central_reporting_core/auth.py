"""Microsoft Entra access-token validation for Central Reporting's FastAPI apps.

The frontend follows the same MSAL pattern as TakOS: it acquires a token for
``api://{ENTRA_API_APP_ID}/access_as_user``.  This module is the matching API
resource-server boundary.  It validates signature, issuer, tenant, audience,
expiry and delegated scope before a request can reach reporting or agent code.

Shared in ``platform-core`` so any FastAPI app in this workspace (currently
``apps/agent-orchestrator``, including its Source Bridge route group) uses
the identical Entra validation contract.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import dataclass
from typing import Any

import jwt
from fastapi import Request
from jwt import PyJWKClient
from jwt.exceptions import InvalidTokenError, PyJWKClientConnectionError, PyJWKClientError
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response

from central_reporting_core.secrets import load_secret

LOGGER = logging.getLogger(__name__)

# Kubelet and load-balancer probes carry no bearer token, so both must bypass
# authentication or readiness can never succeed.
PUBLIC_PATHS = {"/api/health", "/api/ready"}

# The owner every request shares when AUTH_MODE=disabled: there is no token, so
# no real principal. Rows written under it are pooled, never per-user.
LOCAL_IDENTITY_USERNAME = "local-dev"
LOCAL_AUTH_MODE = "disabled"
ENTRA_AUTH_MODE = "entra"

# ``ENTRA_TENANT_ID`` / ``ENTRA_API_APP_ID`` may carry either a literal id or the
# name of an AWS Secrets Manager secret holding a JSON blob — the deployed helm
# charts pass the secret name (``IC_ENTRA_AUTH_V2``), the same convention used by
# ``RDS_ASYNC_URI_SECRET_ID`` and by the API gateway's authorizer lambda. These
# are the keys to read out of that blob for each variable.
_ENTRA_SECRET_JSON_KEYS = {
    "ENTRA_TENANT_ID": "AUTH_ENTRA_TENANT_ID",
    "ENTRA_API_APP_ID": "AUTH_ENTRA_CLIENT_ID",
}


@dataclass(frozen=True)
class AuthenticatedIdentity:
    """Trusted user identity derived from a validated Entra access token."""

    subject: str
    username: str
    display_name: str
    tenant_id: str


@dataclass(frozen=True)
class EntraSettings:
    mode: str
    tenant_id: str | None = None
    api_app_id: str | None = None
    required_scope: str = "access_as_user"
    allowed_client_ids: frozenset[str] = frozenset()

    @classmethod
    def from_environment(cls) -> "EntraSettings":
        mode = os.getenv("AUTH_MODE", ENTRA_AUTH_MODE).strip().lower()
        if mode == LOCAL_AUTH_MODE:
            return cls(mode=mode)
        if mode != ENTRA_AUTH_MODE:
            raise RuntimeError("AUTH_MODE must be 'entra' or the explicit local-only value 'disabled'.")

        tenant_id = _resolve_entra_setting("ENTRA_TENANT_ID")
        api_app_id = _resolve_entra_setting("ENTRA_API_APP_ID")
        if not tenant_id or not api_app_id:
            raise RuntimeError(
                "Entra authentication is required. Set ENTRA_TENANT_ID and ENTRA_API_APP_ID, "
                "or use AUTH_MODE=disabled only in an ignored local demo environment."
            )
        if tenant_id.lower() in {"common", "organizations", "consumers"}:
            raise RuntimeError("ENTRA_TENANT_ID must be a concrete Takeda tenant, not a multi-tenant alias.")

        allowed_client_ids = frozenset(
            value.strip() for value in (os.getenv("ENTRA_ALLOWED_CLIENT_IDS") or "").split(",") if value.strip()
        )
        return cls(
            mode=mode,
            tenant_id=tenant_id,
            api_app_id=api_app_id,
            required_scope=(os.getenv("ENTRA_REQUIRED_SCOPE") or "access_as_user").strip(),
            allowed_client_ids=allowed_client_ids,
        )

    @property
    def issuer(self) -> str:
        assert self.tenant_id
        return f"https://login.microsoftonline.com/{self.tenant_id}/v2.0"

    @property
    def jwks_url(self) -> str:
        assert self.tenant_id
        return f"https://login.microsoftonline.com/{self.tenant_id}/discovery/v2.0/keys"

    @property
    def audiences(self) -> list[str]:
        assert self.api_app_id
        app_id = self.api_app_id.removeprefix("api://")
        return [app_id, f"api://{app_id}"]


class EntraTokenValidator:
    def __init__(self, settings: EntraSettings):
        self.settings = settings
        self._jwks = PyJWKClient(settings.jwks_url) if settings.mode == ENTRA_AUTH_MODE else None

    async def authenticate(self, authorization: str | None) -> AuthenticatedIdentity:
        if self.settings.mode == LOCAL_AUTH_MODE:
            return AuthenticatedIdentity(
                subject=LOCAL_IDENTITY_USERNAME,
                username=LOCAL_IDENTITY_USERNAME,
                display_name="Local developer",
                tenant_id="local",
            )

        if not authorization or not authorization.lower().startswith("bearer "):
            raise AuthenticationError("A bearer access token is required.")
        token = authorization[7:].strip()
        if not token:
            raise AuthenticationError("A bearer access token is required.")

        try:
            claims = await asyncio.to_thread(self._decode, token)
        except PyJWKClientConnectionError as error:
            # We could not reach Microsoft's JWKS endpoint, so no token can be
            # verified right now. This is our failure, not the caller's — say so
            # with a 503 instead of implying their token was rejected.
            LOGGER.error("Unable to fetch signing keys from %s", self.settings.jwks_url, exc_info=True)
            raise AuthenticationUnavailableError("Token verification is temporarily unavailable.") from error
        except PyJWKClientError as error:
            # Reached JWKS but found no key matching the token's ``kid`` — the
            # token isn't verifiable against this tenant.
            raise AuthenticationError("The Entra access token is invalid or expired.") from error
        except InvalidTokenError as error:
            raise AuthenticationError("The Entra access token is invalid or expired.") from error

        if claims.get("tid") != self.settings.tenant_id:
            raise AuthenticationError("The access token was not issued by the configured tenant.")
        scopes = set(str(claims.get("scp") or "").split())
        if self.settings.required_scope not in scopes:
            raise AuthenticationError("The access token is missing the required application scope.")
        client_id = str(claims.get("azp") or claims.get("appid") or "")
        if self.settings.allowed_client_ids and client_id not in self.settings.allowed_client_ids:
            raise AuthenticationError("The access token was issued to an unapproved client application.")

        subject = _first_non_empty(claims, "oid", "sub")
        if not subject:
            raise AuthenticationError("The access token does not contain a stable user identity.")
        username = _first_non_empty(claims, "preferred_username", "upn", "email") or subject
        display_name = _first_display_name(claims, "name", "preferred_username", "upn", "email") or username
        return AuthenticatedIdentity(
            subject=subject,
            username=username,
            display_name=display_name,
            tenant_id=self.settings.tenant_id or "",
        )

    def _decode(self, token: str) -> dict[str, Any]:
        assert self._jwks
        signing_key = self._jwks.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            audience=self.settings.audiences,
            issuer=self.settings.issuer,
            leeway=60,
            options={"require": ["exp", "iat", "iss", "aud", "tid"]},
        )
        return dict(claims)


class AuthenticationError(Exception):
    """The caller's token was absent, malformed, expired or otherwise rejected."""


class AuthenticationUnavailableError(Exception):
    """We could not verify the token — an infrastructure failure, not a bad token."""


class EntraAuthenticationMiddleware(BaseHTTPMiddleware):
    """Protect every Central Reporting API route except the liveness probe."""

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        if request.method == "OPTIONS" or request.url.path in PUBLIC_PATHS:
            return await call_next(request)
        try:
            validator: EntraTokenValidator = request.app.state.entra_validator
            request.state.identity = await validator.authenticate(request.headers.get("authorization"))
        except AuthenticationError as error:
            return JSONResponse(
                status_code=401,
                content={"detail": str(error)},
                headers={"WWW-Authenticate": "Bearer"},
            )
        except AuthenticationUnavailableError as error:
            return JSONResponse(status_code=503, content={"detail": str(error)})
        return await call_next(request)


def request_identity(request: Request) -> AuthenticatedIdentity:
    identity = getattr(request.state, "identity", None)
    if not isinstance(identity, AuthenticatedIdentity):
        raise RuntimeError("Authenticated identity was not attached to the request.")
    return identity


def _resolve_entra_setting(env_var: str) -> str:
    """Read an Entra id from the environment, resolving a secret name if needed.

    Accepts a literal id (optionally ``api://``-prefixed) so local ``.env`` files
    keep working unchanged, or the name of an AWS Secrets Manager secret whose
    JSON payload carries the real value — which is what the deployed helm charts
    pass. Raises at startup rather than letting an unresolved value fail every
    request later with an opaque JWKS error.
    """
    raw = (os.getenv(env_var) or "").strip()
    if not raw or _looks_like_object_id(raw.removeprefix("api://")):
        return raw

    json_key = _ENTRA_SECRET_JSON_KEYS[env_var]
    resolved = load_secret(raw, extra_json_keys=(json_key,))
    if not resolved:
        raise RuntimeError(
            f"{env_var}={raw!r} is neither a literal id nor an AWS Secrets Manager secret containing {json_key!r}."
        )
    LOGGER.info("Resolved %s from Secrets Manager secret %r", env_var, raw)
    return resolved.strip()


def _first_non_empty(claims: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = claims.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _first_display_name(claims: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = _first_non_empty(claims, key)
        if value and not _looks_like_object_id(value):
            return value
    return None


def _looks_like_object_id(value: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", value, re.I))
