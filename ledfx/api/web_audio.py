"""Sound from browsers: which of them are inputs, and how their sound becomes the
blocks that LedFx analyses. Both websockets use it. The stream that LedFx listens to
is websocket.ACTIVE_AUDIO_STREAM. Loop only."""

import asyncio
import logging
from collections.abc import Callable, Hashable
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray
from typing_extensions import Buffer

from ledfx.events import AudioDeviceListChangedEvent, Events

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)
MAX_VAL = 32767
Samples = NDArray[np.float32]
# Takes what a sound card's callback takes, of which web audio has only the samples.
TakesBlock = Callable[[Samples, None, None, None], object]

# Each web audio client, with the sample rate of its audio if it sent one.
WEB_AUDIO_CLIENTS: dict[str, int | None] = {}
WEB_AUDIO_SAMPLE_RATES = range(8000, 384001)
# In one message of a client that didn't say its sample rate. LedFx takes them as
# one block, and the resampler refuses one of more than 256 times its own 500, or
# of less than a 256th.
LEAST_SAMPLES_WITHOUT_RATE = 2
MOST_SAMPLES_WITHOUT_RATE = 96000

# A break in the sound longer than this many seconds is silence. A shorter one can be the
# network's.
SILENCE_AFTER = 0.25
# In seconds, once the loop was late, or the computer slept.
MOST_SILENCE_AT_ONCE = 0.1

# The connections that each of them comes with, the latest last, with the sample rate
# that each gave. A browser can be back before its old connection ends, and two
# browsers can have the same name.
_SOURCES: dict[str, dict[Hashable, int | None]] = {}


def latest_source(client: str) -> Hashable | None:
    """Where the latest sound with this name comes from. Of the streams of v2 with one
    name, only that one is heard."""
    return next(reversed(_SOURCES.get(client, {})), None)


def list_web_audio(
    source: Hashable,
    ledfx: "LedFxCore",
    client: str,
    sample_rate: int | None,
) -> None:
    """Make a browser one of the sound inputs. If it is a new one, say so, and
    listen to it if it is the chosen one."""
    is_new = client not in WEB_AUDIO_CLIENTS
    WEB_AUDIO_CLIENTS[client] = sample_rate
    rates = _SOURCES.setdefault(client, {})
    rates.pop(source, None)  # it is the latest now
    rates[source] = sample_rate
    if is_new:
        ledfx.events.fire_event(AudioDeviceListChangedEvent())
        ledfx.audio_service.take_up_web_audio(client)


def unlist_web_audio(events: Events, client: str) -> None:
    """The browser sends no more sound: it is no input, and clients hear of it."""
    _SOURCES.pop(client, None)
    if client in WEB_AUDIO_CLIENTS:
        del WEB_AUDIO_CLIENTS[client]
        events.fire_event(AudioDeviceListChangedEvent())


def forget_source(source: Hashable, ledfx: "LedFxCore") -> None:
    """source has ended, and its sound with it. While LedFx stops, the input stays in
    the list: a restart in this process opens the chosen one before its browser is
    back."""
    for client, rates in tuple(_SOURCES.items()):
        if source not in rates:
            continue
        del rates[source]
        if rates:
            WEB_AUDIO_CLIENTS[client] = next(reversed(rates.values()))
        elif not ledfx.stopping:
            unlist_web_audio(ledfx.events, client)


def pcm16_to_float32(pcm: Buffer) -> Samples:
    """Little-endian signed 16-bit PCM as float32 samples in [-1, 1].

    A sample of 0 or more is divided by 32767 and a negative one by 32768,
    so both ends of the range map to exactly 1 and -1. The division is done
    in float64 and rounded once to float32, as dividing each sample as a
    Python float did: the samples are the same, made in numpy rather than
    one by one (about 7 times faster for a frame of 500 samples).
    """
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float64)
    np.divide(samples, np.where(samples >= 0, MAX_VAL, MAX_VAL + 1), out=samples)
    return samples.astype(np.float32)


