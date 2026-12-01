"""Runtime domain kill switches: ConfigCat over config, config over fail-open,
and a flag flip that takes effect without a restart."""

from __future__ import annotations

import json

import pytest

from central_reporting_agent.framework import external, flags, registry
from central_reporting_agent.framework.domain import DataDomain


class StubDetails:
    def __init__(self, value, is_default_value=False, error=None):
        self.value = value
        self.is_default_value = is_default_value
        self.error = error


class StubClient:
    """Mimics the slice of ``ConfigCatClient`` that ``flags`` uses: a value per
    key, ``is_default_value`` when the key is unknown."""

    def __init__(self, values: dict[str, bool] | None = None, raises: bool = False):
        self.values = dict(values or {})
        self.raises = raises
        self.closed = False
        self.asked: list[str] = []

    def get_all_keys(self):
        if self.raises:
            raise RuntimeError("ConfigCat is unreachable")
        return list(self.values)

    def get_value_details(self, key, default_value, user=None):
        self.asked.append(key)
        if self.raises:
            raise RuntimeError("ConfigCat is unreachable")
        if key not in self.values:
            return StubDetails(default_value, is_default_value=True, error=f"Setting '{key}' not found")
        return StubDetails(self.values[key])

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def _isolate_flags(monkeypatch):
    monkeypatch.setattr(flags, "_client", None)
    monkeypatch.setattr(flags, "_warned", set())
    registry.clear_cache()
    yield
    registry.clear_cache()


def _install(monkeypatch, client) -> None:
    monkeypatch.setattr(flags, "_client", client)


def _stub_domains(monkeypatch, *domains: DataDomain) -> None:
    monkeypatch.setattr(registry, "_from_entry_points", lambda: list(domains))
    monkeypatch.setattr(external, "load", lambda: [])


# --- flag keys -------------------------------------------------------------


def test_flag_key_derives_from_the_app_label() -> None:
    metriqhub = DataDomain(id="metriqhub", label="Metric warehouse", app={"label": "MetriqHub"})
    po_adh = DataDomain(id="po_adh", label="PO Adherence", app={"label": "Order Adherence"})
    assert flags.flag_key(metriqhub) == "isMetriqHubEnabled"
    assert flags.flag_key(po_adh) == "isOrderAdherenceEnabled"


def test_flag_key_falls_back_to_the_domain_label_then_id() -> None:
    assert flags.flag_key(DataDomain(id="dbx", label="Lab Investigations")) == "isLabInvestigationsEnabled"
    assert flags.flag_key(DataDomain(id="some_domain", label="")) == "isSomeDomainEnabled"


def test_a_domain_may_pin_its_own_flag_key() -> None:
    domain = DataDomain(id="po_adh", label="PO Adherence", app={"label": "Order Adherence"}, flag_key="isLegacyPoOn")
    assert flags.flag_key(domain) == "isLegacyPoOn"


def test_config_declared_domains_may_pin_a_flag_key(tmp_path, monkeypatch) -> None:
    config = tmp_path / "domains.json"
    config.write_text(
        json.dumps({"domains": [{"id": "github", "label": "GitHub", "flag_key": "isGitHubAnalyticsEnabled"}]}),
        encoding="utf-8",
    )
    monkeypatch.setenv("CENTRAL_REPORTING_DOMAINS_CONFIG", str(config))
    (domain,) = external.load()
    assert flags.flag_key(domain) == "isGitHubAnalyticsEnabled"


# --- precedence ------------------------------------------------------------


def test_unconfigured_configcat_uses_the_config_value() -> None:
    assert flags.is_configured() is False
    assert flags.domain_enabled(DataDomain(id="on", label="On")) is True
    assert flags.domain_enabled(DataDomain(id="off", label="Off", enabled=False)) is False


