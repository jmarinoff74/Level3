"""Shared test helpers for the unit test package."""

from __future__ import annotations

import pytest


def expect(condition: object, message: str) -> None:
    """Fail a test when ``condition`` is falsy."""
    if not condition:
        pytest.fail(message)


def as_dict(value: object) -> dict[str, object]:
    """Narrow a nested JSON value to an object, failing the test if it is not."""
    if not isinstance(value, dict):
        pytest.fail(f"expected an object, got {type(value).__name__}")
    return value


def as_list(value: object) -> list[object]:
    """Narrow a nested JSON value to an array, failing the test if it is not."""
    if not isinstance(value, list):
        pytest.fail(f"expected an array, got {type(value).__name__}")
    return value
