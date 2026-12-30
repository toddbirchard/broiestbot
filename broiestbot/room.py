"""Chatango room which keeps trying to reconnect until it gets back in."""

import asyncio

from chatango import Room
from logger import LOGGER

from config import ROOM_RECONNECT_DELAY, ROOM_RECONNECT_MAX_DELAY


class ReconnectingRoom(Room):
    """
    Room whose connection survives failed reconnect attempts.

    `chatango-lib` reconnects after a dropped connection, but a reconnect attempt which itself fails raises out of
    `Room.listen` and ends the room's task for good, while the client keeps running without the room.
    """

    def __init__(self, name: str):
        super().__init__(name)
        self._denied = False

    async def _rcmd_denied(self, args) -> None:
        """Remember that Chatango denied access, which retrying won't change."""
        self._denied = True
        await super()._rcmd_denied(args)

    async def listen(self, user_name: str = "", password: str = "", reconnect: bool = False) -> None:
        """
        Join the room and stay in it, retrying any failed connection with a growing delay.

        Stops only when `disconnect()` is called on a joined room, Chatango denies access, or the task is cancelled.

        :param str user_name: Chatango username to join as.
        :param str password: Password of the Chatango user.
        :param bool reconnect: Whether to reconnect at all.

        :returns: None
        """
        self.reconnect = reconnect
        delay = ROOM_RECONNECT_DELAY
        while True:
            try:
                await self.connect(user_name, password)
                delay = ROOM_RECONNECT_DELAY
                await self.connection_wait()
            except Exception as e:
                if not reconnect:
                    raise
                # A failed handshake calls `disconnect()`, which turns reconnecting off.
                self.reconnect = not self._denied
                LOGGER.warning(f"Failed to connect to room `{self.name}`: {e!r}")
            finally:
                await self._disconnect()
            # The library swallows a cancellation which lands while its receive task is being awaited.
            if not self.reconnect or asyncio.current_task().cancelling():
                break
            LOGGER.info(f"Reconnecting to room `{self.name}` in {delay} seconds.")
            await asyncio.sleep(delay)
            delay = min(delay * 2, ROOM_RECONNECT_MAX_DELAY)
        self.end_tasks()
