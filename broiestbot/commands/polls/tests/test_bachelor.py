"""Episode scoring and end-of-show expiry."""

from datetime import datetime
from unittest.mock import patch

from broiestbot.commands.polls import bachelor
from config import TIMEZONE_US_EASTERN


def test_bachelor_counts_repeated_phrases_and_contributors(redis_mock):
    start = TIMEZONE_US_EASTERN.localize(datetime(2026, 12, 21, 20))
    with patch.object(bachelor, "r", redis_mock), patch.object(bachelor, "datetime") as clock:
        clock.now.return_value = start
        bachelor.bach_gang_counter("alice", "Rose")
        bachelor.bach_gang_counter("bob", "journey")
        result = bachelor.bach_gang_counter("alice", "rose")
        assert "rose (2)" in result and "alice (2), bob (1)" in result
        end = start.replace(hour=22)
        assert redis_mock.ttls["bachcount:2026-12-21"] == int(end.timestamp())
        clock.now.return_value = end
        assert bachelor.bach_gang_counter("bob", "rose") == ""
