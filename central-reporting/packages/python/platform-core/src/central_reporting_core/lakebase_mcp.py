"""Client for the Databricks MCP (the ``lakebase-mcp-server`` Databricks App).

Every read of L3 goes through this App; nothing here talks to a SQL warehouse
or the EDB gateway. Same connection as the Central Reporting orchestrator's
``lakebase`` server (``mcp/service_auth.py`` and ``mcp/servers.py`` there):

- The App does not accept the user's Entra token. A Databricks OAuth
  client-credentials (M2M) token for the service principal is sent instead,
  cached until a minute before it expires and renewed once on a 401.
- The client id and secret come from AWS Secrets Manager (any keys ending in
  ``client_id`` / ``client_secret``), read at first use and never logged.
- The caller is named for audit only, in ``X-Employee-Id``.
- One streamable-HTTP MCP session is kept open and shared by concurrent tool
  calls; opening one costs about a second.

Configuration (``.env``; DEV values are in ``.env.example``):

  LAKEBASE_MCP_URL          the App's ``/mcp`` URL (``*.databricksapps.com``)
  LAKEBASE_OAUTH_TOKEN_URL  the workspace OIDC token endpoint
  LAKEBASE_SECRET_ID        Secrets Manager id of the service principal credential
  LAKEBASE_SECRET_REGION    its region (default ``AWS_REGION``, then us-east-1)
  LAKEBASE_AWS_PROFILE      optional AWS profile for that read (local runs)
  LAKEBASE_SCOPE            OAuth scope (default ``all-apis``)

When ``ENV`` is DEV (as the DEV pod sets it), the App URL, token endpoint and
secret id default to the DEV values in ``_DEV_DEFAULTS``, so the pod needs no
extra settings. Without ``ENV`` (tests, CI) the client stays off.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

LOGGER = logging.getLogger(__name__)

_ALLOWED_HOST_SUFFIXES = (".databricksapps.com", ".cloud.databricks.com")
_RENEW_BEFORE_SECONDS = 60
_CALL_TIMEOUT_SECONDS = 45
_DEV_ENVIRONMENTS = {"dev", "dev2"}
_DEV_DEFAULTS = {
    "LAKEBASE_MCP_URL": "https://central-reporting-mcp-55286904982300.aws.databricksapps.com/mcp",
    "LAKEBASE_OAUTH_TOKEN_URL": "https://onetakeda-usdev-gmsgq.cloud.databricks.com/oidc/v1/token",
    "LAKEBASE_SECRET_ID": "APMS-93479/DEV/PredictiveInsightCenter/edb-service-principal-credential",
}


def _setting(name: str) -> str:
    """An explicit env var wins; in DEV a missing one falls back to the DEV default."""
    value = (os.getenv(name) or "").strip()
    if value:
        return value
    if (os.getenv("ENV") or "").strip().lower() in _DEV_ENVIRONMENTS:
        return _DEV_DEFAULTS.get(name, "")
    return ""


class LakebaseError(RuntimeError):
    """The Databricks MCP could not be reached or refused the call."""


@dataclass(frozen=True)
class LakebaseSettings:
    url: str
    token_url: str
    secret_id: str
    secret_region: str
    aws_profile: str | None
    scope: str

    @classmethod
    def from_env(cls) -> LakebaseSettings | None:
        url = _setting("LAKEBASE_MCP_URL")
        token_url = _setting("LAKEBASE_OAUTH_TOKEN_URL")
        secret_id = _setting("LAKEBASE_SECRET_ID")
        if not (url and token_url and secret_id):
            return None
        for value in (url, token_url):
            host = urlparse(value).hostname or ""
            if urlparse(value).scheme != "https" or not host.endswith(_ALLOWED_HOST_SUFFIXES):
                raise LakebaseError(f"refusing a Databricks MCP endpoint outside Databricks: {host or value!r}")
        return cls(
            url=url,
            token_url=token_url,
            secret_id=secret_id,
            secret_region=(os.getenv("LAKEBASE_SECRET_REGION") or os.getenv("AWS_REGION") or "us-east-1").strip(),
            aws_profile=(os.getenv("LAKEBASE_AWS_PROFILE") or "").strip() or None,
            scope=(os.getenv("LAKEBASE_SCOPE") or "all-apis").strip(),
        )


def _credentials(settings: LakebaseSettings) -> tuple[str, str]:
    import boto3

    session = boto3.Session(profile_name=settings.aws_profile, region_name=settings.secret_region)
    raw = session.client("secretsmanager").get_secret_value(SecretId=settings.secret_id)["SecretString"]
    data = json.loads(raw)
    client_id = next((v for k, v in data.items() if k.lower().endswith("client_id")), None)
    client_secret = next((v for k, v in data.items() if k.lower().endswith("client_secret")), None)
    if not client_id or not client_secret:
        raise LakebaseError("the service principal secret has no client_id / client_secret")
    return str(client_id), str(client_secret)


class _TokenCache:
    def __init__(self, settings: LakebaseSettings) -> None:
        self._settings = settings
        self._credentials: tuple[str, str] | None = None
        self._token: str | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    async def get(self, *, renew: bool = False) -> str:
        async with self._lock:
            if renew or not self._token or time.monotonic() >= self._expires_at:
                if self._credentials is None:
                    self._credentials = await asyncio.to_thread(_credentials, self._settings)
                client_id, client_secret = self._credentials
                async with httpx.AsyncClient(timeout=20) as client:
                    response = await client.post(
                        self._settings.token_url,
                        auth=(client_id, client_secret),
                        data={"grant_type": "client_credentials", "scope": self._settings.scope},
                    )
                if response.status_code != 200:
                    raise LakebaseError(f"the Databricks token endpoint returned {response.status_code}")
                body = response.json()
                self._token = str(body["access_token"])
                self._expires_at = time.monotonic() + float(body.get("expires_in", 3600)) - _RENEW_BEFORE_SECONDS
            return self._token


class LakebaseClient:
    """Shared tool calls over one long-lived MCP session (per event loop)."""

    def __init__(self, settings: LakebaseSettings, *, caller: str = "central-reporting-poc") -> None:
        self.settings = settings
        self._tokens = _TokenCache(settings)
        self._caller = caller
        self._session: Any = None
        self._runner: asyncio.Task[None] | None = None
        self._ready: asyncio.Future[Any] | None = None
        self._stop: asyncio.Event | None = None
        self._open_lock = asyncio.Lock()

    async def _run(self, token: str) -> None:
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        assert self._ready is not None and self._stop is not None
        headers = {"Authorization": f"Bearer {token}", "X-Employee-Id": self._caller}
        try:
            async with streamablehttp_client(self.settings.url, headers=headers) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    self._ready.set_result(session)
                    await self._stop.wait()
        except BaseException as error:  # surfaced to the waiting caller, then the session resets
            if not self._ready.done():
                self._ready.set_exception(LakebaseError(f"could not open the Databricks MCP session: {error}"))
            LOGGER.info("Databricks MCP session closed: %s", type(error).__name__)
        finally:
            self._session = None

    async def _open(self, *, renew: bool = False) -> Any:
        async with self._open_lock:
            if self._session is not None and not renew:
                return self._session
            await self.close()
            loop = asyncio.get_running_loop()
            self._ready, self._stop = loop.create_future(), asyncio.Event()
            self._runner = loop.create_task(self._run(await self._tokens.get(renew=renew)))
            self._session = await self._ready
            return self._session

    async def close(self) -> None:
        if self._stop is not None:
            self._stop.set()
        if self._runner is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._runner, timeout=5)
        self._session = self._runner = self._stop = None

    async def call(self, tool: str, arguments: Mapping[str, Any]) -> Any:
        """Call one tool and return its structured result; retries once on a dropped or expired session."""
        for attempt in (1, 2):
            session = await self._open(renew=attempt == 2)
            try:
                result = await asyncio.wait_for(session.call_tool(tool, dict(arguments)), _CALL_TIMEOUT_SECONDS)
            except (TimeoutError, LakebaseError):
                raise
            except Exception as error:  # one reconnect covers an expired token or a dropped stream
                if attempt == 2:
                    raise LakebaseError(f"{tool} failed: {error}") from error
                LOGGER.info("Databricks MCP call %s failed (%s); reconnecting", tool, type(error).__name__)
                continue
            if result.isError:
                text = " ".join(getattr(block, "text", "") for block in result.content)
                raise LakebaseError(f"{tool}: {text.strip() or 'the tool returned an error'}")
            if result.structuredContent is not None:
                return result.structuredContent
            text = "".join(getattr(block, "text", "") for block in result.content)
            return json.loads(text) if text else None
        raise LakebaseError(f"{tool} failed")


_CLIENT: LakebaseClient | None = None


def client() -> LakebaseClient | None:
    """The process client, or None when the Databricks MCP is not configured."""
    global _CLIENT
    if _CLIENT is None:
        settings = LakebaseSettings.from_env()
        if settings is None:
            return None
        _CLIENT = LakebaseClient(settings)
    return _CLIENT
