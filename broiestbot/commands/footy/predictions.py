"""Room prediction game: `!predict` a fixture's score, then climb the room's `!leaderboard`."""

import asyncio
import re
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import pytz
from aiohttp import ClientError
from emoji import emojize
from http_client import get_http_session
from logger import LOGGER
from sqlalchemy import bindparam, case, func, select
from sqlalchemy.exc import SQLAlchemyError

from broiestbot.data.shared_cache import cache_get, cache_set
from broiestbot.data.timezones import get_preferred_timezone
from config import (
    FOOTY_FIXTURES_ENDPOINT,
    FOOTY_HTTP_HEADERS,
    FOOTY_LEAGUES,
    FOOTY_TEAM_ALIASES,
    PREDICTION_EXACT_POINTS,
    PREDICTION_FIXTURE_CACHE_TTL,
    PREDICTION_LEADERBOARD_SIZE,
    PREDICTION_RESULT_POINTS,
    PREDICTION_SETTLE_AFTER,
    PREDICTION_SETTLE_BATCH_SIZE,
)
from database import async_session
from database.models import Prediction

from .upcoming import (
    UPCOMING_FIXTURE_WINDOW_DAYS,
    fetch_upcoming_fixtures_by_date_range,
)
from .util import (
    abbreviate_team_name,
    fetch_footy_response,
    filter_league_fixtures,
    footy_request_limiter,
    gather_limited,
    wait_for_footy_request_slot,
)

#: `<team> <home>-<away> <team>`, ie: `pool 2-1 palace` or `man city 3 : 0 fleetwood`.
PREDICTION_REGEX = re.compile(r"^(.+?)\s+(\d{1,2})\s*[-:]\s*(\d{1,2})\s+(.+)$")

#: Statuses of a finished fixture, whose score can settle a prediction.
FINISHED_STATUSES = frozenset({"FT", "AET", "PEN"})
#: Statuses of a fixture which will never finish as scheduled; its predictions are voided.
VOID_STATUSES = frozenset({"PST", "CANC", "ABD", "AWD", "WO"})

#: Words which say nothing about which club a name means.
_FILLER_WORDS = frozenset({"fc", "afc", "cf", "sc", "the"})

_HELP = "usage: !predict pool 2-1 palace"

# Cache successful leagues separately so a transient error can be retried immediately.
_UPCOMING_CACHE: dict[int, tuple[float, list[dict]]] = {}
_refresh_task: Optional[asyncio.Task] = None
_settlement_task: Optional[asyncio.Task] = None


@dataclass(frozen=True)
class FixtureMatch:
    """A fixture a `!predict` named, with the predicted score oriented home-away."""

    fixture: dict
    home_goals: int
    away_goals: int


# ---------------------------------------------------------------------------------------------
# !predict
# ---------------------------------------------------------------------------------------------


async def predict_fixture(room_name: str, user_name: str, args: Optional[str]) -> str:
    """
    Record (or replace) a chatter's predicted score for an upcoming fixture.

    :param str room_name: Room the prediction belongs to; each room runs its own game.
    :param str user_name: Chatter making the prediction.
    :param Optional[str] args: `<team> <goals>-<goals> <team>`, in either home/away order.

    :returns: str
    """
    parsed = parse_prediction(args or "")
    if parsed is None:
        return f"@{user_name} {_HELP}"
    first_team, first_goals, second_team, second_goals = parsed
    fixtures = await fetch_predictable_fixtures()
    if fixtures is None:
        return emojize(f":warning: couldn't fetch fixtures, try again in a bit @{user_name} :warning:", language="en")
    matches = find_fixture(fixtures, first_team, first_goals, second_team, second_goals)
    if not matches:
        return (
            f"@{user_name} couldn't find {escape(first_team)} v {escape(second_team)} "
            f"in the next {UPCOMING_FIXTURE_WINDOW_DAYS} days"
        )
    if len(matches) > 1:
        options = ", ".join(_matchup(match.fixture) for match in matches[:3])
        return f"@{user_name} which one? {escape(options)}"
    match = matches[0]
    kickoff = fixture_kickoff(match.fixture)
    if kickoff <= _utcnow():
        return f"@{user_name} too late, that one's already kicked off"
    try:
        replaced = await _save_prediction(room_name, user_name, match, kickoff)
    except SQLAlchemyError as e:
        LOGGER.error(f"SQLAlchemyError saving prediction for {user_name} in {room_name}: {e}")
        return emojize(f":warning: couldn't save that, sry @{user_name} :warning:", language="en")
    tz_name = await get_preferred_timezone(room_name, user_name)
    verb = "updated" if replaced else "locked in"
    return emojize(
        f":crystal_ball: @{user_name} {verb}: <b>{escape(_scoreline(match.fixture, match.home_goals, match.away_goals))}</b>"
        f" (kicks off {format_kickoff(kickoff, tz_name)})",
        language="en",
    )


