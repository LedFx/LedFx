"""While no Sendspin audio arrives, effects hear silence (#2249).

A microphone in a quiet room still delivers samples, so effects fade out.
A paused, stopped or reconnecting Sendspin stream delivered nothing, and
effects held their last frame. The stream now hands LedFx silence, one
sub-chunk per sub-chunk period, whenever no audio has been delivered for
two periods.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import numpy as np
import pytest
from numpy.typing import NDArray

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


def test_with_no_audio_yet_it_delivers_a_sub_chunk_of_silence(
    stream: SendspinAudioStream, delivered: Delivered
) -> None:
    stream._deliver_silence_if_quiet(now=100.0)

    [block] = delivered.blocks
    assert block.dtype == np.float32
    assert block.shape == (800,)
    assert not block.any()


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

    assert len(delivered.blocks) == 1


async def test_the_feed_runs_at_the_sub_chunk_rate_while_the_stream_is_open(
    stream: SendspinAudioStream, delivered: Delivered
) -> None:
    feed = asyncio.create_task(stream._feed_silence())
    await asyncio.sleep(10 * PERIOD)
    stream._active = False
    await asyncio.wait_for(feed, timeout=1.0)

    assert 5 <= len(delivered.blocks) <= 12
    assert not any(block.any() for block in delivered.blocks)
