"""While no Sendspin audio arrives, effects hear silence (#2249).

A microphone in a quiet room still delivers samples, so effects fade out.
A paused, stopped or reconnecting Sendspin stream delivered nothing, and
effects held their last frame. Once audio has reached LedFx, the stream
now hands LedFx silence, one sub-chunk per sub-chunk period, whenever no
audio has been delivered for two periods. Before the first audio there is
no frame to hold, and no measurement either: the silence scene keeps an
unreachable server's volume unknown.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.sendspin import stream as stream_module

if TYPE_CHECKING:
    from ledfx.sendspin.stream import SendspinAudioStream

pytest.importorskip("aiosendspin")

PERIOD = 800 / 48000  # one 800-sample sub-chunk at 48 kHz


class Delivered:
    """The stream's callback: keeps every block of samples it is handed."""

    def __init__(self) -> None:
        self.blocks: list[NDArray[np.float32]] = []

    def __call__(
        self,
        samples: NDArray[np.float32],
        frames: int,
        time_info: object | None,
        status: object | None,
    ) -> None:
        assert frames == len(samples)
        self.blocks.append(samples)


@pytest.fixture
def delivered() -> Delivered:
    return Delivered()


@pytest.fixture
def stream(delivered: Delivered) -> SendspinAudioStream:
    from ledfx.sendspin.stream import SendspinAudioStream

    stream = SendspinAudioStream(
        config={"server_url": "ws://localhost:1234"},
        callback=delivered,
        instance_id="test-instance",
    )
    stream._active = True  # as start() leaves it
    return stream


def test_before_any_audio_it_delivers_nothing(
    stream: SendspinAudioStream, delivered: Delivered
) -> None:
    stream._deliver_silence_if_quiet(now=100.0)

    assert delivered.blocks == []


def test_audio_delivered_within_two_periods_is_left_alone(
    stream: SendspinAudioStream, delivered: Delivered
) -> None:
    stream._audio_delivered(at=100.0)

    stream._deliver_silence_if_quiet(now=100.0 + 1.9 * PERIOD)

    assert delivered.blocks == []


def test_silence_follows_once_audio_stops_for_two_periods(
    stream: SendspinAudioStream, delivered: Delivered
) -> None:
    stream._audio_delivered(at=100.0)

    stream._deliver_silence_if_quiet(now=100.0 + 2.1 * PERIOD)

    [block] = delivered.blocks
    assert block.dtype == np.float32
    assert block.shape == (800,)
    assert not block.any()


class FivePeriods:
    """Stands in for asyncio.sleep in the stream module: keeps each sleep
    asked for, and closes the stream after the fifth."""

    def __init__(self, stream: SendspinAudioStream) -> None:
        self.stream = stream
        self.sleeps: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        if len(self.sleeps) == 5:
            self.stream._active = False


async def test_the_feed_checks_once_a_period_while_the_stream_is_open(
    stream: SendspinAudioStream,
    delivered: Delivered,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream._audio_delivered(at=0.0)  # long ago: the feed is due every period
    periods = FivePeriods(stream)
    monkeypatch.setattr(stream_module.asyncio, "sleep", periods)

    await stream._feed_silence()

    assert periods.sleeps == pytest.approx([PERIOD] * 5)
    assert len(delivered.blocks) == 5
    assert not any(block.any() for block in delivered.blocks)