def parse_prediction(text: str) -> Optional[Tuple[str, int, str, int]]:
    """
    Split `pool 2-1 palace` into `("pool", 2, "palace", 1)`: each score sits beside its own team.

    :param str text: Arguments passed to `!predict`.

    :returns: Optional[Tuple[str, int, str, int]] — first team, its goals, second team, its goals.
    """
    match = PREDICTION_REGEX.match(" ".join(text.split()))
    if not match:
        return None
    first_team, first_goals, second_goals, second_team = match.groups()
    return first_team, int(first_goals), second_team, int(second_goals)


def normalize_team_name(name: str) -> str:
    """
    Fold a team name down to lowercase ASCII words, without punctuation or filler like `FC`.

    :param str name: Team name, as typed in chat or returned by the API.

    :returns: str
    """
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    words = re.sub(r"[^a-z0-9 ]", " ", ascii_name.lower()).split()
    return " ".join(word for word in words if word not in _FILLER_WORDS)


def team_matches(query: str, team_name: str) -> bool:
    """
    Whether a team named in chat is this fixture's team.

    The query is first resolved through `FOOTY_TEAM_ALIASES` (`pool` -> Liverpool), then must
    equal the team's name, or match it from the start of a word: `palace` finds Crystal Palace and
    `man city` finds Manchester City (via `abbreviate_team_name`), but `pool` alone never finds
    Blackpool.

    :param str query: Team as typed in chat.
    :param str team_name: Team name from the API.

    :returns: bool
    """
    normalized_query = normalize_team_name(query)
    normalized_query = normalize_team_name(FOOTY_TEAM_ALIASES.get(normalized_query, normalized_query))
    if len(normalized_query) < 3:
        return False
    for candidate in {normalize_team_name(team_name), normalize_team_name(abbreviate_team_name(team_name))}:
        if candidate == normalized_query or f" {candidate} ".find(f" {normalized_query}") != -1:
            return True
    return False


def find_fixture(
    fixtures: Iterable[dict], first_team: str, first_goals: int, second_team: str, second_goals: int
) -> List[FixtureMatch]:
    """
    Find the fixtures two named teams meet in, orienting the predicted score home-away.

    :param Iterable[dict] fixtures: Upcoming fixtures from API-Football.
    :param str first_team: Team typed first.
    :param int first_goals: Goals predicted for the first team.
    :param str second_team: Team typed second.
    :param int second_goals: Goals predicted for the second team.

    :returns: List[FixtureMatch] — every fixture matching, soonest first; ideally exactly one.
    """
    matches: List[FixtureMatch] = []
    for fixture in sorted(fixtures, key=lambda f: f["fixture"]["timestamp"]):
        home, away = fixture["teams"]["home"]["name"], fixture["teams"]["away"]["name"]
        if team_matches(first_team, home) and team_matches(second_team, away):
            matches.append(FixtureMatch(fixture, first_goals, second_goals))
        elif team_matches(first_team, away) and team_matches(second_team, home):
            matches.append(FixtureMatch(fixture, second_goals, first_goals))
    # Two legs or a replay within the window are the same tie: the soonest is the one meant.
    unique_pairs: Dict[Tuple[int, int], FixtureMatch] = {}
    for match in matches:
        pair = (match.fixture["teams"]["home"]["id"], match.fixture["teams"]["away"]["id"])
        unique_pairs.setdefault(tuple(sorted(pair)), match)
    return list(unique_pairs.values())


