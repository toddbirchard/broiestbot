"""`!apiusage`: outbound HTTP requests per host today, to keep an eye on paid API quotas."""

from html import escape

from emoji import emojize

from broiestbot.data.usage import http_usage, usage_day
from config import HTTP_USAGE_DISPLAY_LIMIT, HTTP_USAGE_HOST_LABELS

from .activity import REDIS_UNAVAILABLE_RESPONSE


async def api_usage() -> str:
    """
    Today's (UTC) request counts per host, busiest first.

    :returns: str
    """
    day = usage_day()
    counts = await http_usage(day)
    if counts is None:
        return REDIS_UNAVAILABLE_RESPONSE
    if not counts:
        return emojize(":bar_chart: no API calls yet today (UTC)", language="en")
    busiest = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:HTTP_USAGE_DISPLAY_LIMIT]
    lines = [f"{escape(HTTP_USAGE_HOST_LABELS.get(host, host))}: {count:,}" for host, count in busiest]
    header = f":bar_chart: <b>API calls today</b> ({day} UTC, {sum(counts.values()):,} total)"
    return emojize("\n".join([f"\n\n{header}", *lines]), language="en")
