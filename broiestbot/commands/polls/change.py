"""Conduct a chat poll whether to 'change or stay'.

A poll lives in two Redis keys per room:

- A watched deadline identifies the active poll. A transaction opens it and installs the first vote.
- A hash stores one vote per user. A stale timer cannot close a newer poll.

Closing is driven by the bot, not by Redis: the vote which starts a poll tells `Bot` to schedule
`close_change_poll` `CHANGE_POLL_DURATION` seconds later, which reads and deletes both keys in one
transaction and returns the results for the bot to post. Both keys carry a TTL a little past the
poll's end purely as a safety net, so a restart mid-poll can't leave a poll open forever.
"""

from time import time
from typing import Dict, List, Optional, Tuple, cast

from emoji import emojize
from logger import LOGGER
from redis.exceptions import RedisError, WatchError

from clients import r
from config import (
    CHANGE_POLL_DURATION,
    CHANGE_POLL_EXPIRY_GRACE,
    CHATANGO_SPECIAL_USERS,
)


def poll_key(room_name: str) -> str:
    """Redis hash of voter -> vote for a room's poll."""
    return f"changeorstay:{room_name}"


def open_key(room_name: str) -> str:
    """Redis key which exists while a room's poll is open, holding the epoch second it ends."""
    return f"{poll_key(room_name)}:open"


def change_or_stay_vote(user_name: str, vote: str, room_name: str) -> Tuple[str, Optional[int]]:
    """
    Conduct a room-wide vote whether to 'change or stay'.
    Each user may cast a single vote, with the results posted once the poll closes.

    :param str user_name: Name of user submitting a vote.
    :param str vote: User's submitted vote (either 'change' or 'stay').
    :param str room_name: Chatango room the vote was cast in.

    :returns: The reply and the deadline if this vote opened a new poll, in
        which case the caller must schedule `close_change_poll` to post its results.
    """
    try:
        deadline, accepted = submit_user_vote(user_name, vote, room_name)
        if accepted is None:
            return f"@{user_name} voting has ended, waiting for results", None
        if not accepted:
            return (
                emojize(
                    f":warning: <b>pls @{user_name} u already voted</b> :warning:\n \
                    :hourglass_not_done: Voting ends in <i>{time_remaining(room_name)} seconds</i>.",
                    language="en",
                ),
                None,
            )
        try:
            return poll_announcement(user_name, vote, room_name, deadline is not None), deadline
        except RedisError:
            # A failed tally read must not lose the only closing timer.
            LOGGER.warning(f"Could not read poll standings in {room_name}")
            return f"@{user_name} vote recorded", deadline
    except RedisError as e:
        LOGGER.exception(f"RedisError while saving 'change or stay' vote from @{user_name}: {e}")
        return (
            emojize(f":warning: my b @{user_name}, broughbert is strugglin with polls atm :warning:", language="en"),
            None,
        )
    except Exception as e:
        LOGGER.exception(f"Unexpected error while saving 'change or stay' vote from @{user_name}: {e}")
        return (
            emojize(f":warning: my b @{user_name}, broughbert just broke like a littol BITCH :warning:", language="en"),
            None,
        )


def submit_user_vote(user_name: str, vote: str, room_name: str) -> Tuple[Optional[int], Optional[bool]]:
    """Atomically open a poll or vote in the same poll we observed.

    :returns: Deadline for the opener only, and acceptance (None if voting has ended).
    """
    ttl = CHANGE_POLL_DURATION + CHANGE_POLL_EXPIRY_GRACE
    marker, votes = open_key(room_name), poll_key(room_name)
    with r.pipeline() as pipe:
        while True:
            try:
                pipe.watch(marker)
                current = pipe.get(marker)
                now = int(time())
                if current is not None and int(current) <= now:
                    return None, None
                pipe.multi()
                if current is None:
                    deadline = now + CHANGE_POLL_DURATION
                    pipe.set(marker, deadline, ex=ttl)
                    pipe.delete(votes)
                    pipe.hsetnx(votes, user_name, vote)
                    pipe.expire(votes, ttl)
                    pipe.execute()
                    return deadline, True
                pipe.hsetnx(votes, user_name, vote)
                return None, bool(pipe.execute()[0])
            except WatchError:
                continue


def time_remaining(room_name: str) -> int:
    """
    Seconds until the room's poll closes.

    :param str room_name: Chatango room to check.

    :returns: int Seconds left, or 0 if no poll is open.
    """
    ends_at = cast(Optional[str], r.get(open_key(room_name)))
    if not ends_at:
        return 0
    return max(0, int(ends_at) - int(time()))


