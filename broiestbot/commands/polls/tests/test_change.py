"""Tests for the change-or-stay poll: opening, voting, and closing with results."""

from unittest.mock import patch

import pytest
from redis.exceptions import RedisError

from broiestbot.commands.polls import change
from broiestbot.commands.polls.change import (
    change_or_stay_vote,
    close_change_poll,
    completed_poll_results,
    get_live_poll_results,
    live_poll_results,
    open_key,
    poll_key,
    time_remaining,
)
from config import CHANGE_POLL_DURATION, CHANGE_POLL_EXPIRY_GRACE

ROOM = "__pytest_room__"
OTHER_ROOM = "__pytest_other_room__"
NOW = 1_700_000_000


@pytest.fixture
def redis(redis_mock):
    """Point the poll module at the in-memory Redis, with the clock frozen at `NOW`."""
    with patch.object(change, "r", redis_mock), patch.object(change, "time", return_value=NOW):
        yield redis_mock


# Opening a poll
# -------------------------------------------------


def test_first_vote_opens_the_poll(redis):
    """The vote which opens a poll is the one told to schedule its close."""
    reply, started = change_or_stay_vote("alice", "change", ROOM)
    assert started == NOW + CHANGE_POLL_DURATION
    assert "just started a poll" in reply
    assert redis.get(open_key(ROOM)) == str(NOW + CHANGE_POLL_DURATION)
    assert redis.hgetall(poll_key(ROOM)) == {"alice": "change"}


def test_later_votes_join_without_reopening(redis):
    """Only the first vote opens the poll, so only one closing timer is ever scheduled."""
    change_or_stay_vote("alice", "change", ROOM)
    reply, started = change_or_stay_vote("bob", "stay", ROOM)
    assert started is None
    assert "just started" not in reply
    assert live_poll_results(ROOM) == (["alice"], ["bob"])


def test_keys_outlive_the_poll_only_as_a_safety_net(redis):
    """The TTL runs past the poll's end, so the timer (not expiry) is what closes it."""
    change_or_stay_vote("alice", "change", ROOM)
    ttl = CHANGE_POLL_DURATION + CHANGE_POLL_EXPIRY_GRACE
    assert redis.ttls[open_key(ROOM)] == ttl
    assert redis.ttls[poll_key(ROOM)] == ttl


def test_opening_clears_votes_from_a_poll_that_was_never_closed(redis):
    """Votes orphaned by a restart mid-poll must not leak into the next poll."""
    redis.hsetnx(poll_key(ROOM), "ghost", "stay")
    change_or_stay_vote("alice", "change", ROOM)
    assert redis.hgetall(poll_key(ROOM)) == {"alice": "change"}


# Voting
# -------------------------------------------------


def test_a_user_votes_once(redis):
    """A second vote is refused, and can't flip the first."""
    change_or_stay_vote("alice", "change", ROOM)
    reply, started = change_or_stay_vote("alice", "stay", ROOM)
    assert started is None
    assert "already voted" in reply
    assert redis.hgetall(poll_key(ROOM)) == {"alice": "change"}


def test_the_poll_opener_cannot_vote_twice(redis):
    """The opening vote goes through the pipeline path; it must still count as having voted."""
    change_or_stay_vote("alice", "change", ROOM)
    reply, _ = change_or_stay_vote("alice", "change", ROOM)
    assert "already voted" in reply


def test_polls_are_kept_per_room(redis):
    """A poll in one room is invisible to, and can't be voted on from, another."""
    change_or_stay_vote("alice", "change", ROOM)
    _, started = change_or_stay_vote("bob", "stay", OTHER_ROOM)
    assert started == NOW + CHANGE_POLL_DURATION
    assert live_poll_results(ROOM) == (["alice"], [])
    assert live_poll_results(OTHER_ROOM) == ([], ["bob"])


def test_countdown_reads_the_poll_end(redis):
    change_or_stay_vote("alice", "change", ROOM)
    assert time_remaining(ROOM) == CHANGE_POLL_DURATION
    with patch.object(change, "time", return_value=NOW + 45):
        assert time_remaining(ROOM) == CHANGE_POLL_DURATION - 45
    with patch.object(change, "time", return_value=NOW + CHANGE_POLL_DURATION + 5):
        assert time_remaining(ROOM) == 0


