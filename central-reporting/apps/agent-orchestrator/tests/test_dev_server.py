"""Local server bootstrap behavior."""

from __future__ import annotations

from central_reporting_agent import dev_server


def test_windows_configures_selector_policy(monkeypatch) -> None:
    configured: list[object] = []

    class FakeAsyncio:
        class WindowsSelectorEventLoopPolicy:  # noqa: N801
            pass

        @staticmethod
        def set_event_loop_policy(policy: object) -> None:
            configured.append(policy)

    monkeypatch.setattr(dev_server.sys, "platform", "win32")
    monkeypatch.setattr(dev_server, "asyncio", FakeAsyncio)

    dev_server._configure_event_loop_policy()

    assert len(configured) == 1
