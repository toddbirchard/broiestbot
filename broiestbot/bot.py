"""Chatango bot."""

import asyncio
import re
from typing import List, Optional, Tuple, Union

import chatango
from chatango import Room, RoomMessage, User
from ddtrace.trace import tracer
from emoji import emojize
from logger import LOGGER

from broiestbot.commands import (  # get_crypto_chart,; get_current_show,; tuner,
    aafk_league_table_standings,
    all_leagues_golden_boot,
    api_usage,
    bach_gang_counter,
    basic_message,
    blaze_time_remaining,
    boxing_card,
    change_or_stay_vote,
    chat_wrapped,
    close_change_poll,
    command_usage,
    covid_cases_usa,
    create_reminder,
    create_wiki_preview,
    epl_golden_boot,
    epl_recent_transfers,
    f1_grand_prix,
    fetch_aafk_fixture_data,
    fetch_fox_fixtures,
    fetch_latest_image_from_gcs_bucket,
    fetch_random_image_from_gcs_bucket,
    fetch_redgifs_gif,
    fetch_sleeper_matchups,
    fighter_lookup,
    find_movie,
    footy_all_upcoming_fixtures,
    footy_live_fixtures,
    footy_live_odds,
    footy_stats_for_live_fixtures,
    footy_team_lineups,
    footy_today_fixtures_odds,
    footy_upcoming_fixtures,
    format_reminder,
    gcs_count_images_in_bucket,
    generate_link_preview,
    generate_llm_response,
    generate_twitter_preview,
    generate_youtube_video_preview,
    get_all_live_twitch_streams,
    get_crypto_price,
    get_current_weather,
    get_english_definition,
    get_english_translation,
    get_live_nfl_game_summaries,
    get_live_poll_results,
    get_odds,
    get_psn_game_trophies,
    get_psn_online_friends,
    get_song_lyrics,
    get_stock,
    get_summer_olympic_medals,
    get_titles_with_stats,
    get_today_nfl_games,
    get_top_crypto,
    get_urban_definition,
    get_winter_olympic_medals,
    klipy_image_search,
    league_table_standings,
    live_nba_games,
    mls_standings,
    mma_card,
    my_predictions,
    nba_standings,
    next_tv_episode,
    nontent_time_remaining,
    pop_due_reminders,
    predict_fixture,
    prediction_leaderboard,
    random_image,
    search_youtube_video,
    seen_user,
    send_text_message,
    spam_random_images_from_gcs_bucket,
    streaming_service_show,
    time_until_wayne,
    tldr_recap,
    today_sumo_matches,
    today_upcoming_fixtures,
    tovala_counter,
    upcoming_nba_games,
    upcoming_sumo_matches,
    wiki_summary,
    yappers,
)
from config import (
    BUND_LEAGUE_ID,
    CHANGE_POLL_DURATION,
    CHATANGO_BOT_MENTION_REGEX,
    CHATANGO_QUOTE_REGEX,
    ELITESERIEN_LEAGUE_ID,
    ENGLISH_CHAMPIONSHIP_LEAGUE_ID,
    ENGLISH_LEAGUE_ONE_ID,
    ENGLISH_LEAGUE_TWO_ID,
    ENGLISH_NATIONAL_LEAGUE_ID,
    EPL_LEAGUE_ID,
    LIGA_LEAGUE_ID,
    LIGUE_ONE_ID,
    PRIMEIRA_LIGA_ID,
    REMINDER_POLL_INTERVAL,
    X_POST_URL_REGEX,
    YOUTUBE_VIDEO_ID_REGEX,
)

from .data import persist_chat_logs, persist_user_data
from .data.activity import record_activity
from .data.triggers import CachedCommand, CachedPhrase, trigger_cache
from .moderation import (
    PrivilegeLevel,
    ban_daddy_anons,
    ban_word,
    bot_is_moderator,
    bot_privilege_level,
    check_blacklisted_users,
)
from .moderation.users import ignored_user, is_user_ignored
from .room import ReconnectingRoom

# Links which get a message deleted wherever in it they appear.
BANNED_PHRASES = (
    "https://i.imgur.com/wppfinC.png",
    "http://broiestbro.",
    "https://i.imgur.com/bQJxsBV.png",
)

# The bot's own "command failed" reply, deleted when somebody else repeats it.
BOT_ERROR_PHRASE = "idk wtf u did but bot is ded now, thanks"


