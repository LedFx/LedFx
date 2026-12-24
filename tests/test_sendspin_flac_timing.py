"""FLAC audio plays at the time its chunk was sent for (#3111).

As a stream starts, chunks arrive faster than they play. LedFx once gave their
audio the time of a later chunk: the lights were late for the first seconds.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock

import numpy as np
import pytest

from tests.test_utilities.flac_streams import BLOCK, RATE, flac_stream
from tests.test_utilities.sendspin_messages import clear_of

if TYPE_CHECKING:
    from aiosendspin.client import SendspinClient
    from aiosendspin.client.models import AudioFormat

    from ledfx.sendspin.stream import SendspinAudioStream

pytest.importorskip("aiosendspin", exc_type=ImportError)

BLOCKS = 75  # with 24 ms in each
PIECE = 800  # the samples in each piece of audio that waits to be played
STEP = 4  # samples in a row with the same value, to have enough values
FIRST_US = 1_000_000_000  # when the first sample plays


@pytest.fixture(scope="module")
def flac() -> tuple[bytes, list[bytes]]:
    """Audio whose values tell their place."""
    values = (np.arange(BLOCK * BLOCKS) // STEP).astype(np.int16)
    header, blocks = flac_stream(np.column_stack([values, values]))
    assert len(blocks) == BLOCKS
    return header, blocks


class ClientAtRest:
    """Stands in for the client: its clock and the server's stand at 0."""

    def compute_play_time(self, server_us: int) -> int:
        return server_us

    def now_us(self) -> int:
        return 0


class Player:
    """A stream that gets chunks from the test."""

    def __init__(self, header: bytes) -> None:
        from aiosendspin.client.models import AudioFormat, PCMFormat
        from aiosendspin.models import AudioCodec

        from ledfx.sendspin.stream import SendspinAudioStream

        self.stream: SendspinAudioStream = SendspinAudioStream(
            config={}, callback=lambda *_: None, instance_id="test-instance"
        )
        self.stream._client = cast("SendspinClient", ClientAtRest())
        self.stream._loop = MagicMock(spec=asyncio.AbstractEventLoop)
        self.stream._active = True
        self.format: AudioFormat = AudioFormat(
            AudioCodec.FLAC, PCMFormat(RATE, 2, 16), codec_header=header
        )

    def send(self, chunk: bytes, first_block: int) -> None:
        play_us = FIRST_US + first_block * BLOCK * 1_000_000 // RATE
        self.stream._audio_chunk_handler(play_us, chunk, self.format, 0)

    def late_ms(self) -> list[float]:
        """How much later than it should each queued piece of audio plays."""
        late: list[float] = []
        for play_us, _, samples in sorted(self.stream._chunk_buffer):
            place = round(float(samples[0]) * 32768) * STEP
            late.append((play_us - FIRST_US) / 1000 - place * 1000 / RATE)
        return late


@pytest.fixture
def player(flac: tuple[bytes, list[bytes]]) -> Player:
    header, _ = flac
    return Player(header)


def test_chunks_that_arrive_at_once_play_at_their_own_times(
    player: Player, flac: tuple[bytes, list[bytes]]
) -> None:
    _, blocks = flac
    for number, block in enumerate(blocks):
        player.send(block, number)

    late = player.late_ms()
    assert len(late) == BLOCKS * BLOCK // PIECE
    assert late == pytest.approx([0] * len(late), abs=0.1)


def test_all_blocks_of_a_chunk_follow_each_other(
    player: Player, flac: tuple[bytes, list[bytes]]
) -> None:
    """aiosendspin puts one in a chunk, but another server may put in more."""
    _, blocks = flac
    for number in range(0, 60, 3):
        player.send(b"".join(blocks[number : number + 3]), number)

    late = player.late_ms()
    assert late == pytest.approx([0] * len(late), abs=0.1)


def clear(stream: SendspinAudioStream) -> None:
    stream._stream_clear_handler(clear_of("player"))


def start_anew(stream: SendspinAudioStream) -> None:
    stream._stream_start_handler(MagicMock())


@pytest.mark.parametrize("interrupt", [clear, start_anew])
def test_audio_after_an_interruption_plays_at_its_own_time(
    player: Player,
    flac: tuple[bytes, list[bytes]],
    interrupt: Callable[[SendspinAudioStream], None],
) -> None:
    _, blocks = flac
    half = BLOCKS // 2
    for number in range(half):
        player.send(blocks[number], number)
    interrupt(player.stream)
    assert player.stream._chunk_buffer == []

    for number in range(half, BLOCKS):
        player.send(blocks[number], number)

    late = player.late_ms()
    assert late == pytest.approx([0] * len(late), abs=0.1)


RUBBISH = b"\x01" * 500


def test_the_music_goes_on_after_a_damaged_chunk(
    player: Player, flac: tuple[bytes, list[bytes]]
) -> None:
    _, blocks = flac
    for number in range(9):  # leaves a part of a piece over
        player.send(blocks[number], number)
    player.send(RUBBISH, 9)
    for number in range(10, BLOCKS):
        player.send(blocks[number], number)

    late = player.late_ms()
    assert late == pytest.approx([0] * len(late), abs=0.1)
    # Without the damaged block, and the parts of a piece before and after it
    assert len(late) == 9 * BLOCK // PIECE + (BLOCKS - 10) * BLOCK // PIECE


def test_an_empty_chunk_changes_nothing(
    player: Player, flac: tuple[bytes, list[bytes]]
) -> None:
    _, blocks = flac
    for number, block in enumerate(blocks):
        player.send(block, number)
        player.send(b"", number + 1)

    late = player.late_ms()
    assert len(late) == BLOCKS * BLOCK // PIECE
    assert late == pytest.approx([0] * len(late), abs=0.1)


def test_damaged_audio_is_told_once_a_stream(
    player: Player, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="ledfx.sendspin.stream"):
        for number in range(20):
            player.send(RUBBISH, number)
        assert caplog.text.count("damaged audio") == 1
        start_anew(player.stream)
        player.send(RUBBISH, 20)
    assert caplog.text.count("damaged audio") == 2