def test_a_healthy_flag_overrides_the_config_value_both_ways(monkeypatch) -> None:
    _install(monkeypatch, StubClient({"isOnEnabled": False, "isOffEnabled": True}))
    assert flags.domain_enabled(DataDomain(id="on", label="On", enabled=True)) is False
    assert flags.domain_enabled(DataDomain(id="off", label="Off", enabled=False)) is True


def test_no_config_at_all_falls_back_and_warns(monkeypatch, caplog) -> None:
    """ConfigCat is reachable but serving nothing, so it cannot even list its
    keys — a real fault, and it must say so."""
    _install(monkeypatch, StubClient({}))
    with caplog.at_level("WARNING"):
        assert flags.domain_enabled(DataDomain(id="off", label="Off", enabled=False)) is False
        assert flags.domain_enabled(DataDomain(id="on", label="On")) is True
    assert "falling back to the config/domains.json value" in caplog.text


def test_a_domain_with_no_flag_defined_uses_config_quietly(monkeypatch, caplog) -> None:
    """ConfigCat is healthy and simply has no flag for this domain. That is the
    normal case, so it must not be evaluated or warned about."""
    client = StubClient({"isMetriqHubEnabled": False})
    _install(monkeypatch, client)
    with caplog.at_level("WARNING"):
        assert flags.domain_enabled(DataDomain(id="dbx", label="Lab Investigations")) is True
        assert flags.domain_enabled(DataDomain(id="hidden", label="Hidden", enabled=False)) is False
    assert client.asked == []
    assert caplog.text == ""


def test_an_unreachable_configcat_falls_back_to_the_config_value(monkeypatch, caplog) -> None:
    _install(monkeypatch, StubClient(raises=True))
    with caplog.at_level("WARNING"):
        assert flags.domain_enabled(DataDomain(id="off", label="Off", enabled=False)) is False
        assert flags.domain_enabled(DataDomain(id="on", label="On")) is True
    assert "falling back to the config/domains.json value" in caplog.text


def test_a_domain_with_no_opinion_anywhere_fails_open(monkeypatch) -> None:
    _install(monkeypatch, StubClient(raises=True))
    assert flags.domain_enabled(DataDomain(id="new", label="New")) is True


def test_a_failing_key_warns_once_then_again_after_recovery(monkeypatch, caplog) -> None:
    client = StubClient({})
    _install(monkeypatch, client)
    domain = DataDomain(id="on", label="On")
    with caplog.at_level("WARNING"):
        for _ in range(5):
            flags.domain_enabled(domain)
    assert caplog.text.count("falling back to the config/domains.json value") == 1
    client.values["isOnEnabled"] = True
    flags.domain_enabled(domain)
    client.values.clear()
    with caplog.at_level("WARNING"):
        flags.domain_enabled(domain)
    assert caplog.text.count("falling back to the config/domains.json value") == 2


# --- the registry seam -----------------------------------------------------


def test_a_flag_can_disable_an_otherwise_enabled_domain(monkeypatch) -> None:
    _stub_domains(
        monkeypatch,
        DataDomain(id="metriqhub", label="MetriqHub", order=10),
        DataDomain(id="po_adh", label="Order Adherence", order=20),
    )
    assert [domain.id for domain in registry.domains()] == ["metriqhub", "po_adh"]
    registry.clear_cache()
    _install(monkeypatch, StubClient({"isMetriqHubEnabled": False}))
    assert [domain.id for domain in registry.domains()] == ["po_adh"]


def test_a_flag_can_re_enable_a_domain_disabled_in_config(tmp_path, monkeypatch) -> None:
    """The packaged definition survives a config disable, so the flag has
    something to switch back on."""
    config = tmp_path / "domains.json"
    config.write_text(json.dumps({"domains": [{"id": "metriqhub", "enabled": False}]}), encoding="utf-8")
    monkeypatch.setenv("CENTRAL_REPORTING_DOMAINS_CONFIG", str(config))
    monkeypatch.setattr(
        registry,
        "_from_entry_points",
        lambda: [DataDomain(id="metriqhub", label="MetriqHub", skill="metric facts")],
    )
    _install(monkeypatch, StubClient({"isMetriqHubEnabled": True}))
    (domain,) = registry.domains()
    assert domain.id == "metriqhub"
    assert domain.skill == "metric facts"