def name_trace(resource: str) -> None:
    """
    Name the current message's trace after whatever it triggered, so Datadog groups like with like.

    :param str resource: Name of the command or feature. Never raw chat, which would make every trace unique.

    :returns: None
    """
    span = tracer.current_root_span()
    if span is not None:
        span.resource = resource


async def _db_fetch_command(cmd: str) -> Optional[CachedCommand]:
    """Look up a bot command, served from the in-memory `commands` snapshot."""
    return await trigger_cache.command(cmd)


async def _db_fetch_phrase(chat_message: str) -> Optional[CachedPhrase]:
    """Look up a trigger phrase, served from the in-memory `phrases` snapshot."""
    return await trigger_cache.phrase(chat_message)


# Notices Chatango sends when it refuses or throttles the bot. `chatango-lib` raises each as an event
# and nothing else, so without a handler a rejected message vanishes without a trace.
CHATANGO_REFUSAL_EVENTS = {
    "badlogin": "login was rejected",
    "climited": "commands are being sent too quickly",
    "denied": "access to the room was denied",
    "limitexceeded": "a server limit was exceeded",
    "msglexceeded": "message was too long",
    "mustlogin": "bot must be logged in",
    "nlptb": "temporarily banned by the spam filter",
    "proxybanned": "room blocks proxies & VPNs",
    "ratelimited": "message was dropped by the room's rate limit",
    "show_fw": "flood warning",
    "show_nlp": "spam filter warning",
    "show_nlp_tb": "temporarily banned by the spam filter",
    "show_tb": "temporarily banned for flooding",
    "temp_ban": "temporary ban is still active",
    "verificationrequired": "bot's account must be verified",
}