def test_countdown_without_a_poll_is_zero(redis):
    assert time_remaining(ROOM) == 0


def test_redis_failure_answers_in_chat_and_schedules_nothing(redis):
    with patch.object(redis, "set", side_effect=RedisError("down")):
        reply, started = change_or_stay_vote("alice", "change", ROOM)
    assert started is None
    assert "strugglin with polls" in reply


def test_live_results_summarize_the_open_poll(redis):
    change_or_stay_vote("alice", "change", ROOM)
    change_or_stay_vote("bob", "stay", ROOM)
    summary = get_live_poll_results("carol", ROOM)
    assert "<b>1 votes</b> (alice)" in summary
    assert "<b>1 votes</b> (bob)" in summary


def test_live_results_without_a_poll(redis):
    assert "no change-or-stay poll currently live" in get_live_poll_results("carol", ROOM)


# Closing
# -------------------------------------------------


def test_closing_returns_results_and_deletes_the_poll(redis):
    change_or_stay_vote("alice", "change", ROOM)
    change_or_stay_vote("bob", "change", ROOM)
    change_or_stay_vote("carol", "stay", ROOM)
    results = close_change_poll(ROOM)
    assert "voted to <b>CHANGE!</b>" in results
    assert "(alice, bob)" in results and "(carol)" in results
    assert redis.get(open_key(ROOM)) is None
    assert redis.hgetall(poll_key(ROOM)) == {}


def test_a_vote_after_closing_opens_a_fresh_poll(redis):
    """Once closed, the next vote starts over rather than joining the finished poll."""
    change_or_stay_vote("alice", "change", ROOM)
    close_change_poll(ROOM)
    _, started = change_or_stay_vote("alice", "stay", ROOM)
    assert started == NOW + CHANGE_POLL_DURATION
    assert live_poll_results(ROOM) == ([], ["alice"])


def test_closing_an_empty_poll_posts_nothing(redis):
    assert close_change_poll(ROOM) is None


def test_closing_one_room_leaves_the_other_open(redis):
    change_or_stay_vote("alice", "change", ROOM)
    change_or_stay_vote("bob", "stay", OTHER_ROOM)
    close_change_poll(ROOM)
    assert live_poll_results(OTHER_ROOM) == ([], ["bob"])


# Results
# -------------------------------------------------


def test_change_verdict_mentions_every_special_user():
    """Each special user gets their own `@`, rather than `'@ '.join`'s `alice@ bob`."""
    with patch.object(change, "CHATANGO_SPECIAL_USERS", ["dj", "producer"]):
        results = completed_poll_results(["alice", "bob"], ["carol"])
    assert "@dj @producer" in results


def test_stay_verdict():
    assert "voted to <b>STAY!</b>" in completed_poll_results(["alice"], ["bob", "carol"])


def test_tied_poll_is_a_stalemate():
    assert "STALEMATE" in completed_poll_results(["alice"], ["bob"])


def test_stale_timer_cannot_close_new_poll(redis):
    _, deadline = change_or_stay_vote("alice", "change", ROOM)
    assert close_change_poll(ROOM, deadline - 1) is None
    assert live_poll_results(ROOM) == (["alice"], [])
    with patch.object(change, "time", return_value=deadline):
        reply, _ = change_or_stay_vote("bob", "stay", ROOM)
    assert "ended" in reply
    assert "alice" in close_change_poll(ROOM, deadline)


def test_racing_openers_keep_both_votes(redis):
    original = redis.pipeline
    first = original()
    execute = first.execute

    def interleave():
        if redis.get(open_key(ROOM)) is None:
            assert change_or_stay_vote("bob", "stay", ROOM)[1]
        return execute()

    first.execute = interleave
    with patch.object(redis, "pipeline", side_effect=[first, original()]):
        assert change_or_stay_vote("alice", "change", ROOM)[1] is None
    assert live_poll_results(ROOM) == (["alice"], ["bob"])
