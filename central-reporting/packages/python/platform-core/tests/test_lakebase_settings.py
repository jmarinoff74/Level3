import pytest

from central_reporting_core.lakebase_mcp import _DEV_DEFAULTS, LakebaseSettings

_KEYS = ("LAKEBASE_MCP_URL", "LAKEBASE_OAUTH_TOKEN_URL", "LAKEBASE_SECRET_ID", "LAKEBASE_SECRET_REGION", "ENV", "AWS_REGION")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in _KEYS:
        monkeypatch.delenv(key, raising=False)


@pytest.mark.parametrize("env", ["DEV", "dev2"])
def test_dev_pod_needs_no_lakebase_settings(monkeypatch, env):
    monkeypatch.setenv("ENV", env)
    settings = LakebaseSettings.from_env()
    assert settings is not None
    assert settings.url == _DEV_DEFAULTS["LAKEBASE_MCP_URL"]
    assert settings.token_url == _DEV_DEFAULTS["LAKEBASE_OAUTH_TOKEN_URL"]
    assert settings.secret_id == _DEV_DEFAULTS["LAKEBASE_SECRET_ID"]
    assert settings.secret_region == "us-east-1"


def test_tests_and_ci_stay_off_without_env(monkeypatch):
    assert LakebaseSettings.from_env() is None


def test_explicit_settings_override_the_dev_defaults(monkeypatch):
    monkeypatch.setenv("ENV", "DEV")
    monkeypatch.setenv("LAKEBASE_MCP_URL", "https://other-app.aws.databricksapps.com/mcp")
    monkeypatch.setenv("LAKEBASE_SECRET_ID", "other-secret")
    settings = LakebaseSettings.from_env()
    assert settings.url == "https://other-app.aws.databricksapps.com/mcp"
    assert settings.secret_id == "other-secret"
    assert settings.token_url == _DEV_DEFAULTS["LAKEBASE_OAUTH_TOKEN_URL"]