def test_the_config_changed_hook_clears_the_registry_cache(monkeypatch) -> None:
    cleared: list[int] = []
    monkeypatch.setattr(flags, "_clear_registry_cache", lambda: cleared.append(1))
    monkeypatch.setattr(flags, "_enabled_ids", lambda: set())
    flags._on_config_changed({})
    assert cleared == [1]


def test_a_flag_flip_takes_effect_without_a_restart(monkeypatch, caplog) -> None:
    """The whole point: poll -> hook -> cache clear -> a new enabled set, in
    this one process."""
    client = StubClient({"isMetriqHubEnabled": True, "isOrderAdherenceEnabled": True})
    _stub_domains(
        monkeypatch,
        DataDomain(id="metriqhub", label="MetriqHub", order=10),
        DataDomain(id="po_adh", label="Order Adherence", order=20),
    )
    _install(monkeypatch, client)
    assert [domain.id for domain in registry.domains()] == ["metriqhub", "po_adh"]

    client.values["isMetriqHubEnabled"] = False
    # Still memoised: nothing has told the registry to look again.
    assert [domain.id for domain in registry.domains()] == ["metriqhub", "po_adh"]

    with caplog.at_level("INFO"):
        flags._on_config_changed({})
    assert [domain.id for domain in registry.domains()] == ["po_adh"]
    assert "ConfigCat changed the enabled domains" in caplog.text


def test_a_held_tuple_is_unaffected_by_a_concurrent_clear(monkeypatch) -> None:
    """Callers get a frozen snapshot, so a clear from the polling thread cannot
    tear a view that is already in hand."""
    client = StubClient({"isMetriqHubEnabled": True})
    _stub_domains(monkeypatch, DataDomain(id="metriqhub", label="MetriqHub"))
    _install(monkeypatch, client)
    held = registry.domains()
    client.values["isMetriqHubEnabled"] = False
    flags._on_config_changed({})
    assert [domain.id for domain in held] == ["metriqhub"]
    assert registry.domains() == ()


# --- lifecycle -------------------------------------------------------------


def test_configure_without_an_sdk_key_builds_no_client(monkeypatch) -> None:
    monkeypatch.delenv(flags.SDK_KEY_ENV, raising=False)

    def unreachable(*_args, **_kwargs):
        raise AssertionError("the ConfigCat SDK must not be touched without an SDK key")

    monkeypatch.setattr(flags, "_clear_registry_cache", unreachable)
    flags.configure()
    assert flags.is_configured() is False


def test_close_disposes_the_client_and_clears_the_cache(monkeypatch) -> None:
    client = StubClient({})
    _install(monkeypatch, client)
    cleared: list[int] = []
    monkeypatch.setattr(flags, "_clear_registry_cache", lambda: cleared.append(1))
    flags.close()
    assert client.closed is True
    assert flags.is_configured() is False
    assert cleared == [1]


def test_close_without_a_client_is_a_no_op(monkeypatch) -> None:
    monkeypatch.setattr(flags, "_clear_registry_cache", lambda: pytest.fail("nothing to clear"))
    flags.close()


def test_the_poll_interval_is_overridable_and_defaults_to_sixty(monkeypatch) -> None:
    monkeypatch.delenv(flags.POLL_INTERVAL_ENV, raising=False)
    assert flags.poll_interval_seconds() == 60
    monkeypatch.setenv(flags.POLL_INTERVAL_ENV, "15")
    assert flags.poll_interval_seconds() == 15
    monkeypatch.setenv(flags.POLL_INTERVAL_ENV, "not-a-number")
    assert flags.poll_interval_seconds() == 60
