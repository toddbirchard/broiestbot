"""NBA season and tip-off times."""

import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, patch

from broiestbot.commands.nba import live, today


def test_season_rollover():
    with patch.object(today, "NBA_SEASON_YEAR", None):
        assert today.nba_season(datetime(2026, 6, 30)) == "2025-2026"
        assert today.nba_season(datetime(2026, 7, 1)) == "2026-2027"


def test_fallback_reuses_schedule():
    games = [
        dict(status={"short": "NS"}, time=t, teams={"away": {"name": "A"}, "home": {"name": "B"}})
        for t in ("11:30", "12:30")
    ]
    with patch.object(live, "today_nba_games", AsyncMock(return_value=games)) as fetch:
        response = asyncio.run(live.live_nba_games())
    fetch.assert_awaited_once()
    assert "11:30am" in response and "12:30pm" in response
