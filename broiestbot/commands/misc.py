"""Miscellaneous utility commands."""

from calendar import day_name
from datetime import datetime, time, timedelta
from math import floor
from typing import Optional

import pytz
from emoji import emojize
from http_client import get_http_session
from logger import LOGGER
from pytz import BaseTzInfo

from broiestbot.data.timezones import get_preferred_timezone
from clients import sms
from config import (
    CHATANGO_SPECIAL_USERS,
    COVID_API_ENDPOINT,
    RAPID_API_KEY,
    TIMEZONE_US_EASTERN,
    TWILIO_PHONE_NUMBERS,
    TWILIO_SENDER_PHONE,
)

#: The two daily 4:20s, as wall-clock times in whichever timezone the requester lives in.
BLAZE_TIMES = (time(4, 20), time(16, 20))

#: How long "it's exactly 4:20" stays true once it arrives.
BLAZE_WINDOW = timedelta(seconds=59)


def _next_blaze_time(now: datetime, tz: BaseTzInfo) -> datetime:
    """
    Find the next 4:20 at or after `now` in `tz`, or the one already underway.

    Each candidate is localized from its own date rather than built by `replace()` on `now`, which
    would carry `now`'s UTC offset across a daylight-saving switch and land an hour wide.

    :param datetime now: Current time, aware and in `tz`.
    :param BaseTzInfo tz: Requester's timezone.

    :returns: datetime
    """
    for day_offset in (0, 1):
        day = (now + timedelta(days=day_offset)).date()
        for wall_time in BLAZE_TIMES:
            candidate = tz.localize(datetime.combine(day, wall_time))
            if now < candidate + BLAZE_WINDOW:
                return candidate
    raise RuntimeError("No 4:20 within the next two days")  # unreachable: tomorrow's 4:20am always qualifies


async def blaze_time_remaining(room: str, username: str) -> str:
    """
    Calculate remaining time until everybody's favorite time, in the requester's own timezone.

    The timezone is resolved by `get_preferred_timezone`, the same rules fixture start times follow.

    :param str room: Chatango room in which command was triggered.
    :param str username: Chatango user who triggered the command.

    :returns: str
    """
    tz = pytz.timezone(await get_preferred_timezone(room, username))
    now = datetime.now(tz).replace(microsecond=0)
    blaze_time = _next_blaze_time(now, tz)
    if blaze_time <= now:
        return emojize(
            ":herb: :fire: HOLY FUCK IT'S EXACTLY 420!!! BLAZE IT BITCHHHHHHHCAWWHHHHHH :cigarette: :kissing_face_with_closed_eyes: :dashing_away:",
            language="en",
        )
    minutes, seconds = divmod(int((blaze_time - now).total_seconds()), 60)
    hours, minutes = divmod(minutes, 60)
    return emojize(
        f":herb: :fire: {hours} hours, {minutes:02} minutes, & {seconds:02} seconds until 4:20 {blaze_time:%Z} "
        ":smoking: :kissing_face_with_closed_eyes: :dashing_away:",
        language="en",
    )


def nontent_time_remaining(user_name: str) -> str:
    """
    Calculate remaining time until EAFC nontent is released.

    :param str user_name: Username of the user requesting the time remaining.

    :returns: str
    """
    now = datetime.now(tz=TIMEZONE_US_EASTERN)
    nontent_time = now.replace(hour=13, minute=0, second=0)
    if nontent_time.today().weekday() == 4 and nontent_time <= now < nontent_time + timedelta(seconds=59):
        return "\n\n⚽️🔥💯😁 OMFG EAFC <b>CONTENT</b> JUST DROPPED! CMON DEGENS LETS FOOKIN GRIND THIS PROMO AHHHHH! 😁💯🔥⚽️ \
                \n\n https://www.futbin.com/home-tab/new-players"
    elif nontent_time <= now < nontent_time + timedelta(seconds=59):
        return "\n\n⚽️🚫🎮 NEW EAFC NONTENT JUST DROPPED! Lets see what BULLSHIT is in store for us today! 🎮🚫⚽️ \
                \n\n https://www.futbin.com/home-tab/new-players"
    elif nontent_time > now and nontent_time.today().weekday() == 4:
        hours, minutes, seconds = f"{nontent_time - now}".split(":")
        return f"\n\n⚽️👀 {hours} hours, {minutes} minutes, & {seconds} seconds until CONTENT!!! AHHH!!! 👀⚽️ \
            \n\n https://x.com/FutSheriff"
    elif nontent_time > now:
        hours, minutes, seconds = f"{nontent_time - now}".split(":")
        return f"\n\n⚽️🚫 {hours} hours, {minutes} minutes, & {seconds} seconds until NONTENT! Lets see what BULLSHIT is in store for us today! 🚫⚽️ \
            \n\n https://x.com/FutSheriff"
    return f"⚽️🤦 Nontent and/or content already dropped @{user_name}! Look at this SHIT! 🤦⚽️ \
        \n\n https://www.futbin.com/home-tab/new-players"


