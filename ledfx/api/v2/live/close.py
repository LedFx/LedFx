"""Closing what a message opened."""

from typing import Literal

from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.models.live import ClientMessage, Ok

live = LiveRouter(tag="connection")


class Close(ClientMessage):
    """End what the message with this id opened.

    Nothing more comes for it after the ok. Closing an id that names nothing
    is no error.
    """

    type: Literal["close"]


@live.on()
def close(message: Close) -> Ok:
    # The connection ends what an id names whenever the id is used again.
    # This message opens nothing in its place.
    return Ok(id=message.id)
