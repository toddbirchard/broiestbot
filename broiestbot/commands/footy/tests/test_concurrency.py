"""Tests for footy commands fetching leagues & fixtures concurrently rather than one at a time."""

import asyncio
from unittest.mock import AsyncMock, patch

from broiestbot.commands.footy import lineups, live, liveodds, predicts, stats
from broiestbot.commands.footy.util import gather_limited


class Tracker:
    """Records how many fake requests were in flight at once."""

    def __init__(self):
        self.in_flight = 0
        self.peak = 0
        self.calls = []

    async def request(self, key, result, delay=0.01):
        self.calls.append(key)
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        try:
            await asyncio.sleep(delay)
            return result
        finally:
            self.in_flight -= 1


def live_fixture(fixture_id, home=1, away=0):
    return {
        "fixture": {"id": fixture_id, "status": {"elapsed": 50}, "venue": {"name": "Anfield"}},
        "teams": {"home": {"name": f"Home{fixture_id}"}, "away": {"name": f"Away{fixture_id}"}},
        "goals": {"home": home, "away": away},
    }


def test_gather_limited_keeps_order_and_respects_the_cap():
    tracker = Tracker()

    async def run():
        # Later requests finish first, so any reordering would show.
        return await gather_limited(
            asyncio.Semaphore(3), (tracker.request(n, n, delay=0.02 - n * 0.001) for n in range(10))
        )

    assert asyncio.run(run()) == list(range(10))
    assert tracker.peak == 3


def test_live_stats_reads_scores_from_payload_and_runs_concurrently():
    tracker = Tracker()
    leagues = {"EPL": 1, "LIGA": 2, "BUND": 3}
    fixtures = {1: [live_fixture(10, 2, 1), live_fixture(11)], 2: [], 3: [live_fixture(30, 0, 3)]}

    async def fake_live_fixtures(league_id):
        return await tracker.request(("league", league_id), fixtures[league_id])

    async def fake_stats(fixture_id):
        return await tracker.request(("stats", fixture_id), [{"fixture": fixture_id}])

    def fake_parse(raw, score):
        return f"[{raw[0]['fixture']} {score[0]}-{score[1]}]"

    with (
        patch.object(stats, "FOOTY_LIVE_STATS_LEAGUES", leagues),
        patch.object(stats, "fetch_live_fixtures", fake_live_fixtures),
        patch.object(stats, "fetch_stats_per_live_fixture", fake_stats),
        patch.object(stats, "parse_live_fixture_stats", fake_parse),
    ):
        result = asyncio.run(stats.footy_stats_for_live_fixtures("room", "user"))

    assert "<b>EPL</b>\n[10 2-1][11 1-0]<b>BUND</b>\n[30 0-3]" in result
    assert "LIGA" not in result
    assert not hasattr(stats, "get_fixture_score")  # the per-fixture score request is gone
    assert tracker.peak > 1
    assert len(tracker.calls) == 6  # 3 leagues + 3 fixtures; no score lookups


def test_live_fixtures_keep_the_first_six_leagues_in_config_order():
    leagues = {f"L{n}": n for n in range(8)}

    async def fake_per_league(league_id, league_name, _username, subs=False, limiter=None):
        # Earlier leagues are slower, so completion order is the reverse of config order.
        await asyncio.sleep(0.02 - league_id * 0.002)
        return None if league_id == 1 else league_name

    with (
        patch.object(live, "FOOTY_LIVE_SCORED_LEAGUES", leagues),
        patch.object(live, "footy_live_fixtures_per_league", fake_per_league),
    ):
        result = asyncio.run(live.footy_live_fixtures("user"))

    assert result.split() == ["L0", "L2", "L3", "L4", "L5", "L6"]


def test_live_fixture_events_fetched_concurrently_and_paired_correctly():
    tracker = Tracker()

    async def fake_events(fixture_id):
        return await tracker.request(fixture_id, [fixture_id], delay=0.02 - fixture_id * 0.001)

    with (
        patch.object(live, "fetch_live_fixtures", AsyncMock(return_value=[live_fixture(1), live_fixture(2)])),
        patch.object(live, "fetch_events_per_live_fixture", fake_events),
        patch.object(live, "parse_events_per_live_fixture", lambda events, subs=False: f"<events {events[0]}>"),
    ):
        result = asyncio.run(live.footy_live_fixtures_per_league(39, "EPL", "user"))

    assert result.index("Away1") < result.index("<events 1>") < result.index("Away2") < result.index("<events 2>")
    assert tracker.peak == 2


def test_live_odds_keep_the_first_six_leagues_in_config_order():
    leagues = {f"L{n}": n for n in range(8)}

    async def fake_per_league(league_id, league_name, _username, limiter=None):
        await asyncio.sleep(0.02 - league_id * 0.002)
        return None if league_id == 0 else league_name

    with (
        patch.object(liveodds, "FOOTY_LIVE_ODDS_LEAGUES", leagues),
        patch.object(liveodds, "footy_live_odds_per_league", fake_per_league),
    ):
        result = asyncio.run(liveodds.footy_live_odds("user"))

    assert result.split() == ["L1", "L2", "L3", "L4", "L5", "L6"]


