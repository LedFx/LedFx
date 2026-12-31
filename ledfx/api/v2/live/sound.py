"""Sound from a client, as an input of LedFx."""

import asyncio
from collections import deque
from typing import Annotated, Literal

from pydantic import Field

from ledfx.api import websocket
from ledfx.api.v2.core.allowance import Allowance
from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.live import LiveRouter
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.core.problem import ProblemError
from ledfx.api.v2.models.live import (
    BinaryHeader,
    BinaryMessage,
    ClientMessage,
    GivenName,
    Ok,
)
from ledfx.api.web_audio import (
    WEB_AUDIO_SAMPLE_RATES,
    Samples,
    WebAudioStream,
    forget_source,
    latest_source,
    list_web_audio,
    pcm16_to_float32,
)
from ledfx.client_log import RateLimited
from ledfx.messages import Message

live = LiveRouter(tag="sound")

MOST_SECONDS_IN_A_BLOCK = 0.1
# More than is played: the clocks of two computers differ.
MOST_SPEED = 1.1
# What can come at once after the network held it up.
MOST_SECONDS_AT_ONCE = 0.25
# LedFx analyses a sixtieth of a second at a time.
PIECES_PER_SECOND = 60
MOST_PIECES_WAITING = int(PIECES_PER_SECOND * MOST_SECONDS_AT_ONCE)

SOUND_BLOCK = BinaryMessage(
    kind=3,
    name="SoundBlock",
    summary="The next piece of sound.",
    data="the samples of one channel, a signed 16-bit integer each. One row, with a"
    " column for each sample: at most a tenth of a second.",
    data_type="int16",
    values_per_cell=1,
)


class OpenSoundStream(ClientMessage):
    """Be one of LedFx's sound inputs, and send it sound.

    GET /audio/devices lists it as an input of the kind web, with this name, until
    the client closes this id or its connection ends. LedFx listens to it if it is
    the chosen input and something needs sound. When a chosen input is back under
    its name, LedFx listens to it again. If several streams have one name, LedFx hears
    the one that opened last, and the one before it once that has ended.

    Send the sound as it is made. LedFx takes blocks of up to a tenth of a second,
    as much sound as is played and a tenth more, and a quarter of a second at once
    after a pause. It leaves out what is over that, and says so with an error once a
    second at most.
    """

    type: Literal["open_sound_stream"]
    name: GivenName = Field(description="What people call this input")
    sample_rate: Annotated[
        int,
        Field(ge=WEB_AUDIO_SAMPLE_RATES.start, le=WEB_AUDIO_SAMPLE_RATES.stop - 1),
    ] = Field(description="Samples a second, as an AudioContext's sampleRate says")


class _SentSound:
    """The sound that one stream sends. LedFx analyses it on the loop, as v1's. That
    takes half a millisecond for a piece, and between two of them the rest of LedFx
    has its turn."""

    def __init__(
        self, name: str, sample_rate: int, loop: asyncio.AbstractEventLoop
    ) -> None:
        self._name = name
        self._loop = loop
        self._piece = sample_rate // PIECES_PER_SECOND
        self._waiting: deque[Samples] = deque(maxlen=MOST_PIECES_WAITING)
        self._most_samples = int(sample_rate * MOST_SECONDS_IN_A_BLOCK)
        self._allowance = Allowance(
            sample_rate * MOST_SPEED, sample_rate * MOST_SECONDS_AT_ONCE
        )

    def take(self, header: BinaryHeader, block: bytes) -> None:
        """A block has come. What is over the limits goes before any work on it."""
        if header.rows != 1 or not 1 <= header.columns <= self._most_samples:
            told = Message(
                "sound_block_size_wrong",
                "At this sample rate, a block of sound must be one row of 1 to {most} "
                "samples",
                most=self._most_samples,
            )
            raise ProblemError(422, "validation", told)
        if not self._allowance.take(header.columns):
            raise RateLimited(
                Message(
                    "sound_too_fast",
                    "Sound is arriving faster than it plays, so LedFx skips some",
                )
            )
        if self._heard_by() is None:
            return
        samples = pcm16_to_float32(SOUND_BLOCK.data_of(block))
        if not self._waiting:
            self._loop.call_soon(self._analyse_a_piece)
        self._waiting.extend(
            samples[start : start + self._piece]
            for start in range(0, len(samples), self._piece)
        )

    def _heard_by(self) -> WebAudioStream | None:
        """What hears this sound, if LedFx listens to it now."""
        stream = websocket.ACTIVE_AUDIO_STREAM
        if stream is None or stream.client != self._name:
            return None
        return stream if latest_source(self._name) is self else None

    def _analyse_a_piece(self) -> None:
        stream = self._heard_by()
        if stream is None:  # it was, when the piece came
            self._waiting.clear()
            return
        piece = self._waiting.popleft()
        if self._waiting:
            self._loop.call_soon(self._analyse_a_piece)
        stream.data = piece


@live.on(takes=[SOUND_BLOCK])
def open_sound_stream(
    message: OpenSoundStream, connection: Connection, ledfx: LedFxDep
) -> Ok:
    sound = _SentSound(message.name, message.sample_rate, ledfx.loop)
    connection.on_binary(SOUND_BLOCK, sound.take)
    connection.on_close(lambda: forget_source(sound, ledfx))
    list_web_audio(sound, ledfx, message.name, message.sample_rate)
    return Ok(id=message.id)
