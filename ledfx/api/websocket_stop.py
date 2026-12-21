"""What every websocket endpoint does with its clients when LedFx stops.

While LedFx stops, an endpoint also refuses new websockets, with HTTP 503,
before it makes a connection.
"""

import asyncio
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from aiohttp import WSCloseCode, web

from ledfx.events import Event

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# How long a stop waits for one client to take and answer the close, in seconds.
STOP_CLOSE_TIMEOUT = 1.0
# How often a stop looks whether a client has taken the rest, in seconds.
_FLUSH_POLL = 0.01


def call_on_stop(
    ledfx: "LedFxCore", callback: Callable[[], None]
) -> Callable[[], None]:
    """Call ``callback`` when LedFx stops, or now if it already is stopping.

    Returns what cancels that. Loop only.
    """

    def on_shutdown(event: Event) -> None:
        callback()

    remove_listener = ledfx.events.add_listener(on_shutdown, Event.LEDFX_SHUTDOWN)
    if ledfx.stopping:
        # The event has already fired.
        callback()
    return remove_listener


class _StopLimit:
    """Drops a connection STOP_CLOSE_TIMEOUT after LedFx begins to stop, or
    after now if it already has."""

    def __init__(self, ledfx: "LedFxCore", request: web.Request) -> None:
        self._request = request
        self._timer: asyncio.TimerHandle | None = None
        self._remove_listener = call_on_stop(ledfx, self._start)

    def _start(self) -> None:
        self._timer = asyncio.get_running_loop().call_later(
            STOP_CLOSE_TIMEOUT, self._drop
        )

    def _drop(self) -> None:
        # None once the connection has closed.
        if self._request.transport is not None:
            _LOGGER.info("Dropped a websocket client that did not close in time")
            self._request.transport.abort()

    def cancel(self) -> None:
        self._remove_listener()
        if self._timer is not None:
            self._timer.cancel()


async def flushed(request: web.Request) -> None:
    """Wait until the client has taken all that was sent, or is gone."""
    while (
        request.transport is not None and request.transport.get_write_buffer_size() > 0
    ):
        await asyncio.sleep(_FLUSH_POLL)


async def close_socket(
    ledfx: "LedFxCore",
    request: web.Request,
    socket: web.WebSocketResponse,
    code: WSCloseCode = WSCloseCode.OK,
) -> None:
    """Close a websocket with code.

    When LedFx stops, ask the client to come back: the web UI's client never
    reconnects after a normal close. A client that reads nothing, or never
    answers, must not hold up the stop, also when the close began before it:
    its connection is dropped STOP_CLOSE_TIMEOUT into the stop.
    """
    limit = _StopLimit(ledfx, request)
    try:
        try:
            await socket.close(
                code=WSCloseCode.SERVICE_RESTART if ledfx.stopping else code
            )
        except asyncio.CancelledError:
            # aiohttp raises this at once when the sender was cancelled while
            # it waited for room to send: the close frame is in the buffer.
            if not ledfx.stopping:
                raise
        if ledfx.stopping:
            # Nothing sends what is left in the buffer once the loop has stopped.
            await flushed(request)
    finally:
        limit.cancel()
