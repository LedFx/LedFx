"""A Sendspin server without a network, for tests of SendspinAudioStream. It takes
the place of aiosendspin's client, whose clock and listeners it has.

Import it inside of tests or after pytest.importorskip("aiosendspin").
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Generator
from contextlib import contextmanager
from functools import partialmethod
from typing import NamedTuple

import numpy as np
import pytest
from aiosendspin.client.models import AudioFormat, PCMFormat
from aiosendspin.models import AudioCodec
from aiosendspin.models.core import (
    ServerStatePayload,
    StreamStartMessage,
    StreamStartPayload,
)
from aiosendspin.models.metadata import MetadataStatePayload, Progress
from aiosendspin.models.player import ClientHelloPlayerSupport, StreamStartPlayer
from aiosendspin.models.types import GoodbyeReason
from aiosendspin.noise import ClientPairingStore, Identity
from numpy.typing import NDArray

from ledfx.sendspin.playback import SourceSilenceObserver
from ledfx.sendspin.stream import SendspinAudioStream, _LedFxConfig

CLIENT = "ledfx.sendspin.connection.SendspinClient"
RATE = 48000
PCM = AudioFormat(AudioCodec.PCM, PCMFormat(RATE, 1, 16))
PIECE = 800  # the samples LedFx gets at a time
PIECE_US = PIECE * 1_000_000 // RATE


class Hello(NamedTuple):
    """What a client tells of itself."""

    identity: Identity
    pairing_store: ClientPairingStore
    player_support: ClientHelloPlayerSupport


class FakeServer:
    """Answers each attempt to connect, unless answer raises or is_silent."""

    server_info: None = None

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.hellos: list[Hello] = []
        self.attempts = 0
        self.answer: Callable[[], None] = lambda: None
        self.is_silent = False
        # What the server still sends while the client closes the connection.
        self.last_words: tuple[str, *tuple[object, ...]] | None = None
        # The server's clock and the client's. It goes on by the step each time
        # the stream looks at it.
        self.clock_us = 1_000_000_000
        self.clock_step_us = 0
        # Whether the client knows the server's clock by now.
        self.is_synchronized = True
        self._metadata: MetadataStatePayload | None = None
        self._connected = threading.Event()
        self._listeners: defaultdict[str, list[Callable[..., None]]] = defaultdict(list)
        self._loop: asyncio.AbstractEventLoop | None = None
        monkeypatch.setattr(CLIENT, self._new_client)

    def _new_client(
        self,
        identity: Identity,
        pairing_store: ClientPairingStore,
        player_support: ClientHelloPlayerSupport,
        **_more: object,
    ) -> FakeServer:
        self.hellos.append(Hello(identity, pairing_store, player_support))
        self._listeners.clear()
        return self

    # ---- what the stream uses of the client ----

    def _listen(self, to: str, listener: Callable[..., None]) -> None:
        self._listeners[to].append(listener)

    add_audio_chunk_listener = partialmethod(_listen, "audio_chunk")
    add_stream_start_listener = partialmethod(_listen, "stream_start")
    add_stream_end_listener = partialmethod(_listen, "stream_end")
    add_stream_clear_listener = partialmethod(_listen, "stream_clear")
    add_disconnect_listener = partialmethod(_listen, "disconnect")
    add_group_update_listener = partialmethod(_listen, "group_update")
    add_metadata_listener = partialmethod(_listen, "metadata")
    add_artwork_listener = partialmethod(_listen, "artwork")
    add_server_command_listener = partialmethod(_listen, "server_command")

    def compute_play_time(self, server_us: int) -> int:
        return server_us

    def now_us(self) -> int:
        self.clock_us += self.clock_step_us
        return self.clock_us

    def is_time_synchronized(self) -> bool:
        return self.is_synchronized

    def current_track_position(self) -> int | None:
        """As the real client counts it: from the timestamp, at the track's speed."""
        metadata = self._metadata
        if metadata is None or metadata.progress is None or not self.is_synchronized:
            return None
        progress = metadata.progress
        since_us = self.clock_us - metadata.timestamp
        return progress.track_progress + since_us * progress.playback_speed // 1_000_000

    async def connect(self, _url: str) -> None:
        self.attempts += 1
        self.answer()
        if self.is_silent:
            await asyncio.Event().wait()
        self._loop = asyncio.get_running_loop()
        await self._tell("group_update", None)  # a server tells it at once
        self._loop.call_soon(self._connected.set)

    async def disconnect(self, _reason: GoodbyeReason) -> None:
        if self.last_words is not None:
            await self._tell(*self.last_words)
        await self._tell("disconnect")  # as the real client does

    async def _tell(self, listeners: str, *message: object) -> None:
        for listener in self._listeners[listeners]:
            listener(*message)

    # ---- what a test sees of the stream, and lets the server do ----

    def running_tasks(self) -> int:
        """Of the stream."""
        assert self._loop is not None
        return len(asyncio.all_tasks(self._loop))

    def wait_until_connected(self) -> None:
        assert self._connected.wait(10)
        self._connected.clear()

    def tell(self, listeners: str, *message: object) -> None:
        """Returns when the stream has dealt with it."""
        assert self._loop is not None
        telling = asyncio.run_coroutine_threadsafe(
            self._tell(listeners, *message), self._loop
        )
        telling.result(10)

    def start_stream(self) -> None:
        player = StreamStartPlayer(AudioCodec.PCM, RATE, 1, 16)
        self.tell("stream_start", StreamStartMessage(StreamStartPayload(player=player)))

    def set_playback_speed(self, speed: int | None) -> None:
        """None tells of a track without progress."""
        progress = None if speed is None else Progress(0, 1000, speed)
        self.tell_track(MetadataStatePayload(timestamp=1, progress=progress))

    def tell_track(self, metadata: MetadataStatePayload) -> None:
        self._metadata = metadata
        self.tell("metadata", ServerStatePayload(metadata=metadata))

    def send(self, value: float, samples: int, play_us: int) -> None:
        """Audio that has the same value all through."""
        audio = np.full(samples, round(value * 32768), dtype="<i2").tobytes()
        self.tell("audio_chunk", play_us, audio, PCM, 0)


