"""Supervisor selection tests without starting or stopping real processes."""
import importlib.util
import json
from pathlib import Path

import pytest


@pytest.fixture
def supervisor(monkeypatch, tmp_path):
    path = Path(__file__).resolve().parents[4] / "tools/local_stack.py"
    spec = importlib.util.spec_from_file_location("local_stack_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "RUNTIME", tmp_path)
    monkeypatch.setattr(module.sys, "platform", "darwin")
    return module


def test_default_restart_stops_managed_redis_but_starts_only_app(supervisor, monkeypatch):
    stopped, started = [], []
    monkeypatch.setattr(supervisor, "stop", stopped.append)
    monkeypatch.setattr(supervisor, "start", started.append)
    monkeypatch.setattr(supervisor.sys, "argv", ["local_stack.py", "restart"])
    (supervisor.RUNTIME / "settings.json").write_text(json.dumps({"local_bridge": True}))
    supervisor.main()
    assert stopped == ["frontend", "backend", "redis"]
    assert started == ["backend", "frontend"]
    assert json.loads((supervisor.RUNTIME / "settings.json").read_text())["local_bridge"]


def test_redis_is_opt_in_and_choice_survives_restart(supervisor, monkeypatch):
    started = []
    monkeypatch.setattr(supervisor, "start", started.append)
    monkeypatch.setattr(supervisor, "stop", lambda service: None)
    monkeypatch.setattr(supervisor.sys, "argv", ["local_stack.py", "start", "--cache-backend", "redis"])
    supervisor.main()
    assert started == ["redis", "backend", "frontend"]
    started.clear()
    monkeypatch.setattr(supervisor.sys, "argv", ["local_stack.py", "restart"])
    supervisor.main()
    assert started == ["redis", "backend", "frontend"]


def test_switch_back_to_memory_preserves_bridge(supervisor, monkeypatch):
    started = []
    monkeypatch.setattr(supervisor, "start", started.append)
    monkeypatch.setattr(supervisor, "stop", lambda service: None)
    (supervisor.RUNTIME / "settings.json").write_text(json.dumps({"local_bridge": True, "cache_backend": "redis"}))
    monkeypatch.setattr(supervisor.sys, "argv", ["local_stack.py", "restart", "--cache-backend", "memory"])
    supervisor.main()
    assert started == ["backend", "frontend"]
    assert json.loads((supervisor.RUNTIME / "settings.json").read_text()) == {
        "local_bridge": True, "cache_backend": "memory"
    }
