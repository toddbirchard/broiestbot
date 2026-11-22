"""Conduct a chat poll whether to 'change or stay'.

A poll lives in two Redis keys per room:

- `changeorstay:<room>:open` — exists while the poll is open. It is claimed with `SET NX`, so
  exactly one vote is ever told it started the poll (and so exactly one closing timer is
  scheduled), and its value is the epoch second voting ends, which the countdowns read.
- `changeorstay:<room>` — a hash of voter -> vote. `HSETNX` makes "one vote per user" atomic,
  where the old read-modify-write of comma-joined names could drop concurrent votes.

Closing is driven by the bot, not by Redis: the vote which starts a poll tells `Bot` to schedule
`close_change_poll` `CHANGE_POLL_DURATION` seconds later, which reads and deletes both keys in one
transaction and returns the results for the bot to post. Both keys carry a TTL a little past the
poll's end purely as a safety net, so a restart mid-poll can't leave a poll open forever.
"""

from time import time
from typing import Dict, List, Optional, Tuple, cast

from emoji import emojize
from logger import LOGGER
from redis.exceptions import RedisError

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


def change_or_stay_vote(user_name: str, vote: str, room_name: str) -> Tuple[str, bool]:
    """
    Conduct a room-wide vote whether to 'change or stay'.
    Each user may cast a single vote, with the results posted once the poll closes.

    :param str user_name: Name of user submitting a vote.
    :param str vote: User's submitted vote (either 'change' or 'stay').
    :param str room_name: Chatango room the vote was cast in.

    :returns: Tuple[str, bool] The reply to post, and whether this vote opened a new poll — in
        which case the caller must schedule `close_change_poll` to post its results.
    """
    try:
        started, accepted = submit_user_vote(user_name, vote, room_name)
        if not accepted:
            return (
                emojize(
                    f":warning: <b>pls @{user_name} u already voted</b> :warning:\n \
                    :hourglass_not_done: Voting ends in <i>{time_remaining(room_name)} seconds</i>.",
                    language="en",
                ),
                False,
            )
        return poll_announcement(user_name, vote, room_name, started), started
    except RedisError as e:
        LOGGER.exception(f"RedisError while saving 'change or stay' vote from @{user_name}: {e}")
        return (
            emojize(f":warning: my b @{user_name}, broughbert is strugglin with polls atm :warning:", language="en"),
            False,
        )
    except Exception as e:
        LOGGER.exception(f"Unexpected error while saving 'change or stay' vote from @{user_name}: {e}")
        return (
            emojize(f":warning: my b @{user_name}, broughbert just broke like a littol BITCH :warning:", language="en"),
            False,
        )


def submit_user_vote(user_name: str, vote: str, room_name: str) -> Tuple[bool, bool]:
    """
    Add a user's vote to the room's poll, opening a new poll if none is live.

    :param str user_name: Name of user submitting a vote.
    :param str vote: User's submitted vote (either 'change' or 'stay').
    :param str room_name: Chatango room the vote was cast in.

    :raises RedisError: If Redis can't be reached; the caller answers in chat.

    :returns: Tuple[bool, bool] Whether this vote opened the poll, and whether it was counted
        (False when the user had already voted).
    """
    ttl = CHANGE_POLL_DURATION + CHANGE_POLL_EXPIRY_GRACE
    ends_at = int(time()) + CHANGE_POLL_DURATION
    started = bool(r.set(open_key(room_name), ends_at, nx=True, ex=ttl))
    if started:
        # Clear any votes left behind by a poll which was never closed (e.g. a restart mid-poll),
        # so they can't leak into this one.
        pipe = r.pipeline(transaction=True)
        pipe.delete(poll_key(room_name))
        pipe.hsetnx(poll_key(room_name), user_name, vote)
        pipe.expire(poll_key(room_name), ttl)
        pipe.execute()
        return True, True
    return False, bool(r.hsetnx(poll_key(room_name), user_name, vote))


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


def close_change_poll(room_name: str) -> Optional[str]:
    """
    Close the room's poll and render its results.

    The votes are read and both keys deleted in one transaction, so a vote can't land between
    the count and the close. A vote arriving after the close finds no open poll and starts a new
    one, with its own timer.

    :param str room_name: Chatango room whose poll is closing.

    :returns: Optional[str] The results to post, or None if the poll held no votes.
    """
    pipe = r.pipeline(transaction=True)
    pipe.hgetall(poll_key(room_name))
    pipe.delete(poll_key(room_name), open_key(room_name))
    votes, _ = pipe.execute()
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
