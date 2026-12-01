"""Shared AWS Secrets Manager resolution for env-configured credentials.

Both the RDS/Postgres connector (``chat_backend/db.py``) and the Databricks
connector (``chat_backend/dbx_connector/connection.py``) follow the same
pattern: read a value directly from the environment first, and only fall back
to AWS Secrets Manager when it's blank. This module holds the one shared
implementation of that fallback so it isn't duplicated per connector.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

LOGGER = logging.getLogger(__name__)

_COMMON_JSON_VALUE_KEYS = ("value", "uri")


def load_secret(secret_id: str, *, extra_json_keys: tuple[str, ...] = ()) -> str | None:
    """Fetch a secret from AWS Secrets Manager and return a plain string value.

    Accepts a plain-string secret, or a JSON object secret from which the
    value is extracted by a handful of common key names (falling back to the
    sole value when the object has exactly one key). Synchronous — callers in
    async code should run this via ``asyncio.to_thread``.
    """
    try:
        import boto3
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError:
        LOGGER.warning("boto3 is not installed; cannot resolve %s from AWS Secrets Manager", secret_id)
        return None

    region = (os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or "").strip()
    try:
        client = boto3.client("secretsmanager", region_name=region) if region else boto3.client("secretsmanager")
        response = client.get_secret_value(SecretId=secret_id)
    except (ClientError, BotoCoreError):
        LOGGER.exception("Unable to fetch secret %s from AWS Secrets Manager", secret_id)
        return None

    raw = response.get("SecretString")
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode()
    if not isinstance(raw, str) or not raw.strip():
        LOGGER.warning("%s secret missing a string value", secret_id)
        return None
    raw = raw.strip()

    if raw.startswith("{") and raw.endswith("}"):
        return _extract_json_value(secret_id, raw, extra_json_keys=extra_json_keys)
    return raw


def load_secret_dict(secret_id: str) -> dict[str, Any] | None:
    """Fetch a secret and return it parsed as a JSON object, or ``None``.

    Used for secrets that carry multiple related fields (e.g. a service
    principal's client id + client secret) rather than one plain value.
    """
    try:
        import boto3
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError:
        LOGGER.warning("boto3 is not installed; cannot resolve %s from AWS Secrets Manager", secret_id)
        return None

    region = (os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or "").strip()
    try:
        client = boto3.client("secretsmanager", region_name=region) if region else boto3.client("secretsmanager")
        response = client.get_secret_value(SecretId=secret_id)
    except (ClientError, BotoCoreError):
        LOGGER.exception("Unable to fetch secret %s from AWS Secrets Manager", secret_id)
        return None

    raw = response.get("SecretString")
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode()
    if not isinstance(raw, str) or not raw.strip():
        LOGGER.warning("%s secret missing a string value", secret_id)
        return None

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        LOGGER.warning("%s secret is not valid JSON", secret_id)
        return None
    return parsed if isinstance(parsed, dict) else None


def _extract_json_value(secret_id: str, raw: str, *, extra_json_keys: tuple[str, ...]) -> str | None:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    if isinstance(parsed, dict):
        keys = (secret_id, secret_id.upper(), secret_id.lower(), *extra_json_keys, *_COMMON_JSON_VALUE_KEYS)
        for key in keys:
            value = parsed.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        if len(parsed) == 1:
            sole = next(iter(parsed.values()))
            if isinstance(sole, str) and sole.strip():
                return sole.strip()
    LOGGER.warning(
        "%s secret is JSON but does not contain a usable value key; ignoring secret payload",
        secret_id,
    )
    return None
