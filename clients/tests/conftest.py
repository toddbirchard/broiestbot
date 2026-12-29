"""Keep LLM client tests off the network."""

from unittest.mock import AsyncMock

import pytest

from clients.llm import base


@pytest.fixture(autouse=True)
def fetch_animation(monkeypatch) -> AsyncMock:
    """Stand in for the GIF download; every image is a still unless a test says otherwise."""
    fake = AsyncMock(return_value=None)
    monkeypatch.setattr(base, "fetch_animation", fake)
    return fake
