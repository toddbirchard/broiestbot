"""NFL schedule fallbacks and Eastern time conversion."""

import asyncio
from unittest.mock import AsyncMock, patch

from broiestbot.commands.nfl import live, today


def test_optional_odds_and_daylight_saving():
    games = [
        dict(
            status="scheduled",
            schedule={"date": f"2026-{month}-20T18:00:00.000Z"},
            teams={k: dict(abbreviation=k, mascot=k) for k in ("away", "home")},
            odds=[],
        )
        for month in ("12", "09")
    ]
    games[0]["odds"] = [
        dict(spread={"current": {"away": -2, "home": 2}}, moneyline={"current": {"awayOdds": -105, "homeOdds": -115}})
    ]
    with patch.object(today, "fetch_today_nfl_games", AsyncMock(return_value=games)):
        response = asyncio.run(today.get_today_nfl_games())
    assert "Dec 20, 1:00PM" in response and "Sep 20, 2:00PM" in response
    assert "+2 (-115)" in response


def test_events_are_concurrent_and_ordered():
    peak = active = 0

    async def events(key):
        nonlocal peak, active
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1
        return [{"type": "TD", "comment": str(key)}]

    games = [{"game": {"id": key}} for key in range(8)]
    with (
        patch.object(live, "fetch_live_nfl_games", AsyncMock(return_value=games)),
        patch.object(live, "fetch_live_nfl_game_events", events),
        patch.object(live, "parse_live_nfl_game_summary", return_value=""),
    ):
        response = asyncio.run(live.get_live_nfl_game_summaries("user"))
    assert 1 < peak <= live.STREAM_REQUEST_CONCURRENCY
    assert response.index("0") < response.index("7")
