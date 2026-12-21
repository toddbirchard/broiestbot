"""Environment switches controlling chat and user persistence."""

import pytest

from config import getenv_bool


@pytest.mark.parametrize(
    "value,expected",
    [
        (None, False),
        ("", False),
        ("false", False),
        ("0", False),
        (" OFF ", False),
        ("True", True),
        ("1", True),
        ("yes", True),
    ],
)
def test_persistence_switches(monkeypatch, value, expected):
    for key in ("PERSIST_CHAT_DATA", "PERSIST_USER_DATA"):
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
        assert getenv_bool(key) is expected


def test_bad_switch_fails_clearly(monkeypatch):
    monkeypatch.setenv("PERSIST_CHAT_DATA", "maybe")
    with pytest.raises(ValueError, match="PERSIST_CHAT_DATA"):
        getenv_bool("PERSIST_CHAT_DATA")
