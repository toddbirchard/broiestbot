"""Tests for `!tldr` and `!wrapped` (`broiestbot/commands/chatstats.py`)."""

import asyncio
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from broiestbot.commands import chatstats
from broiestbot.commands.chatstats import (
    ChatLine,
    build_transcript,
    busiest_local_hour,
    count_words_and_mentions,
    format_hour,
    select_tldr_window,
    tldr_recap,
)
from config import (
    TLDR_COOLDOWN_SECONDS,
    TLDR_DEFAULT_MESSAGES,
    TLDR_MAX_LOOKBACK_HOURS,
    TLDR_MIN_MESSAGES,
)

START = datetime(2026, 12, 18, 12, 0, 0)


def _lines(count, user="chatter", start=START, step=timedelta(minutes=1), prefix="msg"):
    return [ChatLine(user, f"{prefix} {i}", start + step * i) for i in range(count)]


@pytest.fixture(autouse=True)
def _reset_cooldowns():
    chatstats._TLDR_LAST_RUN.clear()
    yield
    chatstats._TLDR_LAST_RUN.clear()


# --- window selection -------------------------------------------------------------------------


def test_recent_speaker_gets_only_what_came_after_their_last_message():
    before = _lines(50, prefix="before")
    own = ChatLine("todd", "brb", START + timedelta(minutes=51))
    missed = _lines(TLDR_MIN_MESSAGES + 5, start=START + timedelta(minutes=52), prefix="missed")
    window = select_tldr_window(before + [own] + missed, "todd")
    assert window == missed


def test_username_match_ignores_case():
    own = ChatLine("Todd", "brb", START)
    missed = _lines(TLDR_MIN_MESSAGES, start=START + timedelta(minutes=1))
    assert select_tldr_window([own] + missed, "todd") == missed


def test_short_gap_since_speaking_falls_back_to_default_window():
    """Asking for a recap a few messages after speaking still gets a recap, not three lines."""
    before = _lines(TLDR_DEFAULT_MESSAGES + 50, prefix="before")
    own = ChatLine("todd", "lol", START + timedelta(hours=5))
    missed = _lines(3, start=START + timedelta(hours=5, minutes=1), prefix="missed")
    window = select_tldr_window(before + [own] + missed, "todd")
    assert len(window) == TLDR_DEFAULT_MESSAGES
    assert window[-1] == missed[-1]


def test_stale_last_message_falls_back_to_default_window():
    own = ChatLine("todd", "night", START)
    missed = _lines(
        TLDR_DEFAULT_MESSAGES + 10, start=START + timedelta(hours=TLDR_MAX_LOOKBACK_HOURS + 1), prefix="missed"
    )
    window = select_tldr_window([own] + missed, "todd")
    assert window == missed[-TLDR_DEFAULT_MESSAGES:]


def test_never_spoke_gets_default_window():
    lines = _lines(TLDR_DEFAULT_MESSAGES + 10)
    assert select_tldr_window(lines, "todd") == lines[-TLDR_DEFAULT_MESSAGES:]


def test_commands_and_bots_are_left_out():
    lines = [
        ChatLine("chatter", "real talk", START),
        ChatLine("chatter", "!fixtures", START),
        ChatLine("BroiestBot", "bot reply", START),
        ChatLine("acleebot", "another bot reply", START),
    ]
    assert select_tldr_window(lines, "todd") == [lines[0]]


def test_broiestbro_is_a_regular_chatter():
    """`broiestbro` was taken off `CHATANGO_BOTS`, so what it says belongs in the recap."""
    lines = [
        ChatLine("chatter", "real talk", START),
        ChatLine("broiestbro", "bro talk", START),
    ]
    assert select_tldr_window(lines, "todd") == lines


def test_an_older_own_message_is_not_used_when_a_newer_one_exists():
    """Only the caller's most recent message marks where they left off."""
    first = ChatLine("todd", "hi", START)
    middle = _lines(TLDR_MIN_MESSAGES + 5, start=START + timedelta(minutes=1), prefix="middle")
    latest = ChatLine("todd", "brb", START + timedelta(minutes=40))
    missed = _lines(TLDR_MIN_MESSAGES, start=START + timedelta(minutes=41), prefix="missed")
    assert select_tldr_window([first] + middle + [latest] + missed, "todd") == missed


# --- transcript -------------------------------------------------------------------------------


def test_transcript_renders_oldest_first():
    lines = [ChatLine("a", "one", START), ChatLine("b", "two\nlines", START)]
    assert build_transcript(lines) == "a: one\nb: two lines"


def test_transcript_drops_oldest_lines_to_fit_budget():
    lines = [ChatLine("a", "x" * 50, START), ChatLine("b", "newest", START)]
    assert build_transcript(lines, max_chars=20) == "b: newest"


# --- tldr_recap -------------------------------------------------------------------------------