async def fetch_predictable_fixtures() -> Optional[List[dict]]:
    """
    Fetch every not-yet-finished fixture across `FOOTY_LEAGUES` in the upcoming window.

    Leagues are fetched concurrently and filtered with `filter_league_fixtures`, like every other
    fixture command. The result is cached for `PREDICTION_FIXTURE_CACHE_TTL`; a league which fails
    to load is skipped rather than failing the whole lookup.

    :returns: Optional[List[dict]] — None only when every league failed.
    """
    global _refresh_task
    if _refresh_task is None or _refresh_task.done():
        _refresh_task = asyncio.create_task(_refresh_leagues())
    return await asyncio.shield(_refresh_task)


async def _refresh_leagues() -> Optional[List[dict]]:
    league_ids = list(dict.fromkeys(FOOTY_LEAGUES.values()))
    now = time.monotonic()
    missing = [key for key in league_ids if key not in _UPCOMING_CACHE or _UPCOMING_CACHE[key][0] <= now]
    if missing:
        shared = await asyncio.gather(*(cache_get(f"predictions:league:{key}") for key in missing))
        for key, entry in zip(list(missing), shared):
            if entry is not None and isinstance(entry[0], list):
                _UPCOMING_CACHE[key] = time.monotonic() + entry[1], entry[0]
                missing.remove(key)
    if missing:
        results = await gather_limited(footy_request_limiter(), (_fetch_league_fixtures(key) for key in missing))
        for key, result in zip(missing, results):
            if result is None:
                _UPCOMING_CACHE.pop(key, None)
            else:
                _UPCOMING_CACHE[key] = time.monotonic() + PREDICTION_FIXTURE_CACHE_TTL, result
                await cache_set(f"predictions:league:{key}", result, PREDICTION_FIXTURE_CACHE_TTL)
    available = [_UPCOMING_CACHE[key][1] for key in league_ids if key in _UPCOMING_CACHE]
    return [fixture for league in available for fixture in league] if available else None


async def _fetch_league_fixtures(league_id: int) -> Optional[List[dict]]:
    """
    Fetch one league's upcoming fixtures, filtered to the clubs that league is shown for.

    :param int league_id: ID of footy league/cup.

    :returns: Optional[List[dict]]
    """
    fixtures = await fetch_upcoming_fixtures_by_date_range(league_id, "UTC")
    if fixtures is None:
        return None
    return await filter_league_fixtures(fixtures, league_id) or []


async def _save_prediction(room_name: str, user_name: str, match: FixtureMatch, kickoff: datetime) -> bool:
    """
    Insert a prediction, or replace the chatter's existing one for the same fixture.

    :param str room_name: Room the prediction belongs to.
    :param str user_name: Chatter making the prediction.
    :param FixtureMatch match: Fixture and home-away oriented score.
    :param datetime kickoff: Kickoff in naive UTC.

    :returns: bool — True if an existing prediction was replaced.
    """
    fixture = match.fixture
    async with async_session.begin() as db:
        existing = await db.scalar(
            select(Prediction).where(
                Prediction.room == room_name,
                Prediction.username == user_name,
                Prediction.fixture_id == fixture["fixture"]["id"],
            )
        )
        if existing is not None:
            existing.home_goals, existing.away_goals = match.home_goals, match.away_goals
            existing.kickoff = kickoff
            return True
        db.add(
            Prediction(
                room=room_name,
                username=user_name,
                fixture_id=fixture["fixture"]["id"],
                league_id=fixture["league"]["id"],
                home_team=fixture["teams"]["home"]["name"],
                away_team=fixture["teams"]["away"]["name"],
                home_goals=match.home_goals,
                away_goals=match.away_goals,
                kickoff=kickoff,
            )
        )
    return False


# ---------------------------------------------------------------------------------------------
# Settlement
# ---------------------------------------------------------------------------------------------


def score_prediction(predicted: Tuple[int, int], final: Tuple[int, int]) -> int:
    """
    Points for a prediction: `PREDICTION_EXACT_POINTS` for the exact score,
    `PREDICTION_RESULT_POINTS` for the right result (win, draw or loss), otherwise nothing.

    :param Tuple[int, int] predicted: Predicted `(home, away)` goals.
    :param Tuple[int, int] final: Final `(home, away)` goals.

    :returns: int
    """
    if predicted == final:
        return PREDICTION_EXACT_POINTS

    def outcome(home: int, away: int) -> int:
        return (home > away) - (home < away)

    return PREDICTION_RESULT_POINTS if outcome(*predicted) == outcome(*final) else 0


