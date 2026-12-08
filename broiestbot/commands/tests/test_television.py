"""TVmaze title resolution and Chatango command tests."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from broiestbot.bot import Bot
from broiestbot.commands import television
from tests.aiohttp_mocks import FakeResponse, patch_http_session

MODULE = "broiestbot.commands.television"
BOBS = {
    "id": 107,
    "name": "Bob’s Burgers",
    "network": {"name": "FOX"},
    "_embedded": {
        "nextepisode": {
            "season": 16,
            "number": 5,
            "name": "An Episode",
            "airdate": "2027-01-10",
            "airtime": "20:00",
            "airstamp": "2027-01-11T01:00:00+00:00",
        },
    },
}


@pytest.fixture(autouse=True)
def clear_tvmaze_cache():
    television._CACHE.clear()
    yield
    television._CACHE.clear()


def test_variants_share_a_show_id_and_one_cached_request():
    variants = ["Bob’s Burgers", "bobs burgers", "bobsburgers", "  BOB'S  BURGERS  ", "ＢｏｂｓＢｕｒｇｅｒｓ"]
    with patch_http_session(MODULE, FakeResponse(json_data=BOBS)) as get_session:
        results = [asyncio.run(television.next_tv_episode(title)) for title in variants]

    assert {television.normalize_show_title(title) for title in variants} == {"bobsburgers"}
    assert len(set(results)) == 1
    assert "Bob’s Burgers" in results[0]
    assert "S16E05 · An Episode · Sun Jan 10, 8:00 PM ET on FOX" in results[0]
    assert "https://www.tvmaze.com/shows/107" in results[0]
    get_session.assert_awaited_once()
    assert get_session.return_value.calls[0][1].endswith("/shows/107")
    assert get_session.return_value.calls[0][2]["params"] == (
        ("embed[]", "nextepisode"),
        ("embed[]", "previousepisode"),
    )


def test_search_uses_normalized_exact_title_not_first_provider_hit():
    with patch_http_session(
        MODULE,
        FakeResponse(
            json_data=[{"show": {"id": 100, "name": "Anne"}}, {"show": {"id": 101, "name": "Anne with an E"}}]
        ),
        FakeResponse(json_data={"id": 101, "name": "Anne with an E"}),
    ) as get_session:
        reply = asyncio.run(television.next_tv_episode("ANNE WITH AN E!"))

    assert "<b>Anne with an E</b>" in reply
    assert "No upcoming episode is scheduled" in reply
    assert [call[1].split("api.tvmaze.com")[-1] for call in get_session.return_value.calls] == [
        "/search/shows",
        "/shows/101",
    ]


def test_ambiguous_exact_matches_offer_choices_and_allow_explicit_id():
    search = [
        {"show": {"id": 526, "name": "The Office", "premiered": "2005-03-24"}},
        {"show": {"id": 775, "name": "The Office", "premiered": "2001-07-09"}},
        {"show": {"id": 900, "name": "The Office: Extras"}},
    ]
    with patch_http_session(
        MODULE,
        FakeResponse(json_data=search),
        FakeResponse(json_data={"id": 775, "name": "The Office"}),
    ) as get_session:
        result = asyncio.run(television.next_tv_episode("The Office"))
        detail = asyncio.run(television.next_tv_episode("#775"))

    assert "Which show" in result
    assert "The Office (2005): !next #526" in result
    assert "The Office (2001): !next #775" in result
    assert "Extras" not in result
    assert "https://www.tvmaze.com/shows/775" in detail
    assert get_session.return_value.calls[1][1].endswith("/shows/775")


def test_nonexact_candidate_is_not_silently_selected():
    with patch_http_session(
        MODULE, FakeResponse(json_data=[{"show": {"id": 123, "name": "Different Show"}}])
    ) as get_session:
        reply = asyncio.run(television.next_tv_episode("Typo"))

    assert "Which show did you mean? Different Show: !next #123" == reply
    assert len(get_session.return_value.calls) == 1


def test_special_without_episode_number_escapes_fields_and_uses_web_channel():
    show = {
        "name": "This <Show>",
        "webChannel": {"name": "A & B"},
        "_embedded": {"nextepisode": {"season": 1, "number": None, "name": "<Special>", "airdate": None}},
    }
    with patch_http_session(MODULE, FakeResponse(json_data=show)):
        reply = asyncio.run(television.next_tv_episode("#42"))

    assert "This &lt;Show&gt;" in reply
    assert "&lt;Special&gt; · Air date TBA on A &amp; B" in reply
    assert "S01E" not in reply


@pytest.mark.parametrize(
    ("episode", "expected"),
    [
        # Morning airtime: no zero-padded hour, and the UTC airstamp is converted to Eastern.
        (
            {"airdate": "2027-03-02", "airtime": "09:30", "airstamp": "2027-03-02T14:30:00+00:00"},
            "Tue Mar 2, 9:30 AM ET",
        ),
        # No airtime: TVmaze's midnight-UTC placeholder must not drag the date back to the previous evening.
        ({"airdate": "2026-12-10", "airtime": "", "airstamp": "2026-12-10T00:00:00+00:00"}, "Thu Dec 10 on"),
        ({"airdate": None, "airtime": "", "airstamp": None}, "Air date TBA on"),
    ],
)
def test_upcoming_air_time(episode, expected):
    show = {"name": "Show", "network": {"name": "Net"}, "_embedded": {"nextepisode": {"name": "Ep", **episode}}}
    with patch_http_session(MODULE, FakeResponse(json_data=show)):
        assert expected in asyncio.run(television.next_tv_episode("#1"))


@pytest.mark.parametrize(
    ("status", "extra", "expected"),
    [
        ("Ended", {"ended": "2001-06-25"}, "Ended in 2001, no new episodes (TVmaze doesn't list re-runs)."),
        ("Running", {}, "No next episode announced yet."),
        ("To Be Determined", {}, "Not renewed or cancelled yet, no episodes scheduled."),
        ("In Development", {}, "In development, no episodes scheduled yet."),
        ("Something New", {}, "No upcoming episode is scheduled."),
    ],
)
def test_missing_next_episode_is_explained_by_status(status, extra, expected):
    previous = {"season": 6, "number": 22, "name": "A Friend in Need (2)", "airdate": "2001-06-25"}
    show = {"name": "Xena", "status": status, **extra, "_embedded": {"previousepisode": previous}}
    with patch_http_session(MODULE, FakeResponse(json_data=show)):
        reply = asyncio.run(television.next_tv_episode("#437"))

    assert f"<b>Xena</b>: {expected}" in reply
    if status != "In Development":
        assert "Last aired: S06E22 · A Friend in Need (2) (Jun 25, 2001)." in reply
    assert reply.endswith("TVmaze: https://www.tvmaze.com/shows/437")


def test_ended_show_without_previous_episode_or_end_date():
    with patch_http_session(MODULE, FakeResponse(json_data={"name": "Pilot Only", "status": "Ended"})):
        reply = asyncio.run(television.next_tv_episode("#9"))

    assert "<b>Pilot Only</b>: Ended, no new episodes" in reply
    assert "Last aired" not in reply


@pytest.mark.parametrize("title", [None, "", "?!", "#42x", "#0", "a" * 121])
def test_invalid_input_does_not_call_provider(title):
    with patch_http_session(MODULE) as get_session:
        reply = asyncio.run(television.next_tv_episode(title))

    assert reply.startswith("Usage:")
    get_session.assert_not_awaited()


@pytest.mark.parametrize(
    ("title", "response"),
    [("Not a show", FakeResponse(json_data=[])), ("#42", FakeResponse(status=404))],
)
def test_no_match_is_distinct_from_provider_failure(title, response):
    with patch_http_session(MODULE, response):
        assert "No TVmaze match" in asyncio.run(television.next_tv_episode(title))


@pytest.mark.parametrize("failure", [FakeResponse(status=429), FakeResponse(status=503), TimeoutError()])
def test_failure_is_not_cached(failure):
    with patch_http_session(MODULE, failure, FakeResponse(json_data=BOBS)) as get_session:
        failed = asyncio.run(television.next_tv_episode("bobsburgers"))
        retry = asyncio.run(television.next_tv_episode("bobs burgers"))

    assert "TVmaze is unavailable" in failed
    assert "An Episode" in retry
    assert get_session.await_count == 2


def test_chat_routing_uses_db_command_type_and_sends_html(monkeypatch):
    db_fetch_command = AsyncMock(return_value=SimpleNamespace(type="nexttv", response=None))
    monkeypatch.setattr("broiestbot.bot._db_fetch_command", db_fetch_command)
    room = SimpleNamespace(name="test", send_message=AsyncMock())
    bot = Bot(username="testbot", password="test", rooms=[])

    with patch_http_session(MODULE, FakeResponse(json_data=BOBS)):
        asyncio.run(bot._respond_if_bot_command("!next bobsburgers", room, "test-user"))

    db_fetch_command.assert_awaited_once_with("next")
    room.send_message.assert_awaited_once()
    assert "S16E05" in room.send_message.await_args.args[0]
    assert room.send_message.await_args.kwargs == {"use_html": True}
