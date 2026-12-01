"""Resolve ``OPENAI_API_KEY`` from the environment first, then AWS Secrets Manager.

Mirrors the ``RDS_ASYNC_URI`` fallback in ``central_reporting_core.db``: a
direct ``OPENAI_API_KEY`` value in the environment always wins, so a
workstation ``.env`` that sets it directly keeps working unchanged. Only when
it's blank does this fall back to AWS Secrets Manager, using the
``OPEN_AI_API_KEY`` secret id — the same secret name and shape
(``{"API_KEY": "..."}``) already used by the sibling
``insight-center-dev-ai-agentic-chat`` service, so this reuses the existing
Insight Center estate secret rather than minting a new one.

Call ``resolve_openai_api_key()`` once at process startup — before any
``OpenAI()``/``AsyncOpenAI()`` client is constructed — so the resolved key is
sitting in ``os.environ["OPENAI_API_KEY"]`` by the time the SDK's implicit,
env-based pickup runs. Both the FastAPI agent orchestrator and the MCP
servers are separate processes, so each calls this on its own startup path.
"""

from __future__ import annotations

import logging
import os

from central_reporting_core.secrets import load_secret

LOGGER = logging.getLogger(__name__)

OPENAI_API_KEY_ENV_KEY = "OPENAI_API_KEY"
# The estate-wide secret also used by insight-center-dev-ai-agentic-chat;
# an explicit OPENAI_API_KEY_SECRET_ID always overrides this.
DEFAULT_OPENAI_API_KEY_SECRET_ID = "OPEN_AI_API_KEY"
_SECRET_JSON_KEY_KEYS = ("API_KEY", "api_key")

_cached_api_key: str | None = None


def resolve_openai_api_key() -> str | None:
    """Return the OpenAI API key, populating ``os.environ`` if resolved.

    A direct ``OPENAI_API_KEY`` env var always wins. Otherwise, resolves the
    ``OPENAI_API_KEY_SECRET_ID`` (default ``OPEN_AI_API_KEY``) secret from AWS
    Secrets Manager and writes it into ``os.environ["OPENAI_API_KEY"]`` so
    every downstream ``OpenAI()``/``AsyncOpenAI()`` construction picks it up
    implicitly, unmodified.

    Synchronous/blocking (boto3) — callers in async code (e.g. a FastAPI
    lifespan) should run this via ``asyncio.to_thread``. Never raises; returns
    ``None`` if the key cannot be resolved so callers can decide how strictly
    to fail (today, only the voice/realtime endpoint hard-requires it).
    """
    global _cached_api_key  # noqa: PLW0603

    env_value = (os.getenv(OPENAI_API_KEY_ENV_KEY) or "").strip()
    if env_value:
        return env_value

    if _cached_api_key:
        os.environ[OPENAI_API_KEY_ENV_KEY] = _cached_api_key
        return _cached_api_key

    secret_id = (os.getenv("OPENAI_API_KEY_SECRET_ID") or DEFAULT_OPENAI_API_KEY_SECRET_ID).strip()
    secret_value = load_secret(secret_id, extra_json_keys=_SECRET_JSON_KEY_KEYS)
    if not secret_value:
        LOGGER.warning(
            "OPENAI_API_KEY is not set and could not be resolved from AWS Secrets Manager (secret id %r).",
            secret_id,
        )
        return None

    _cached_api_key = secret_value
    os.environ[OPENAI_API_KEY_ENV_KEY] = secret_value
    return secret_value


def clear_openai_api_key_cache() -> None:
    """Reset the in-process cache — used by tests."""
    global _cached_api_key  # noqa: PLW0603
    _cached_api_key = None