def test_predicts_only_fetch_odds_for_the_five_leagues_shown():
    leagues = {f"L{n}": n for n in range(9)}
    odds_requested = []

    async def fake_fixtures(league_id, _room, _tz):
        await asyncio.sleep(0.001)
        return None if league_id == 2 else [{"league": league_id}]

    async def fake_odds(league_id, _room, _tz):
        odds_requested.append(league_id)
        return [{"odds": league_id}]

    with (
        patch.object(predicts, "FOOTY_LEAGUES", leagues),
        patch.object(predicts, "get_preferred_timezone", AsyncMock(return_value="America/New_York")),
        patch.object(predicts, "fetch_today_fixtures_by_league", fake_fixtures),
        patch.object(predicts, "fetch_today_fixture_odds_by_league", fake_odds),
        patch.object(predicts, "parse_fixture_odds", lambda name, *_args: name),
    ):
        result = asyncio.run(predicts.footy_today_fixtures_odds("room", "user"))

    assert sorted(odds_requested) == [0, 1, 3, 4, 5]
    assert [line for line in result.split() if line.startswith("L")] == ["L0", "L1", "L3", "L4", "L5"]


def test_lineups_show_the_first_leagues_with_fixtures_in_config_order():
    leagues = {f"L{n}": n for n in range(5)}
    tracker = Tracker()

    async def fake_fixtures(league_id, _room, _tz):
        await asyncio.sleep(0.02 - league_id * 0.003)
        return [] if league_id == 0 else [live_fixture(league_id * 10)]

    async def fake_lineups(fixture_id):
        return await tracker.request(fixture_id, [fixture_id])

    async def fake_summary(fixture, *_args):
        return f"<summary {fixture['fixture']['id']}>"

    with (
        patch.object(lineups, "FOOTY_XI_LEAGUES", leagues),
        patch.object(lineups, "FOOTY_XI_MAX_LEAGUES", 3),
        patch.object(lineups, "get_preferred_timezone", AsyncMock(return_value="America/New_York")),
        patch.object(lineups, "get_today_live_or_upcoming_fixtures", fake_fixtures),
        patch.object(lineups, "filter_fixtures_with_lineups", lambda fixtures: fixtures),
        patch.object(lineups, "fetch_lineups_per_fixture", fake_lineups),
        patch.object(lineups, "build_fixture_summary", fake_summary),
        patch.object(lineups, "get_fixture_xis", lambda lineup: f"<xi {lineup[0]}>"),
    ):
        messages = asyncio.run(lineups.footy_team_lineups("room", "user"))

    text = "".join(messages)
    assert text.index("L1") < text.index("<summary 10><xi 10>") < text.index("L2") < text.index("L3")
    assert "<summary 30><xi 30>" in text
    assert "L4" not in text and "L0" not in text
    assert sorted(tracker.calls) == [10, 20, 30]
    assert tracker.peak == 3


def test_one_commands_leagues_and_fixtures_share_the_cap():
    """Concurrency spans both waves of a command, but never exceeds `FOOTY_MAX_CONCURRENT_REQUESTS`."""
    tracker = Tracker()
    leagues = {f"L{n}": n for n in range(8)}

    async def fake_live_fixtures(league_id):
        return await tracker.request(("league", league_id), [live_fixture(league_id * 10 + n) for n in range(3)])

    async def fake_odds(fixture_id):
        return await tracker.request(("odds", fixture_id), [])

    with (
        patch("broiestbot.commands.footy.util.FOOTY_MAX_CONCURRENT_REQUESTS", 4),
        patch.object(liveodds, "FOOTY_LIVE_ODDS_LEAGUES", leagues),
        patch.object(liveodds, "fetch_live_fixtures", fake_live_fixtures),
        patch.object(liveodds, "fetch_live_odds_per_fixture", fake_odds),
    ):
        asyncio.run(liveodds.footy_live_odds("user"))

    assert len(tracker.calls) == 8 + 24
    assert tracker.peak == 4


def test_upcoming_skips_hidden_leagues():
    from broiestbot.commands.footy import upcoming

    with (
        patch.object(upcoming, "FOOTY_LEAGUES", {str(i): i for i in range(13)}),
        patch.object(upcoming, "get_preferred_timezone", AsyncMock(return_value="UTC")),
        patch.object(upcoming, "footy_upcoming_fixtures_per_league", AsyncMock(return_value="match")) as fetch,
    ):
        result = asyncio.run(upcoming.footy_upcoming_fixtures("room", "user"))
    assert result.count("match") == fetch.await_count == 10


def test_aafk_queries_by_team_and_renders_live_score():
    from broiestbot.commands.footy import teams
    from tests.aiohttp_mocks import FakeResponse, patch_http_session

    with (
        patch.object(teams, "get_preferred_timezone", AsyncMock(return_value="UTC")) as tz,
        patch_http_session(teams.__name__, FakeResponse(json_data={"response": [live_fixture(1)]})) as session,
    ):
        reply = asyncio.run(teams.fetch_aafk_fixture_data("room", "user"))
        assert "Home1 1–0 Away1" in reply
        tz.assert_awaited_once()
        assert len(session.return_value.calls) == 1
        assert session.return_value.calls[0][2]["params"]["team"] == teams.AALESUND_TEAM_ID