def send_text_message(message: str, user: str, recipient: str) -> Optional[str]:
    """
    Send SMS to moderator via Twilio.

    :param str message: Text message body to send via SMS.
    :param str user: Username of user attempting to send SMS.
    :param str recipient: 'Recipient' of the outgoing SMS message.

    :returns: Optional[str]
    """
    try:
        if user.lower() in CHATANGO_SPECIAL_USERS:
            phone_number = TWILIO_PHONE_NUMBERS.get(recipient)
            if phone_number:
                msg = sms.messages.create(
                    body=f"{user.upper()}: {message}", from_=TWILIO_SENDER_PHONE, to=phone_number, max_price=1
                )
                msg_status_emoji = f"{':green_circle:' if msg.status != 'failed' else ':red_circle:'}"
                msg_status_simplified = f"{'MESSAGE SENT' if msg.status != 'failed' else 'FAILED TO SEND TEXT!'}"
                msg_status = f"{'sent' if msg_status_emoji == ':green_circle:' else msg.status}"
                msg_date_sent = datetime.now(pytz.timezone("America/New_York")).strftime("%I:%M %p")
                LOGGER.success(f"Sent SMS to {recipient} ({msg.to}) from {user}: {msg.body}")
                return emojize(
                    f'\n\n{msg_status_emoji} <b>{msg_status_simplified}</b>\n \
                        :four-thirty: {msg_date_sent}\n \
                        :mobile_phone: SMS {msg_status} from @{user} to @{recipient}:\n \
                        :speech_balloon: "<i>{message}</i>"',
                    language="en",
                )

            return emojize(f":warning: ya uhhh idk who tf that is @{user} :warning:", language="en")
        return emojize(f":warning: @{user} pls, only pizzaough can text brough :warning:", language="en")
    except Exception as e:
        LOGGER.exception(f"Unexpected error when sending SMS: {e}")
    return None


def time_until_wayne(user_name: str) -> str:
    """
    Determine amount of time remaining until LMAD.
    Only applicable to weekdays before 10am EST.

    :param str user_name: Name of the user inquiring about Wayne.

    :returns: str
    """
    try:
        now = datetime.now(tz=TIMEZONE_US_EASTERN)
        weekday = datetime.today().weekday()
        if weekday < 5:
            wayne_start_time = now.replace(hour=10, minute=0, second=0)
            wayne_end_time = wayne_start_time + timedelta(hours=1)
            if wayne_start_time <= now <= wayne_end_time:
                return emojize(
                    ":red_exclamation_mark: omfg Wayne is on NOW!!! CHANGE THE CHANNOL!!! :red_exclamation_mark:",
                    language="en",
                )
            if wayne_end_time < now:
                return emojize(f":( sry @{user_name}, Wayne is oughver already today :(", language="en")
            else:
                time_remaining = wayne_start_time - now
                minutes_remaining = round(time_remaining.total_seconds() / 60)
                hours_remaining = minutes_remaining / 60
                if hours_remaining >= 1:
                    minutes_remaining = minutes_remaining % 60
                    hours_remaining = floor(hours_remaining)
                    return emojize(
                        f":raising_hands_dark_skin_tone: :money_bag: <b>{hours_remaining}h {minutes_remaining}m</b> left until WAYNE :money_bag: :raising_hands_dark_skin_tone:",
                        language="en",
                    )
                return emojize(
                    f":raising_hands_dark_skin_tone: :money_bag: <b>{minutes_remaining} minutes</b> left until WAYNE :money_bag: :raising_hands_dark_skin_tone:",
                    language="en",
                )
        return emojize(
            f":warning: bruh it's {day_name[weekday]} there's no wayne today :warning:",
            language="en",
        )
    except Exception as e:
        LOGGER.exception(f"Unexpected error while determining time until wayne: {e}")
        return emojize(
            ":warning: idk wtf you did but your lack of wayne knowledge broke bot :warning:",
            language="en",
        )


async def covid_cases_usa() -> str:
    """
    Retrieve reported COVID-19 cases and deaths in the US.

    :returns: str
    """
    try:
        params = {
            "code": "usa",
            "format": "json",
        }
        headers = {
            "x-rapidapi-key": RAPID_API_KEY,
            "x-rapidapi-host": "covid-19-data.p.rapidapi.com",
        }
        session = await get_http_session()
        async with session.get(COVID_API_ENDPOINT, headers=headers, params=params) as resp:
            covid_data = (await resp.json(content_type=None))[0]
        deaths = covid_data["deaths"]
        critical = covid_data["critical"]
        cases = covid_data["confirmed"]
        covid_summary = (
            f"\n\n\n"
            f":United_States: :eagle: USA! USA! USA! USA! :eagle: :United_States:\n"
            f":chart_increasing: {cases:,} cases\n:skull: {deaths:,} deaths\n"
            f":face_with_medical_mask: {critical:,} critical"
        )
        return emojize(covid_summary, language="en")
    except Exception as e:
        LOGGER.exception(f"Unexpected error while retrieving COVID-19 data: {e}")
        return emojize(f":warning: Unexpected error while retrieving COVID-19 data: {e}", language="en")
