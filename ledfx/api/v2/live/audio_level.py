"""How loud the sound is that LedFx hears."""

import asyncio
from typing import Literal

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.models.live import AudioLevel, ClientMessage, Ok

live = LiveRouter(tag="audio level")

INTERVAL_S = 0.1


class SubscribeAudioLevel(ClientMessage):
    """Hear ten times a second how loud the sound is.

    The first comes at once. It is what LedFx compares with the audio setting
    min_volume, and it comes below that too, so that a client can show both on one
    scale. It doesn't open the input: LedFx listens to sound while an effect needs
    it.
    """

    type: Literal["subscribe_audio_level"]


@live.on(sends=[AudioLevel])
def subscribe_audio_level(
    message: SubscribeAudioLevel, connection: Connection, ledfx: LedFxDep
) -> Ok:
    timer: asyncio.TimerHandle | None = None
    said_null = False

    def say() -> None:
        nonlocal timer, said_null
        level = ledfx.audio_service.measured_volume()
        if level is not None or not said_null:
            shown = None if level is None else round(level, 3)
            said = AudioLevel(id=message.id, level=shown)
            connection.send_newest(message.id, said.as_json())
        said_null = level is None
        timer = ledfx.loop.call_later(INTERVAL_S, say)

    def stop() -> None:
        if timer is not None:
            timer.cancel()

    connection.on_close(stop)
    say()
    return Ok(id=message.id)