class WebAudioStream:
    """The sound of the browser that LedFx listens to. With a loop, which is LedFx's,
    silence takes the place of sound that doesn't come."""

    def __init__(
        self,
        client: str,
        callback: TakesBlock,
        blocks_per_second: int = 60,
        loop: asyncio.AbstractEventLoop | None = None,
    ):
        self.client = client
        self._loop = loop
        # The next block of silence is due then, by the loop's clock.
        self._silence_due = 0.0
        # As long as the blocks of sound, once there were some.
        self._silence = np.zeros(48000 // blocks_per_second, np.float32)
        self.callback = callback
        self._blocks_per_second = blocks_per_second
        self._data: Samples | None = None
        self._active = False
        # Samples received that do not fill a block yet.
        self._leftover = np.empty(0, np.float32)
        # The log has a bad message, and no good one came after it.
        self._told_of_bad_message = False

    def start(self):
        self._leftover = np.empty(0, np.float32)
        self._active = True
        if self._loop is not None:  # which can run on another thread
            self._loop.call_soon_threadsafe(self._start_silence, self._loop)

    def stop(self):
        self._active = False

    def close(self):
        self._active = False

    @property
    def data(self) -> Samples | None:
        return self._data

    @data.setter
    def data(self, x: Samples) -> None:
        self._data = x
        if self._active:
            blocks = self._blocks(x)
            for block in blocks:
                self._hear(block)
            if blocks:
                self._silence = np.zeros_like(blocks[-1])
            if self._loop is not None:
                seconds = len(blocks) / self._blocks_per_second
                self._silence_due = self._loop.time() + seconds + SILENCE_AFTER

    def _hear(self, block: Samples) -> None:
        try:
            self.callback(block, None, None, None)
        except Exception as e:  # noqa: BLE001
            _LOGGER.error("%s", e)

    def _start_silence(self, loop: asyncio.AbstractEventLoop) -> None:
        self._silence_due = max(self._silence_due, loop.time() + SILENCE_AFTER)
        self._feed_silence(loop)

    def _feed_silence(self, loop: asyncio.AbstractEventLoop) -> None:
        """While no sound comes, give LedFx the silence that a microphone in a quiet
        room does. The lights settle then instead of holding their last frame, and
        the action for silence starts."""
        if not self._active:
            return
        seconds, now = 1 / self._blocks_per_second, loop.time()
        self._silence_due = max(self._silence_due, now - MOST_SILENCE_AT_ONCE)
        while self._silence_due <= now:
            self._hear(self._silence)
            self._silence_due += seconds
        loop.call_later(seconds, self._feed_silence, loop)

    def drop(self, reason: str) -> None:
        """A message can't be used. Logged once, until a good one comes: a client
        can send them without end."""
        if not self._told_of_bad_message:
            self._told_of_bad_message = True
            _LOGGER.warning("Dropped web audio from %s: %s", self.client, reason)

    def _blocks(self, samples: Samples) -> list[Samples]:
        """The blocks these samples complete.

        LedFx takes each block as 1/blocks_per_second of audio, but a browser
        sends blocks of its own size (1024 samples). A client that gave no
        sample rate is trusted to send them at LedFx's rate.
        """
        sample_rate = WEB_AUDIO_CLIENTS.get(self.client)
        if sample_rate is None:
            least, most = LEAST_SAMPLES_WITHOUT_RATE, MOST_SAMPLES_WITHOUT_RATE
        else:
            # A browser sends a fraction of a second at a time. The loop would
            # stand still while LedFx analyses more than a second at once.
            least, most = 1, sample_rate
        if not least <= len(samples) <= most:
            self.drop(f"{len(samples)} samples at once, not {least} to {most}")
            return []
        self._told_of_bad_message = False
        if sample_rate is None:
            return [samples]
        size = sample_rate // self._blocks_per_second
        waiting = np.concatenate((self._leftover, samples))
        filled = len(waiting) // size * size
        self._leftover = waiting[filled:]
        return [waiting[start : start + size] for start in range(0, filled, size)]
