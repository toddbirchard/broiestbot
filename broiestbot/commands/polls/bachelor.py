"""Count Bachelor clichés and contributors for the current Monday episode."""

from datetime import datetime
from html import escape

from emoji import emojize
from logger import LOGGER
from redis.exceptions import RedisError

from clients import r
from config import TIMEZONE_US_EASTERN


def bach_gang_counter(user_name: str, phrase: str) -> str:
    """Record one report per call. Both counters expire at the end of the show."""
    now = datetime.now(tz=TIMEZONE_US_EASTERN)
    if now.weekday() != 0 or not 20 <= now.hour < 22:
        return ""
    end = int(now.replace(hour=22, minute=0, second=0, microsecond=0).timestamp())
    key = f"bachcount:{now.date()}"
    phrase = phrase.strip().casefold()
    try:
        with r.pipeline(transaction=True) as pipe:
            pipe.hincrby(key, "phrase:" + phrase, 1)
            pipe.hincrby(key, "user:" + user_name, 1)
            pipe.expireat(key, end)
            pipe.hgetall(key)
            count, _, _, entries = pipe.execute()
    except RedisError:
        LOGGER.exception("Failed to update Bachelor counts")
        return emojize(f":warning: couldn't count that one @{user_name} :warning:", language="en")
    users = {name[5:]: int(n) for name, n in entries.items() if name.startswith("user:")}
    contributors = ", ".join(f"{escape(name)} ({n})" for name, n in sorted(users.items()))
    return emojize(
        f"\n\n:man_in_tuxedo_light_skin_tone: :woman_with_veil_light_skin_tone: <b>BACH GANG IS IN SESSION!</b>\n"
        f"{escape(phrase)} ({count})\n:bust_in_silhouette: {contributors}\n:input_numbers: {sum(users.values())}",
        language="en",
    )
