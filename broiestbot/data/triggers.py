"""In-memory cache of the `commands` & `phrases` tables, which every chat message is matched against."""

import asyncio
import unicodedata
from time import monotonic
from typing import Awaitable, Callable, Dict, NamedTuple, Optional, Tuple

from logger import LOGGER
from sqlalchemy import select

from config import TRIGGER_CACHE_RETRY_DELAY, TRIGGER_CACHE_TTL
from database import async_session
from database.models import Command, Phrase


class CachedCommand(NamedTuple):
    """Snapshot of one `commands` row; only the columns `Bot` reads."""

    command: str
    type: str
    response: Optional[str]


class CachedPhrase(NamedTuple):
    """Snapshot of one `phrases` row."""

    phrase: str
    response: str


def collation_key(value: str) -> str:
    """
    Fold a string the way MySQL's default collation compares it.

    The DB lookups this cache replaces matched `WHERE command = :cmd` under `utf8mb4_0900_ai_ci`,
    which ignores case *and* accents (`!EPLTable` hit the `epltable` row; `ß` equals `ss`). A
    plain dict keyed on the raw string would quietly stop matching those, so both the stored keys
    and every lookup are folded the same way: decompose, drop combining marks, then `casefold()`.
    This approximates the collation's accent/case folding; it does not reproduce its full
    weighting rules.

    :param str value: Command name or phrase text.

    :returns: str
    """
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(char for char in decomposed if not unicodedata.combining(char)).casefold()


Loader = Callable[[], Awaitable[Tuple[Dict[str, CachedCommand], Dict[str, CachedPhrase]]]]


async def load_triggers() -> Tuple[Dict[str, CachedCommand], Dict[str, CachedPhrase]]:
    """
    Read both trigger tables in one session.

    :returns: Tuple of commands and phrases, each keyed by `collation_key`.
    """
    async with async_session() as db:
        command_rows = (await db.execute(select(Command.command, Command.type, Command.response))).all()
        phrase_rows = (await db.execute(select(Phrase.phrase, Phrase.response))).all()
    commands = {collation_key(row.command): CachedCommand(row.command, row.type, row.response) for row in command_rows}
    phrases = {collation_key(row.phrase): CachedPhrase(row.phrase, row.response) for row in phrase_rows}
    return commands, phrases


class TriggerCache:
    """
    Serve command & phrase lookups from memory, reloading both tables every `ttl` seconds.

    Each non-command chat line used to cost a `phrases` query and each `!command` a `commands`
    query. Both tables are small, read on every message and edited rarely, so they are loaded
    whole and refreshed on read once stale. A row added or edited in the DB therefore takes up to
    `ttl` seconds to take effect.

    A failed reload keeps serving the last good snapshot and is retried after `retry_delay`
    seconds rather than on every message, so a DB blip neither takes commands offline nor
    stampedes the database.
    """

    def __init__(
        self,
        loader: Loader = load_triggers,
        ttl: float = TRIGGER_CACHE_TTL,
        retry_delay: float = TRIGGER_CACHE_RETRY_DELAY,
    ):
        self._loader = loader
        self._ttl = ttl
        self._retry_delay = retry_delay
        self._commands: Dict[str, CachedCommand] = {}
        self._phrases: Dict[str, CachedPhrase] = {}
        self._loaded = False
        self._expires_at = 0.0
        # An asyncio.Lock binds to the loop it first waits on. The bot runs on one loop, but the
        # test suite drives each case through its own `asyncio.run(...)`, so the lock is rebuilt
        # whenever the running loop changes.
        self._lock: Optional[asyncio.Lock] = None
        self._lock_loop: Optional[asyncio.AbstractEventLoop] = None

    async def command(self, cmd: str) -> Optional[CachedCommand]:
        """
        Look up a bot command by name.

        :param str cmd: Command name, without its leading `!`.

        :returns: Optional[CachedCommand]
        """
        await self._ensure_fresh()
        return self._commands.get(collation_key(cmd))

    async def phrase(self, chat_message: str) -> Optional[CachedPhrase]:
        """
        Look up a trigger phrase matching a whole chat message.

        :param str chat_message: Raw chat message.

        :returns: Optional[CachedPhrase]
        """
        await self._ensure_fresh()
        return self._phrases.get(collation_key(chat_message))

    async def warm(self) -> None:
        """
        Load both tables ahead of the first message, so it doesn't pay for the initial read.

        :returns: None
        """
        await self._ensure_fresh()

    def invalidate(self) -> None:
        """
        Force the next lookup to reload both tables.

        :returns: None
        """
        self._expires_at = 0.0

    async def _ensure_fresh(self) -> None:
        if monotonic() < self._expires_at:
            return
        async with self._get_lock():
            # Another message may have finished the reload while this one waited on the lock.
            if monotonic() < self._expires_at:
                return
            try:
                self._commands, self._phrases = await self._loader()
                self._loaded = True
                self._expires_at = monotonic() + self._ttl
            except Exception as e:
                self._expires_at = monotonic() + self._retry_delay
                if not self._loaded:
                    LOGGER.exception(f"Couldn't load commands & phrases; retrying in {self._retry_delay}s: {e}")
                else:
                    LOGGER.warning(f"Couldn't refresh commands & phrases; serving the last snapshot: {e}")

    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock


trigger_cache = TriggerCache()
