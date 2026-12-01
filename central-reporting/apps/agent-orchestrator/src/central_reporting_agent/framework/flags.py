"""Runtime kill switches for data domains.

``config/domains.json`` decides which domains a deployment ships. ConfigCat,
when an SDK key is present, can flip that decision live — no redeploy, no pod
restart. The SDK is entirely optional: with ``CONFIGCAT_SDK_KEY`` unset nothing
is imported or constructed and the config value stands.

Precedence, highest first:

1. the ConfigCat value, when a client is configured and the evaluation succeeds
2. the domain's ``enabled`` field (packaged default or ``config/domains.json``)
3. ``True`` — fail open, so a flag outage never dark-launches the platform

Step 2 matters: an unreachable or misconfigured ConfigCat must fall back to
what the deployment asked for, not to a hardcoded per-flag default.

Flag keys follow the platform convention ``is<App>Enabled`` in camelCase,
derived from the domain's app label (``MetriqHub`` -> ``isMetriqHubEnabled``,
``Order Adherence`` -> ``isOrderAdherenceEnabled``). A domain that wants to pin
its key regardless of its label sets ``DataDomain.flag_key``.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from central_reporting_agent.framework.domain import DataDomain

LOGGER = logging.getLogger(__name__)

SDK_KEY_ENV = "CONFIGCAT_SDK_KEY"
POLL_INTERVAL_ENV = "CONFIGCAT_POLL_INTERVAL_SECONDS"
DEFAULT_POLL_INTERVAL_SECONDS = 60

# Written under ``_lock`` and read without it: a plain attribute read is atomic,
# and the request path must not contend with the SDK's polling thread.
_client: Any | None = None
_lock = threading.Lock()
# Flag keys already warned about, so a deliberately absent key logs once rather
# than on every cache miss. Reset when the key next evaluates cleanly.
_warned: set[str] = set()


def is_configured() -> bool:
    return _client is not None


def poll_interval_seconds() -> int:
    raw = (os.getenv(POLL_INTERVAL_ENV) or "").strip()
    try:
        return max(1, int(raw)) if raw else DEFAULT_POLL_INTERVAL_SECONDS
    except ValueError:
        LOGGER.warning("%s=%r is not an integer; using %ds", POLL_INTERVAL_ENV, raw, DEFAULT_POLL_INTERVAL_SECONDS)
        return DEFAULT_POLL_INTERVAL_SECONDS


def flag_key(domain: DataDomain) -> str:
    """The ConfigCat key for a domain — its own if it pins one, else derived
    from the label it presents to users."""
    if domain.flag_key:
        return domain.flag_key
    app = domain.app or {}
    return f"is{_camel(str(app.get('label') or domain.label or domain.id))}Enabled"


def domain_enabled(domain: DataDomain) -> bool:
    """Whether this domain is on, applying the precedence above."""
    client = _client
    if client is None:
        return domain.enabled
    key = flag_key(domain)
    # A domain nobody has made a flag for is the normal case, not a fault.
    # Skipping it keeps the SDK from logging an error per domain per poll, and
    # still leaves the warning path below for a genuinely broken evaluation.
    known = _known_keys(client)
    if known is not None and key not in known:
        return domain.enabled
    try:
        details = client.get_value_details(key, domain.enabled)
    except Exception:
        _warn_once(key, f"the ConfigCat evaluation of {key!r} raised")
        return domain.enabled
    if details.is_default_value:
        # Key absent, config never downloaded, or a non-boolean value.
        _warn_once(key, f"ConfigCat returned no usable value for {key!r} ({details.error})")
        return domain.enabled
    _warned.discard(key)
    return bool(details.value)


def _known_keys(client: Any) -> frozenset[str] | None:
    """The keys ConfigCat is currently serving, or None when that can't be
    established — in which case evaluate anyway and let the failure surface."""
    try:
        keys = client.get_all_keys()
    except Exception:
        return None
    return frozenset(keys) if keys else None


def configure() -> None:
    """Start the ConfigCat client, if one is configured. Blocking — the SDK
    waits briefly for its first fetch, so call this off the event loop."""
    sdk_key = (os.getenv(SDK_KEY_ENV) or "").strip()
    if not sdk_key:
        return
    interval = poll_interval_seconds()
    # Imported here so an unconfigured deployment never loads the SDK.
    import configcatclient
    from configcatclient.configcatoptions import ConfigCatOptions, Hooks
    from configcatclient.pollingmode import PollingMode

    global _client  # noqa: PLW0603
    with _lock:
        if _client is not None:
            return
        options = ConfigCatOptions(
            polling_mode=PollingMode.auto_poll(poll_interval_seconds=interval),
            hooks=Hooks(on_config_changed=_on_config_changed),
        )
        _client = configcatclient.get(sdk_key, options)
    LOGGER.info("ConfigCat configured; domain kill switches refresh every %ds", interval)
    # Anything resolved before now used config values only.
    _clear_registry_cache()


def close() -> None:
    global _client  # noqa: PLW0603
    with _lock:
        client, _client = _client, None
        _warned.clear()
    if client is None:
        return
    client.close()
    _clear_registry_cache()


def _on_config_changed(_config: Any) -> None:
    """Runs on the SDK's polling thread. Drops the registry's memoised view so
    the next caller re-evaluates, and reports an actual change in the set."""
    before = _enabled_ids()
    _clear_registry_cache()
    after = _enabled_ids()
    if before != after:
        LOGGER.info("ConfigCat changed the enabled domains: %s -> %s", sorted(before), sorted(after))


def _enabled_ids() -> set[str]:
    from central_reporting_agent.framework import registry

    try:
        return {domain.id for domain in registry.domains()}
    except Exception:
        LOGGER.warning("could not resolve the enabled domains", exc_info=True)
        return set()


def _clear_registry_cache() -> None:
    from central_reporting_agent.framework import registry

    registry.clear_cache()


def _warn_once(key: str, message: str) -> None:
    if key in _warned:
        return
    _warned.add(key)
    LOGGER.warning("%s; falling back to the config/domains.json value", message)


def _camel(text: str) -> str:
    """``Order Adherence`` -> ``OrderAdherence``, keeping inner capitals such as
    the H in ``MetriqHub``."""
    words = [word for word in re.split(r"[^0-9A-Za-z]+", text) if word]
    return "".join(word[:1].upper() + word[1:] for word in words)