class Bot(chatango.Client):
    """Chatango bot."""

    def __init__(self, username: str = "", password: str = "", rooms: Optional[list] = None):
        super().__init__(username=username, password=password, rooms=rooms or [], room_class=ReconnectingRoom)
        self.bot_username = username
        self.ready_rooms: set[str] = set()
        self._reminders_started = False

    async def on_disconnect(self, room: Room) -> None:
        """Await a fresh handshake before reporting a reconnected room as ready."""
        self.ready_rooms.discard(room.name)
        LOGGER.warning(f"Disconnected from room `{room.name}`.")

    async def on_started(self):
        """Initialize bot font and color settings across all connected rooms, and start delivering reminders."""
        if not self._reminders_started:
            # `add_task` keeps the loop referenced, and `end_tasks` cancels it when this client stops.
            self._reminders_started = True
            self.add_task(self._deliver_reminders())
        for room in self.rooms.values():
            room.set_font(
                name_color="000000",
                font_color="000000",
                font_face=0,  # 0 = Arial
                font_size=11,
            )

    async def on_inited(self, room: Room) -> None:
        """
        Announce which privileges the bot holds in a room once its handshake completes.

        Moderation & IP persistence silently degrade in rooms where the bot is a plain
        user, so record the level up front to make that behavior diagnosable.

        :param Room room: Chatango room which just finished connecting.

        :returns: None
        """
        self.ready_rooms.add(room.name)
        level = bot_privilege_level(room)
        if level >= PrivilegeLevel.MODERATOR:
            LOGGER.success(f"Joined room `{room.name}` as {level.name.lower()}; moderation enabled.")
        else:
            LOGGER.warning(
                f"Joined room `{room.name}` without mod privileges; "
                "bans, message deletion & user IP persistence are disabled there."
            )
        LOGGER.info(f"Room `{room.name}` settings: {room.flags!r}")

    async def on_event(self, room: Room, event: str, *args, **kwargs) -> None:
        """
        Log any notice that Chatango refused or throttled the bot in a room.

        `chatango-lib` calls this for every event it raises; all but refusals are ignored here.

        :param Room room: Chatango room which raised the event.
        :param str event: Name of the event.

        :returns: None
        """
        reason = CHATANGO_REFUSAL_EVENTS.get(event)
        if reason:
            detail = f" {args}" if args else ""
            LOGGER.warning(f"Chatango refused the bot in `{room.name}`: {reason} ({event}{detail})")

    async def _close_change_poll(
        self, room_name: str, delay: float = CHANGE_POLL_DURATION, deadline: Optional[int] = None
    ) -> None:
        """
        Wait out a change-or-stay poll, then close it and post its results to the room.

        Runs as a background task under `chatango.Client.add_task`, whose `complete_tasks` gathers
        every task: an exception escaping here would surface in the bot's run loop, so every
        failure is logged and swallowed instead.

        :param str room_name: Room whose poll is closing, as `create_message` receives it.
        :param float delay: Seconds to wait before closing.

        :returns: None
        """
        await asyncio.sleep(delay)
        try:
            results = await asyncio.to_thread(close_change_poll, room_name, deadline)
            if not results:
                return
            room = next((room for room in self.rooms.values() if room.name.lower() == room_name), None)
            if room is None:
                LOGGER.warning(f"Change-or-stay poll closed in `{room_name}`, but the bot is no longer in that room.")
                return
            await room.send_message(results, use_html=True)
        except Exception as e:
            LOGGER.exception(f"Failed to close change-or-stay poll in `{room_name}`: {e}")

    async def _deliver_reminders(self) -> None:
        """
        Post every `!remindme` reminder which has come due in a joined room, forever.

        Like `_close_change_poll`, this runs under `add_task`, so every failure is logged and
        swallowed: one bad tick must not end reminders for the life of the client.

        :returns: None
        """
        while True:
            await asyncio.sleep(REMINDER_POLL_INTERVAL)
            await self._deliver_due_reminders()

    async def _deliver_due_reminders(self) -> None:
        """
        Claim and post the reminders due in each connected room.

        :returns: None
        """
        for room in list(self.rooms.values()):
            if not getattr(room, "connected", False):
                continue
            try:
                for reminder, due in await pop_due_reminders(room.name.lower()):
                    await room.send_message(format_reminder(reminder, due), use_html=True)
            except Exception as e:
                LOGGER.exception(f"Failed to deliver reminders in `{room.name}`: {e}")

    async def on_mod_added(self, room: Room, user: User) -> None:
        """
        Log the bot regaining moderation powers mid-session.

        :param Room room: Chatango room whose mod list changed.
        :param User user: User who was granted moderator powers.

        :returns: None
        """
        if user == room.user:
            LOGGER.success(f"Bot was granted mod privileges in `{room.name}`; moderation enabled.")

    async def on_mod_remove(self, room: Room, user: User) -> None:
        """
        Log the bot losing moderation powers mid-session.

        :param Room room: Chatango room whose mod list changed.
        :param User user: User whose moderator powers were revoked.

        :returns: None
        """
        if user == room.user:
            LOGGER.warning(
                f"Bot lost mod privileges in `{room.name}`; "
                "bans, message deletion & user IP persistence are now disabled there."
            )

    async def create_message(
        self,
        cmd_type,
        content,
        command: Optional[str] = None,
        args: Optional[str] = None,
        room_name: Optional[str] = None,
        user_name: Optional[str] = None,
        bot_username: Optional[str] = None,
    ) -> Optional[Union[str, List[str]]]:
        """
        Construct a message response based on command type and arguments.

        Handlers which fetch data over HTTP are coroutines (`aiohttp`) and are awaited
        directly; handlers still backed by a blocking third-party SDK (GCS, Twilio, IMDb,
        Genius, etc.) are dispatched with `asyncio.to_thread` to keep the event loop free.

        :param str cmd_type: `Type` of command triggered by a user.
        :param str content: Content to be used in response.
        :param Optional[str] command: Name of command triggered by user.
        :param Optional[str] args: Additional arguments passed with user command.
        :param Optional[str] room_name: Current Chatango room name.
        :param Optional[str] user_name: User who triggered command.
        :param Optional[str] bot_username: Bot's username in the room.

        :returns: Optional[Union[str, List[str]]] — a list when the reply is split across several messages.
        """
        if not args:
            usage = command_usage(cmd_type, command, user_name)
            if usage:
                return usage
        if cmd_type == "basic":
            return basic_message(content)
        elif cmd_type == "random":
            return random_image(content)
        elif cmd_type == "stock" and args:
            return await get_stock(args)
        elif cmd_type == "randomimage":
            return await asyncio.to_thread(fetch_random_image_from_gcs_bucket, content)
        elif cmd_type == "imagespam":
            return await asyncio.to_thread(spam_random_images_from_gcs_bucket, content)
        elif cmd_type == "crypto" and command:
            return await get_crypto_price(command.lower(), content)
        elif cmd_type == "giphy":
            return await klipy_image_search(content)
        elif cmd_type == "weather" and args and room_name and user_name:
            return await get_current_weather(args, room_name, user_name)
        elif cmd_type == "wiki" and args:
            return await asyncio.to_thread(wiki_summary, args)
        elif cmd_type == "imdb" and args:
            return await find_movie(args)
        elif cmd_type == "nexttv":
            return await next_tv_episode(args)
        elif cmd_type == "streamingshow" and args:
            return await streaming_service_show(args)
        elif cmd_type == "urban" and args:
            return await get_urban_definition(args)
        elif cmd_type == "420" and args is None and room_name and user_name:
            return await blaze_time_remaining(room_name, user_name)
        elif cmd_type == "nontent" and user_name:
            return nontent_time_remaining(user_name)
        elif cmd_type == "sms" and args and user_name and content:
            return await asyncio.to_thread(send_text_message, args, user_name, content)
        elif cmd_type == "epltable":
            return await league_table_standings(EPL_LEAGUE_ID, live=True)
        elif cmd_type == "ligatable":
            return await league_table_standings(LIGA_LEAGUE_ID)
        elif cmd_type == "bundtable":
            return await league_table_standings(BUND_LEAGUE_ID)
        elif cmd_type == "efltable":
            return await league_table_standings(ENGLISH_CHAMPIONSHIP_LEAGUE_ID)
        elif cmd_type == "eng1table":
            return await league_table_standings(ENGLISH_LEAGUE_ONE_ID)
        elif cmd_type == "eng2table":
            return await league_table_standings(ENGLISH_LEAGUE_TWO_ID)
        elif cmd_type == "engnationaltable":
            return await league_table_standings(ENGLISH_NATIONAL_LEAGUE_ID)
        elif cmd_type == "liguetable":
            return await league_table_standings(LIGUE_ONE_ID)
        elif cmd_type == "primeratable":
            return await league_table_standings(PRIMEIRA_LIGA_ID)
        elif cmd_type == "estable":
            return await league_table_standings(ELITESERIEN_LEAGUE_ID)
        elif cmd_type == "aafktable":
            return await aafk_league_table_standings()
        elif cmd_type == "mlstable":
            return await mls_standings()
        elif cmd_type == "fixtures" and room_name and user_name:
            return await footy_upcoming_fixtures(room_name, user_name)
        elif cmd_type == "allfixtures" and room_name and user_name:
            return await footy_all_upcoming_fixtures(room_name, user_name)
        elif cmd_type == "livefixtures" and user_name:
            return await footy_live_fixtures(user_name, subs=False)
        elif cmd_type == "livefixtureswithsubs" and user_name:
            return await footy_live_fixtures(user_name, subs=True)
        elif cmd_type == "livefixturestats" and room_name and user_name:
            return await footy_stats_for_live_fixtures(room_name, user_name)
        elif cmd_type == "footystats" and room_name and user_name:
            return await footy_stats_for_live_fixtures(room_name, user_name)
        elif cmd_type == "todayfixtures" and room_name and user_name:
            return await today_upcoming_fixtures(room_name, user_name)
        elif cmd_type == "liveodds" and user_name:
            return await footy_live_odds(user_name)
        elif cmd_type == "goldenboot":
            return await epl_golden_boot()
        elif cmd_type == "goldenshoe":
            return await all_leagues_golden_boot()
        elif cmd_type == "epltransfers":
            return await epl_recent_transfers()
        elif cmd_type == "footypredicts" and room_name and user_name:
            return await footy_today_fixtures_odds(room_name, user_name)
        elif cmd_type == "foxtures" and room_name and user_name:
            return await fetch_fox_fixtures(room_name, user_name)
        elif cmd_type == "aafkxtures" and room_name and user_name:
            return await fetch_aafk_fixture_data(room_name, user_name)
        elif cmd_type == "footyxi" and room_name and user_name:
            return await footy_team_lineups(room_name, user_name)
        elif cmd_type == "covid":
            return await covid_cases_usa()
        elif cmd_type == "lyrics" and args:
            return await asyncio.to_thread(get_song_lyrics, args)
        elif cmd_type == "entranslation" and command and args:
            return await get_english_translation(command, content, args)
        elif cmd_type == "olympics":
            return await asyncio.to_thread(get_summer_olympic_medals)
        elif cmd_type in ("wolympics", "winterolympics"):
            return await asyncio.to_thread(get_winter_olympic_medals)
        elif cmd_type == "footyodds" and room_name and user_name:
            return await footy_today_fixtures_odds(room_name, user_name)
        elif cmd_type == "twitch":
            return await get_all_live_twitch_streams()
        elif cmd_type == "todaynfl":
            return await get_today_nfl_games()
        elif cmd_type == "livenfl" and user_name:
            return await get_live_nfl_game_summaries(user_name)
        elif cmd_type == "topcrypto":
            return await get_top_crypto()
        elif cmd_type == "define" and args and user_name:
            return await asyncio.to_thread(get_english_definition, user_name, args)
        # elif cmd_type == "tune" and args and user_name and bot_username:
        # return await tuner(args, user_name, bot_username)
        elif cmd_type == "wayne" and user_name:
            return time_until_wayne(user_name)
        # elif cmd_type == "np" and bot_username:
        # return await get_current_show(True, bot_username)
        elif cmd_type == "reserved":
            return None
        elif cmd_type == "todaysumo":
            return await today_sumo_matches()
        elif cmd_type == "sumo":
            return await upcoming_sumo_matches()
        elif cmd_type == "f1":
            return await f1_grand_prix()
        elif cmd_type == "nbastandings":
            return await nba_standings()
        elif cmd_type == "nbagames":
            return await upcoming_nba_games()
        elif cmd_type == "nbalive":
            return await live_nba_games()
        elif cmd_type == "livenba":
            return await live_nba_games()
        elif cmd_type == "tovala" and user_name:
            return await asyncio.to_thread(tovala_counter, user_name)
        elif cmd_type == "imagecount":
            return await asyncio.to_thread(gcs_count_images_in_bucket, content)
        elif cmd_type == "changeorstayvote" and room_name and user_name:
            reply, deadline = await asyncio.to_thread(change_or_stay_vote, user_name, content, room_name)
            if deadline:
                # `add_task` holds a strong reference until the task finishes; a bare
                # `create_task` could be garbage-collected mid-sleep and never post results.
                self.add_task(self._close_change_poll(room_name, deadline=deadline))
            return reply
        elif cmd_type == "changeorstay" and room_name and user_name:
            return await asyncio.to_thread(get_live_poll_results, user_name, room_name)
        elif cmd_type == "odds":
            return await get_odds(content)
        elif cmd_type == "bachcount" and args and user_name:
            return await asyncio.to_thread(bach_gang_counter, user_name, args)
        elif cmd_type == "latestimage":
            return await asyncio.to_thread(fetch_latest_image_from_gcs_bucket, content)
        elif cmd_type == "psntrophies":
            return await asyncio.to_thread(get_psn_game_trophies)
        elif cmd_type == "bropsn":
            return await asyncio.to_thread(get_titles_with_stats)
        elif cmd_type == "sleeper" and user_name:
            return await fetch_sleeper_matchups(user_name)
        # elif cmd_type == "cryptochart" and args:
        #     return await get_crypto_chart(args)
        elif cmd_type == "lesbians" and user_name:
            return await fetch_redgifs_gif("lesbians", user_name)
        elif cmd_type == "nsfw" and args and user_name:
            return await fetch_redgifs_gif(args, user_name, True)
        elif cmd_type == "psn":
            return await asyncio.to_thread(get_psn_online_friends)
        elif cmd_type == "tldr" and room_name and user_name:
            return await tldr_recap(room_name, user_name)
        elif cmd_type == "wrapped" and room_name and user_name:
            return await chat_wrapped(room_name, user_name, args)
        elif cmd_type == "predict" and room_name and user_name:
            return await predict_fixture(room_name, user_name, args)
        elif cmd_type == "predictleaderboard" and room_name and user_name:
            return await prediction_leaderboard(room_name, user_name, args)
        elif cmd_type == "mypredictions" and room_name and user_name:
            return await my_predictions(room_name, user_name)
        elif cmd_type == "mma" and room_name and user_name:
            return await mma_card(room_name, user_name)
        elif cmd_type == "boxing" and room_name and user_name:
            return await boxing_card(room_name, user_name)
        elif cmd_type == "fight" and room_name and user_name:
            return await fighter_lookup(room_name, user_name, args)
        elif cmd_type == "seen" and room_name and user_name:
            return await seen_user(room_name, user_name, args)
        elif cmd_type == "yappers" and room_name:
            return await yappers(room_name, args)
        elif cmd_type == "remindme" and room_name and user_name:
            return await create_reminder(room_name, user_name, args)
        elif cmd_type == "apiusage":
            return await api_usage()
        # elif cmd_type == "philliesgames":
        #    return today_phillies_games(
        # elif cmd_type == "youtube" and args:
        #     return search_youtube_for_video(args)
        LOGGER.warning(f"No response for command `{command}` {args}")
        return emojize(
            f":warning: idk wtf u did but bot is ded now, thanks @{user_name} :warning:",
            language="en",
        )

    @tracer.wrap("chat.message", resource="message")
    async def on_message(self, room: Room, message: RoomMessage) -> None:
        """
        Triggers upon every chat message to parse commands, validate users, and save chat logs.

        :param Room room: Current Chatango room object.
        :param RoomMessage message: Raw chat message submitted by a user.

        :returns: None
        """
        user = message.user
        chat_message = message.body
        user_name = user.name
        room_name = room.name.lower()
        bot_username = self.username.lower()
        tracer.current_span().set_tag("room", room_name)
        self._log_message(room, user_name, message)
        # The bot's own messages are never moderated: a reply which happens to contain a banned word
        # would otherwise have the bot ban itself.
        is_banned = user_name.lower() != bot_username and (
            await check_blacklisted_users(room, user_name, message) or await ban_daddy_anons(room, user, message)
        )
        # Logging a message to the DB has no bearing on how it's answered, so the writes run
        # alongside routing rather than ahead of it: a reply no longer waits on two round trips.
        # They're still awaited before this handler returns, so a message's task (and any test
        # driving one) only finishes once its writes have.
        persistence = asyncio.create_task(self._persist_message(room_name, user, message, bot_username))
        try:
            # A message which earned its sender a ban is still logged, but never answered.
            if not is_banned:
                await self._route_message(room, message, user_name, chat_message, bot_username)
        finally:
            await persistence

    @staticmethod
    async def _persist_message(room_name: str, user: User, message: RoomMessage, bot_username: str) -> None:
        """
        Save the sender's metadata, the chat log & their activity concurrently, logging rather than raising failures.

        :param str room_name: Lowercased name of the room the message was sent in.
        :param User user: Sender of the message.
        :param RoomMessage message: Message to persist.
        :param str bot_username: Lowercased username of the running bot.

        :returns: None
        """
        results = await asyncio.gather(
            persist_user_data(room_name, user, message, bot_username),
            persist_chat_logs(user.name, room_name, message.body, bot_username),
            record_activity(room_name, user, message.body, bot_username),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, Exception):
                LOGGER.opt(exception=result).error(f"Failed to persist message from `{user.name}`: {result}")

    async def _route_message(
        self, room: Room, message: RoomMessage, user_name: str, chat_message: str, bot_username: str
    ) -> None:
        """
        Answer a message with whichever single handler it calls for, if any.

        :param Room room: Current Chatango room object.
        :param RoomMessage message: Raw chat message submitted by a user.
        :param str user_name: Sender's username.
        :param str chat_message: Body of the message.
        :param str bot_username: Lowercased username of the running bot.

        :returns: None
        """
        # The bot's own messages are logged like anyone else's, but never answered. An LLM reply
        # which happens to quote `@bro` (or an error reply tagging its own author) would otherwise
        # prompt the bot to answer itself, which in turn tags itself again, forever.
        if user_name.lower() == bot_username:
            return
        if is_user_ignored(user_name, message.ip):
            await self._rebuff_ignored_user(room, message, user_name, chat_message)
            return
        # `?search` and `!command` messages are fully handled here. Returning keeps them out of
        # the link-preview/phrase chain below, which would otherwise cost every command an extra
        # phrase lookup against a `phrases` table it can never match.
        if self._is_youtube_search(chat_message):
            search_query = chat_message[1:].strip()
            # A `?search` is an explicit ask, so it's always answered: `search_youtube_video`
            # returns an excuse rather than nothing when YouTube can't be scraped.
            if search_query:
                name_trace("?search")
                yt_video_result = await asyncio.to_thread(search_youtube_video, search_query)
                if yt_video_result:
                    await room.send_message(yt_video_result, use_html=True)
            return
        if chat_message.startswith("!"):
            await self._process_command(chat_message, room, user_name, message)
            return
        if YOUTUBE_VIDEO_ID_REGEX.search(chat_message) and "bot" not in user_name and "lmao" not in user_name:
            preview = await asyncio.to_thread(generate_youtube_video_preview, chat_message)
            if preview:
                await room.send_message(preview, use_html=True)
        elif X_POST_URL_REGEX.match(chat_message):
            preview = await generate_twitter_preview(chat_message)
            if preview:
                await room.send_message(preview, use_html=True)
        elif re.match(r".+(wikipedia.org)", chat_message):
            preview = await create_wiki_preview(chat_message)
            if preview:
                await room.send_message(preview, use_html=True)
        elif self._is_banned_word(chat_message):
            await ban_word(room, message, user_name, silent=True)
        elif self._is_scolded_word(chat_message):
            await ban_word(room, message, user_name, silent=False)
        elif re.fullmatch(
            rf"@{re.escape(bot_username)}\s+\*waves\*", CHATANGO_QUOTE_REGEX.sub(" ", chat_message).strip(), re.I
        ):
            await self._wave_back(room, user_name, bot_username)
        elif self._mentions_bot(chat_message):
            await self._respond_llm_prompt(user_name, room, chat_message)
        elif BOT_ERROR_PHRASE in chat_message:
            await ban_word(room, message, user_name, silent=True)
        else:
            await self._process_phrase(chat_message, room, user_name, message, bot_username)
            # Any other link gets a preview built from the page's own metadata. Phrases match a
            # whole message exactly, so the two never compete; the phrase reply goes first as it
            # costs one query, where a preview can wait several seconds on a slow site.
            if "bot" not in user_name and "lmao" not in user_name:
                # An X post linked partway through a message lands here, so as not to outrank `@bro`.
                preview = await generate_twitter_preview(chat_message) or await generate_link_preview(chat_message)
                if preview:
                    await room.send_message(preview, use_html=True)

    async def _rebuff_ignored_user(self, room: Room, message: RoomMessage, user_name: str, chat_message: str) -> None:
        """
        Handle a message from a user whose bot privileges are revoked.

        Banned words are still deleted. Anything asking the bot for something (a `!command`, a
        `?search` or an `@bro` mention) is told off; all other chat goes unanswered.

        :param Room room: Current Chatango room object.
        :param RoomMessage message: Raw chat message submitted by the user.
        :param str user_name: Username of the ignored user.
        :param str chat_message: Body of the message.

        :returns: None
        """
        if self._is_banned_word(chat_message) or BOT_ERROR_PHRASE in chat_message:
            await ban_word(room, message, user_name, silent=True)
        elif self._is_scolded_word(chat_message):
            await ban_word(room, message, user_name, silent=False)
        elif (
            re.match(r"!+\w", chat_message) or self._is_youtube_search(chat_message) or self._mentions_bot(chat_message)
        ):
            await room.send_message(ignored_user(user_name))

    @staticmethod
    def _is_youtube_search(chat_message: str) -> bool:
        """Whether a message is a `?search`. More than one leading `?` is just punctuation (`?????`, `??what`)."""
        return len(chat_message) > 3 and chat_message.startswith("?") and not chat_message[1:].lstrip().startswith("?")

    @staticmethod
    def _is_banned_word(chat_message: str) -> bool:
        """Whether a message is deleted on sight, without a word to its sender."""
        return chat_message == "image not found :(" or any(phrase in chat_message for phrase in BANNED_PHRASES)

    @staticmethod
    def _is_scolded_word(chat_message: str) -> bool:
        """Whether a message is deleted and its sender told off for it."""
        return re.match(r"bl\/S+b", chat_message) is not None and "south" not in chat_message

    @staticmethod
    def _mentions_bot(chat_message: str) -> bool:
        """
        Determine whether a message `@`-mentions the bot in the sender's own words.

        Quoted messages are inlined by Chatango as ``@<username>: `<quoted text>` ``, so a user quoting
        the bot would otherwise look identical to a user tagging it. Quotes are dropped before the
        mention search, leaving only what the sender actually typed.

        :param str chat_message: Raw message sent by user.

        :returns: bool
        """
        unquoted_message = CHATANGO_QUOTE_REGEX.sub(" ", chat_message)
        return CHATANGO_BOT_MENTION_REGEX.search(unquoted_message) is not None

    @staticmethod
    def _log_message(room: Room, user_name: str, message: RoomMessage):
        if bool(message.ip) is True and message.body is not None:
            LOGGER.info(f"[{room.name}] [{user_name}] [{message.ip}]: {message.body}")
        elif bot_is_moderator(room):
            # Chatango discloses IPs to mods only, so a mod missing one is genuinely anomalous.
            LOGGER.warning(f"[{room.name}] [{user_name}] [no IP address]: {message.body}")
        else:
            LOGGER.info(f"[{room.name}] [{user_name}] [no IP address]: {message.body}")

    async def _process_command(self, chat_message: str, room: Room, user_name: str, message: RoomMessage):
        """
        Determines if message is a bot command.

        :param str chat_message: Raw message sent by user.
        :param Room room: Chatango room object.
        :param str user_name: User responsible for triggering command.
        :param RoomMessage message: Chatango message object to be parsed.

        :returns: None
        """
        if chat_message == "!!":
            return
        if re.match(r"^!!.+$", chat_message):
            return await self._gif_fallback(chat_message[2::], room)
        if re.match(r"^!ein+$", chat_message):
            return await self._respond_if_bot_command("!ein", room, user_name)
        if re.match(r"^!\S+", chat_message):
            return await self._respond_if_bot_command(chat_message, room, user_name)

    async def _process_phrase(
        self, chat_message: str, room: Room, user_name: str, message: RoomMessage, bot_username: str
    ) -> None:
        """
        Search database for non-command phrases which elicit a response.

        :param str chat_message: A non-command chat which may prompt a response.
        :param Room room: Current Chatango room object.
        :param str user_name: User responsible for triggering command.
        :param RoomMessage message: Chatango message object to be parsed.
        :param str bot_username: Username of the currently-running bot.

        :returns: None
        """
        if chat_message.endswith("only on aclee"):
            await room.send_message("™")
        elif chat_message.lower() == "tm":
            await self._trademark(room, message)
        else:
            fetched_phrase = await _db_fetch_phrase(chat_message)
            if fetched_phrase is not None:
                await room.send_message(fetched_phrase.response, use_html=True)

    @staticmethod
    def _parse_command(user_msg: str) -> Tuple[str, Optional[str]]:
        """
        Parse user message into command & arguments.

        :param str user_msg: Raw chat message submitted by a user.

        :returns: Tuple[str, Optional[str]]
        """
        user_msg = user_msg.strip()
        if " " in user_msg:
            cmd = user_msg.split(" ", 1)[0].lower()
            args = user_msg.split(" ", 1)[1]
            return cmd, args
        return user_msg, None

    async def _respond_if_bot_command(self, chat_message: str, room: Room, user_name: str):
        """
        Fetch response from database to send to chat.

        :param str chat_message: Raw message sent by user.
        :param Room room: Current Chatango room object.
        :param str user_name: User responsible for triggering command.
        """
        cmd, args = self._parse_command(chat_message[1::].strip())
        command = await _db_fetch_command(cmd)
        if command is not None and command.type == "reserved":
            LOGGER.info(f"Ignoring reserved command `{cmd}`")
            return None
        elif command is not None:
            name_trace(f"!{cmd.lower()}")
            response = await self.create_message(
                command.type,
                command.response,
                command=cmd,
                args=args,
                room_name=room.name.lower(),
                user_name=user_name,
                bot_username=self.username.lower(),
            )
            # A handler whose reply can outgrow one Chatango message returns it pre-split
            for part in [response] if isinstance(response, str) else response or []:
                if part:
                    await room.send_message(part, use_html=True)
        else:
            await self._gif_fallback(chat_message, room)

    @staticmethod
    async def _wave_back(room: Room, user_name: str, bot_username: str) -> None:
        """
        Automatically reply to user who waved at the bot.

        :param Room room: Current Chatango room object.
        :param str user_name: Username of Chatango user who waved.
        :param str bot_username: Bot's username.

        :returns: None
        """
        if user_name == bot_username:
            await room.send_message(f"stop talking to urself and get some friends u loser jfc kys @{bot_username}")
        await room.send_message(f"@{user_name} *waves*")

    @staticmethod
    async def _gif_fallback(message: str, room: Room) -> None:
        """
        Default to Giphy for non-existent commands.

        :param str message: Command triggered by a user.
        :param Room room: Current Chatango room object.

        :returns: None
        """
        query = message.replace("!", "").lower().strip()
        if len(query) > 1:
            name_trace("!!search")
            image = await klipy_image_search(query)
            if image:
                await room.send_message(image)

    @staticmethod
    async def _trademark(room: Room, message: RoomMessage) -> None:
        """
        Replace "TM" chats with a trademark symbol.

        :param Room room: Current Chatango room object.
        :param RoomMessage message: User submitted `tm` to be replaced.

        :returns: None
        """
        await room.delete_message(message)
        await room.send_message("™")

    @staticmethod
    async def _respond_llm_prompt(user_name: str, room: Room, chat_message: str) -> None:
        """
        Respond to messages directed at the bot with LLM-generated responses.

        :param str user_name: Username of the Chatango user who triggered the LLM response.
        :param Room room: Current Chatango room object.
        :param str chat_message: Raw message which tagged the bot. Passed separately from the
            room history so a link may only be read when *this* message is the one carrying it.

        :returns: None
        """
        name_trace("@bro")
        LOGGER.debug(f"Generating LLM response for message directed at bot in room {room.name}")
        response = await generate_llm_response(user_name, room.name, list(room.history), chat_message)
        if response:
            await room.send_message(response, use_html=True)
