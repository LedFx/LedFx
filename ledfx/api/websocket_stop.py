"""What every websocket endpoint does with its clients when LedFx stops.

While LedFx stops, an endpoint also refuses new websockets, with HTTP 503,
before it makes a connection.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING

from aiohttp import WSCloseCode, web

from ledfx.events import Event

if TYPE_CHECKING:
    from ledfx.core import LedFxCore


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


async def close_socket(ledfx: "LedFxCore", socket: web.WebSocketResponse) -> None:
    """Close a websocket. When LedFx stops, ask the client to come back: the
    web UI's client never reconnects after a normal close."""
    await socket.close(
        code=WSCloseCode.SERVICE_RESTART if ledfx.stopping else WSCloseCode.OK
    )