def final_score(fixture: dict) -> Optional[Tuple[int, int]]:
    """
    The score a finished fixture is settled on: the 90-minute score, as with any score prediction.

    API-Football's `score.fulltime` is the score after 90 minutes; `goals` adds extra time. A cup
    tie settled in extra time or on penalties is therefore scored as the draw it was at 90.

    :param dict fixture: A finished fixture from API-Football.

    :returns: Optional[Tuple[int, int]]
    """
    fulltime = (fixture.get("score") or {}).get("fulltime") or {}
    home, away = fulltime.get("home"), fulltime.get("away")
    if home is None or away is None:
        goals = fixture.get("goals") or {}
        home, away = goals.get("home"), goals.get("away")
    if home is None or away is None:
        return None
    return int(home), int(away)


async def settle_predictions() -> int:
    """
    Settle every prediction whose fixture should have finished by now, across all rooms.

    Runs lazily, when somebody asks to see results, so a quiet day costs no API quota. Fixtures are
    fetched in batches of `PREDICTION_SETTLE_BATCH_SIZE` ids. A finished fixture scores its
    predictions, a postponed/cancelled/abandoned one voids them, and anything else (still playing,
    delayed) is left for the next call.

    :returns: int — number of predictions settled.
    """
    global _settlement_task
    if _settlement_task is None or _settlement_task.done():
        _settlement_task = asyncio.create_task(_settle_pending())
    return await asyncio.shield(_settlement_task)


async def _settle_pending() -> int:
    try:
        pending = await _fetch_unsettled_predictions(_utcnow() - PREDICTION_SETTLE_AFTER)
    except SQLAlchemyError as e:
        LOGGER.error(f"SQLAlchemyError fetching unsettled predictions: {e}")
        return 0
    if not pending:
        return 0
    fixture_ids = sorted({prediction.fixture_id for prediction in pending})
    fixtures = await fetch_fixtures_by_id(fixture_ids)
    settlements = settle(pending, fixtures)
    if not settlements:
        return 0
    try:
        await _save_settlements(settlements)
    except SQLAlchemyError as e:
        LOGGER.error(f"SQLAlchemyError saving prediction settlements: {e}")
        return 0
    LOGGER.info(f"Settled {len(settlements)} footy predictions")
    return len(settlements)


@dataclass(frozen=True)
class Settlement:
    """The outcome to write onto one prediction."""

    prediction_id: int
    points: int
    void: bool
    final: Optional[Tuple[int, int]]


def settle(predictions: Sequence[Prediction], fixtures: Dict[int, dict]) -> List[Settlement]:
    """
    Work out what each pending prediction earned, given the fixtures fetched for them.

    :param Sequence[Prediction] predictions: Unsettled predictions.
    :param Dict[int, dict] fixtures: Fixture ID -> fixture from API-Football.

    :returns: List[Settlement] — only for predictions whose fixture has reached a final state.
    """
    settlements: List[Settlement] = []
    for prediction in predictions:
        fixture = fixtures.get(prediction.fixture_id)
        if fixture is None:
            continue
        status = fixture["fixture"]["status"]["short"]
        if status in VOID_STATUSES:
            settlements.append(Settlement(prediction.id, 0, True, None))
        elif status in FINISHED_STATUSES:
            final = final_score(fixture)
            if final is None:
                continue
            points = score_prediction((prediction.home_goals, prediction.away_goals), final)
            settlements.append(Settlement(prediction.id, points, False, final))
    return settlements


async def fetch_fixtures_by_id(fixture_ids: Sequence[int]) -> Dict[int, dict]:
    """
    Fetch fixtures by ID, `PREDICTION_SETTLE_BATCH_SIZE` per request.

    :param Sequence[int] fixture_ids: Fixture IDs to fetch.

    :returns: Dict[int, dict] — fixture ID -> fixture; a failed batch is simply missing.
    """
    fixtures: Dict[int, dict] = {}
    session = await get_http_session()
    for start in range(0, len(fixture_ids), PREDICTION_SETTLE_BATCH_SIZE):
        batch = fixture_ids[start : start + PREDICTION_SETTLE_BATCH_SIZE]
        params = {"ids": "-".join(str(fixture_id) for fixture_id in batch)}
        try:
            await wait_for_footy_request_slot()
            rows = await fetch_footy_response(
                session, FOOTY_FIXTURES_ENDPOINT, params, FOOTY_HTTP_HEADERS, "settlements"
            )
        except (ClientError, TimeoutError) as e:
            LOGGER.error(f"ClientError fetching fixtures {params['ids']} to settle: {e}")
            continue
        for fixture in rows or []:
            fixtures[fixture["fixture"]["id"]] = fixture
    return fixtures