def test_recap_sends_transcript_to_llm_and_tags_the_caller():
    lines = _lines(30)
    with (
        patch.object(chatstats, "_fetch_recent_chat_lines", AsyncMock(return_value=lines)),
        patch.object(chatstats, "ask_llm", AsyncMock(return_value="\n\n\n<ul><li>stuff</li></ul>")) as ask,
    ):
        reply = asyncio.run(tldr_recap("room-a", "todd"))
    prompt, user_name, room_name = ask.call_args.args
    assert (user_name, room_name) == ("todd", "room-a")
    assert "chatter: msg 0" in prompt and "chatter: msg 29" in prompt
    assert reply.startswith("@todd") and "<li>stuff</li>" in reply


def test_recap_is_rate_limited_per_room():
    lines = _lines(30)
    with (
        patch.object(chatstats, "_fetch_recent_chat_lines", AsyncMock(return_value=lines)),
        patch.object(chatstats, "ask_llm", AsyncMock(return_value="summary")) as ask,
    ):
        asyncio.run(tldr_recap("room-a", "todd"))
        second = asyncio.run(tldr_recap("room-a", "someone"))
        asyncio.run(tldr_recap("room-b", "todd"))
    assert "scroll up" in second
    assert ask.await_count == 2


def test_cooldown_lapses(monkeypatch):
    chatstats._TLDR_LAST_RUN["room-a"] = chatstats.time.monotonic() - TLDR_COOLDOWN_SECONDS - 1
    assert chatstats._tldr_cooling_down_for("room-a") == 0


def test_failed_llm_call_does_not_start_cooldown():
    with (
        patch.object(chatstats, "_fetch_recent_chat_lines", AsyncMock(return_value=_lines(30))),
        patch.object(chatstats, "ask_llm", AsyncMock(return_value=None)),
    ):
        assert asyncio.run(tldr_recap("room-a", "todd")) is None
    assert "room-a" not in chatstats._TLDR_LAST_RUN


def test_empty_room_skips_llm():
    with (
        patch.object(chatstats, "_fetch_recent_chat_lines", AsyncMock(return_value=[])),
        patch.object(chatstats, "ask_llm", AsyncMock()) as ask,
    ):
        reply = asyncio.run(tldr_recap("room-a", "todd"))
    ask.assert_not_called()
    assert "nothing to recap" in reply


def test_unreadable_logs_reply_with_warning():
    with (
        patch.object(chatstats, "_fetch_recent_chat_lines", AsyncMock(return_value=None)),
        patch.object(chatstats, "ask_llm", AsyncMock()) as ask,
    ):
        reply = asyncio.run(tldr_recap("room-a", "todd"))
    ask.assert_not_called()
    assert "couldn't read" in reply


# --- wrapped helpers --------------------------------------------------------------------------


def test_words_skip_stopwords_links_commands_and_mentions():
    messages = [
        "pool kek pool the and",
        "check https://example.com/pool pool",
        "!fixtures pool pool pool",
        "@moorepark kek",
        "@MooRePark @broiestbot @todd city",
    ]
    words, mentions = count_words_and_mentions(messages, exclude_mentions={"Todd"})
    assert words[0] == ("pool", 3)
    assert ("kek", 2) in words
    assert all(word not in {"the", "and", "https", "moorepark"} for word, _ in words)
    assert mentions == [("moorepark", 2)]


def test_busiest_hour_is_shifted_into_user_timezone():
    counts = [(1, 10), (20, 50), (None, 99)]
    assert busiest_local_hour(counts, "UTC") == 20
    london = busiest_local_hour(counts, "Europe/London")
    assert london in (20, 21)  # GMT or BST, depending on when the test runs
    new_york = busiest_local_hour(counts, "America/New_York")
    assert new_york in (15, 16)


def test_busiest_hour_without_data():
    assert busiest_local_hour([], "UTC") is None


@pytest.mark.parametrize("hour, expected", [(0, "12am"), (9, "9am"), (12, "12pm"), (21, "9pm")])
def test_format_hour(hour, expected):
    assert format_hour(hour) == expected


def test_simultaneous_recaps_share_room_budget():
    async def read(*args):
        await asyncio.sleep(0)
        return _lines(10)

    async def run():
        await asyncio.gather(*(tldr_recap("room", str(i)) for i in range(5)), tldr_recap("another", "todd"))

    with (
        patch.object(chatstats, "_fetch_recent_chat_lines", read),
        patch.object(chatstats, "ask_llm", AsyncMock(return_value="ok")) as ask,
    ):
        asyncio.run(run())
        assert ask.await_count == 2
        assert not chatstats._TLDR_PENDING


def test_wrapped_filter_excludes_bot_and_command_messages():
    from sqlalchemy import create_engine, select

    from database.models import Chat

    with create_engine("sqlite://").begin() as db:
        Chat.__table__.create(db)
        db.execute(
            Chat.__table__.insert(),
            [
                dict(username=name, room="test", message=msg, created_at=START)
                for name, msg in [("BroiestBot", "bot"), ("alice", "!command"), ("alice", "  !music"), ("bob", "hello")]
            ],
        )
        rows = db.scalars(select(Chat.message).where(*chatstats._wrapped_filters("test", START)))
        assert list(rows) == ["hello"]
