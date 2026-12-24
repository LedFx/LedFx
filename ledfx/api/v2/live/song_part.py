"""Which part of a song LedFx hears."""

from typing import Literal

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.models.live import ClientMessage, Ok, SongPartHeard
from ledfx.song_parts import SongPart

live = LiveRouter(tag="song part")


class SubscribeSongPart(ClientMessage):
    """Hear which part of a song plays, now and whenever it changes.

    LedFx works it out only while a client or an effect wants it. It doesn't open
    the input: LedFx listens to sound while an effect needs it.
    """

    type: Literal["subscribe_song_part"]


@live.on(sends=[SongPartHeard])
def subscribe_song_part(
    message: SubscribeSongPart, connection: Connection, ledfx: LedFxDep
) -> Ok:
    def say(part: SongPart | None) -> None:
        said = SongPartHeard(id=message.id, part=part)
        connection.send_newest(message.id, said.as_json())

    connection.on_close(ledfx.song_parts.watch(say))
    return Ok(id=message.id)