async def _fetch_unsettled_predictions(kicked_off_before: datetime) -> List[Prediction]:
    """
    Fetch predictions still awaiting a result whose fixture kicked off before a cutoff.

    :param datetime kicked_off_before: Naive UTC cutoff.

    :returns: List[Prediction]
    """
    async with async_session() as db:
        result = await db.scalars(
            select(Prediction).where(Prediction.points.is_(None), Prediction.kickoff < kicked_off_before)
        )
        return list(result)


async def _save_settlements(settlements: Sequence[Settlement]) -> None:
    """
    Write settlement outcomes onto their predictions.

    :param Sequence[Settlement] settlements: Outcomes to write.

    :returns: None
    """
    if not settlements:
        return
    settled_at = _utcnow()
    table = Prediction.__table__
    update = table.update().where(table.c.id == bindparam("prediction_id"), table.c.points.is_(None))
    rows = [
        {
            "prediction_id": item.prediction_id,
            "points": item.points,
            "void": item.void,
            "settled_at": settled_at,
            "final_home_goals": item.final[0] if item.final else None,
            "final_away_goals": item.final[1] if item.final else None,
        }
        for item in settlements
    ]
    async with async_session.begin() as db:
        await db.execute(update, rows)


# ---------------------------------------------------------------------------------------------
# !leaderboard / !mypredictions
# ---------------------------------------------------------------------------------------------


async def prediction_leaderboard(room_name: str, user_name: str, args: Optional[str] = None) -> str:
    """
    The room's prediction standings: this month by default, or all time with `!leaderboard all`.

    :param str room_name: Room whose game to show.
    :param str user_name: User who triggered the command.
    :param Optional[str] args: `all` for all-time standings.

    :returns: str
    """
    await settle_predictions()
    all_time = (args or "").strip().lower() == "all"
    now = _utcnow()
    since = None if all_time else datetime(now.year, now.month, 1)
    try:
        standings = await _fetch_standings(room_name, since)
    except SQLAlchemyError as e:
        LOGGER.error(f"SQLAlchemyError fetching prediction standings for {room_name}: {e}")
        return emojize(f":warning: couldn't load the leaderboard, sry @{user_name} :warning:", language="en")
    period = "all time" if all_time else now.strftime("%B")
    if not standings:
        return f"@{user_name} no settled predictions for {period} yet. {_HELP}"
    lines = [f":trophy: <b>Predictions leaderboard: {period}</b>"]
    for rank, (name, points, exact, correct, played) in enumerate(standings, start=1):
        lines.append(f"{rank}. {escape(name)}: <b>{points} pts</b> ({exact} exact, {correct}/{played})")
    return emojize("\n" + "\n".join(lines), language="en")


async def my_predictions(room_name: str, user_name: str) -> str:
    """
    A chatter's pending predictions in this room, then their most recent results.

    :param str room_name: Room whose game to show.
    :param str user_name: Chatter whose predictions to show.

    :returns: str
    """
    await settle_predictions()
    try:
        pending, settled = await _fetch_user_predictions(room_name, user_name)
    except SQLAlchemyError as e:
        LOGGER.error(f"SQLAlchemyError fetching predictions for {user_name} in {room_name}: {e}")
        return emojize(f":warning: couldn't load your predictions, sry @{user_name} :warning:", language="en")
    if not pending and not settled:
        return f"@{user_name} you haven't predicted anything. {_HELP}"
    tz_name = await get_preferred_timezone(room_name, user_name)
    lines = [f":crystal_ball: <b>{escape(user_name)}'s predictions</b>"]
    if pending:
        lines.append("<i>pending</i>")
        for prediction in pending:
            scoreline = _prediction_scoreline(prediction)
            lines.append(f"{escape(scoreline)} ({format_kickoff(prediction.kickoff, tz_name)})")
    if settled:
        lines.append("<i>recent</i>")
        for prediction in settled:
            lines.append(_format_settled(prediction))
    return emojize("\n" + "\n".join(lines), language="en")