class Heard:
    """What LedFx gets from the stream."""

    def __init__(self, server: FakeServer) -> None:
        self._server = server
        # On the server's clock, and the audio.
        self.pieces: list[tuple[int, NDArray[np.float32]]] = []
        self.silences: list[NDArray[np.float32]] = []

    def __call__(
        self,
        samples: NDArray[np.float32],
        frames: int,
        _time_info: object | None,
        _status: object | None,
    ) -> None:
        assert frames == len(samples) == PIECE
        if samples.any():
            self.pieces.append((self._server.clock_us, samples))
        else:
            self.silences.append(samples)

    def values(self) -> list[float]:
        """Of each piece the first and the last, or one if they are the same."""
        return [
            value
            for _, piece in self.pieces
            for value in dict.fromkeys((float(piece[0]), float(piece[-1])))
        ]


def ignore(*_block: object) -> None: ...


def new_stream(
    callback: Callable[..., None] = ignore,
    ledfx: _LedFxConfig | None = None,
    silence_observer: SourceSilenceObserver | None = None,
) -> SendspinAudioStream:
    return SendspinAudioStream(
        config={"server_url": "ws://localhost:1234", "client_name": "LedFx"},
        callback=callback,
        instance_id="test-instance",
        ledfx=ledfx,
        silence_observer=silence_observer,
    )


@contextmanager
def open_stream(
    server: FakeServer,
    callback: Callable[..., None] = ignore,
    ledfx: _LedFxConfig | None = None,
    silence_observer: SourceSilenceObserver | None = None,
) -> Generator[SendspinAudioStream, None, None]:
    """A stream that is connected to the server, until the block ends."""
    stream = new_stream(callback, ledfx, silence_observer)
    stream.start()
    try:
        server.wait_until_connected()
        yield stream
    finally:
        stream.close()


def hurry_the_watchdog(monkeypatch: pytest.MonkeyPatch, timeout: float = 0.05) -> None:
    """It connects again when no audio comes for a moment, and not 15 seconds."""
    monkeypatch.setattr("ledfx.sendspin.stream._WATCHDOG_INTERVAL_S", 0.01)
    monkeypatch.setattr("ledfx.sendspin.stream._WATCHDOG_TIMEOUT_S", timeout)


def wait_until(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.001)