def get_live_poll_results(user_name: str, room_name: str) -> str:
    """
    Summarize the status of the room's live poll (if one exists).

    :param str user_name: Name of user requesting poll results.
    :param str room_name: Chatango room to summarize.

    :returns: str
    """
    change_votes, stay_votes = live_poll_results(room_name)
    if change_votes or stay_votes:
        response = f"\n\n:television: <b>CHANGE OR STAY</b>\n \
                    :hourglass_not_done: Voting ends in <i>{time_remaining(room_name)} seconds</i>.\n\n"
        response += vote_tally(change_votes, stay_votes)
        return emojize(response, language="en")
    return emojize(f":warning: sry @{user_name}, no change-or-stay poll currently live :warning:", language="en")


def live_poll_results(room_name: str) -> Tuple[List[str], List[str]]:
    """
    Get the room's live poll results.

    :param str room_name: Chatango room to read.

    :returns: Tuple[List[str], List[str]] Users who voted to change, and users who voted to stay.
    """
    # `r` is created with `decode_responses=True`, so hash values come back as `str`.
    return split_votes(cast(Dict[str, str], r.hgetall(poll_key(room_name))))


def split_votes(votes: Dict[str, str]) -> Tuple[List[str], List[str]]:
    """
    Split a voter -> vote mapping into each side's voters, in the order they voted.

    :param Dict[str, str] votes: Voter -> vote, as stored in the poll hash.

    :returns: Tuple[List[str], List[str]] Users who voted to change, and users who voted to stay.
    """
    change_votes = [user for user, vote in votes.items() if vote == "change"]
    stay_votes = [user for user, vote in votes.items() if vote == "stay"]
    return change_votes, stay_votes


def vote_tally(change_votes: List[str], stay_votes: List[str]) -> str:
    """
    Render each side's vote count and voters.

    :param List[str] change_votes: Users who voted to change.
    :param List[str] stay_votes: Users who voted to stay.

    :returns: str
    """
    change_names = f" ({', '.join(change_votes)})" if change_votes else ""
    stay_names = f" ({', '.join(stay_votes)})" if stay_votes else ""
    return (
        f":shuffle_tracks_button: !CHANGE: <b>{len(change_votes)} votes</b>{change_names}\n"
        f":stop_button: !STAY: <b>{len(stay_votes)} votes</b>{stay_names}"
    )


def poll_announcement(user_name: str, vote: str, room_name: str, started: bool) -> str:
    """
    Acknowledge a vote with the poll's standing.

    :param str user_name: Name of user submitting a vote.
    :param str vote: User's submitted vote (either 'change' or 'stay').
    :param str room_name: Chatango room the vote was cast in.
    :param bool started: Whether this vote opened the poll.

    :returns: str
    """
    change_votes, stay_votes = live_poll_results(room_name)
    action = "just started a poll and voted" if started else "voted"
    response = f"\n\n \
        :television: <b>CHANGE OR STAY</b>\n \
        @{user_name} {action} to <i>{vote}</i>.\n \
        :hourglass_not_done: Voting ends in <b>{time_remaining(room_name)} seconds</b>\n \
        --------------\n"
    response += vote_tally(change_votes, stay_votes)
    return emojize(response, language="en")


def close_change_poll(room_name: str, deadline: Optional[int] = None) -> Optional[str]:
    """
    Close the room's poll and render its results.

    The votes are read and both keys deleted in one transaction, so a vote can't land between
    the count and the close. A vote arriving after the close finds no open poll and starts a new
    one, with its own timer.

    :param str room_name: Chatango room whose poll is closing.

    :returns: Optional[str] The results to post, or None if the poll held no votes.
    """
    with r.pipeline() as pipe:
        try:
            pipe.watch(open_key(room_name))
            current = pipe.get(open_key(room_name))
            if current is None or (deadline is not None and int(current) != deadline):
                return None
            pipe.multi()
            pipe.hgetall(poll_key(room_name))
            pipe.delete(poll_key(room_name), open_key(room_name))
            votes, _ = pipe.execute()
        except WatchError:
            return None
    if not votes:
        return None
    return completed_poll_results(*split_votes(cast(Dict[str, str], votes)))


def completed_poll_results(change_votes: List[str], stay_votes: List[str]) -> str:
    """
    Render a closed poll's verdict.

    :param List[str] change_votes: Users who voted to change.
    :param List[str] stay_votes: Users who voted to stay.

    :returns: str
    """
    response = "\n\n:television: <b>CHANGE OR STAY RESULTS!!!</b>\n"
    if len(change_votes) > len(stay_votes):
        mentions = " ".join(f"@{user}" for user in CHATANGO_SPECIAL_USERS)
        response += f"Chat has voted to <b>CHANGE!</b> {mentions}\n"
    elif len(change_votes) < len(stay_votes):
        response += "Chat has voted to <b>STAY!</b> Don't touch that dial!\n"
    else:
        response += "Poll ended in a <i>STALEMATE!</i>\nAAAAAA IDK HOW TO HANDOL THIS!!\n"
    response += vote_tally(change_votes, stay_votes)
    return emojize(response, language="en")