def _format_settled(prediction: Prediction) -> str:
    """
    One settled prediction, ie: `Liverpool 2-1 Crystal Palace → 2-0 (+1)`.

    :param Prediction prediction: A settled prediction.

    :returns: str
    """
    scoreline = escape(_prediction_scoreline(prediction))
    if prediction.void:
        return f"{scoreline} → void"
    final = f"{prediction.final_home_goals}-{prediction.final_away_goals}"
    return f"{scoreline} → {final} (+{prediction.points})"


async def _fetch_standings(room_name: str, since: Optional[datetime]) -> List[Tuple[str, int, int, int, int]]:
    """
    Sum each chatter's settled, non-void predictions in a room.

    :param str room_name: Room whose game to total.
    :param Optional[datetime] since: Only fixtures kicking off from here (naive UTC); None for all time.

    :returns: List of `(username, points, exact, correct, played)`, best first.
    """
    points = func.sum(Prediction.points).label("points")
    exact = func.sum(case((Prediction.points == PREDICTION_EXACT_POINTS, 1), else_=0)).label("exact")
    correct = func.sum(case((Prediction.points > 0, 1), else_=0)).label("correct")
    played = func.count(Prediction.id).label("played")
    query = (
        select(Prediction.username, points, exact, correct, played)
        .where(Prediction.room == room_name, Prediction.points.is_not(None), Prediction.void.is_(False))
        .group_by(Prediction.username)
        .order_by(points.desc(), exact.desc(), played.asc())
        .limit(PREDICTION_LEADERBOARD_SIZE)
    )
    if since is not None:
        query = query.where(Prediction.kickoff >= since)
    async with async_session() as db:
        result = await db.execute(query)
        return [(name, int(p or 0), int(e or 0), int(c or 0), int(n)) for name, p, e, c, n in result.all()]


async def _fetch_user_predictions(room_name: str, user_name: str) -> Tuple[List[Prediction], List[Prediction]]:
    """
    Fetch a chatter's pending predictions (soonest first) and last five settled ones (newest first).

    :param str room_name: Room whose game to read.
    :param str user_name: Chatter whose predictions to read.

    :returns: Tuple[List[Prediction], List[Prediction]]
    """
    owner = (Prediction.room == room_name, Prediction.username == user_name)
    async with async_session() as db:
        pending = await db.scalars(
            select(Prediction).where(*owner, Prediction.points.is_(None)).order_by(Prediction.kickoff.asc())
        )
        settled = await db.scalars(
            select(Prediction)
            .where(*owner, Prediction.points.is_not(None))
            .order_by(Prediction.kickoff.desc())
            .limit(5)
        )
        return list(pending), list(settled)


# ---------------------------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------------------------


def fixture_kickoff(fixture: dict) -> datetime:
    """
    A fixture's kickoff as naive UTC, the form `Prediction.kickoff` stores.

    :param dict fixture: Fixture from API-Football.

    :returns: datetime
    """
    return datetime.fromtimestamp(fixture["fixture"]["timestamp"], timezone.utc).replace(tzinfo=None)


def format_kickoff(kickoff: datetime, tz_name: str) -> str:
    """
    Render a naive UTC kickoff in a user's timezone, ie: `Sat Dec 20, 3:00pm`.

    :param datetime kickoff: Kickoff in naive UTC.
    :param str tz_name: User's preferred IANA timezone.

    :returns: str
    """
    local = pytz.utc.localize(kickoff).astimezone(pytz.timezone(tz_name))
    return local.strftime("%a %b %-d, %-I:%M%p").replace("AM", "am").replace("PM", "pm")


def _matchup(fixture: dict) -> str:
    return f"{fixture['teams']['home']['name']} v {fixture['teams']['away']['name']}"


def _scoreline(fixture: dict, home_goals: int, away_goals: int) -> str:
    return f"{fixture['teams']['home']['name']} {home_goals}-{away_goals} {fixture['teams']['away']['name']}"


def _prediction_scoreline(prediction: Prediction) -> str:
    return f"{prediction.home_team} {prediction.home_goals}-{prediction.away_goals} {prediction.away_team}"


def _utcnow() -> datetime:
    """The current time as naive UTC, matching how kickoffs are stored."""
    return datetime.now(timezone.utc).replace(tzinfo=None)
