"""FLAC audio plays at the time its chunk was sent for (#3111).

As a stream starts, chunks arrive faster than they play. LedFx once gave their
audio the time of a later chunk: the lights were late for the first seconds.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import numpy as np
import pytest

pytest.importorskip("aiosendspin", exc_type=ImportError)

from aiosendspin.client.models import AudioFormat, PCMFormat
from aiosendspin.models import AudioCodec

from tests.test_utilities.fake_sendspin import (
    PIECE,
    FakeServer,
    Heard,
    open_stream,
    wait_until,
)
from tests.test_utilities.flac_streams import BLOCK, RATE, flac_stream
from tests.test_utilities.logged import logged
from tests.test_utilities.sendspin_messages import clear_of

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

BLOCKS = 25  # with 24 ms in each
STEP = 4  # samples in a row with the same value, to have enough values
CLOCK_STEP_US = 4000


@pytest.fixture(scope="module")
def flac() -> tuple[bytes, list[bytes]]:
    """Audio whose values tell their place."""
    values = (np.arange(BLOCK * BLOCKS) // STEP + 1).astype(np.int16)
    header, blocks = flac_stream(np.column_stack([values, values]))
    assert len(blocks) == BLOCKS
    return header, blocks


class Player:
    """A server that sends FLAC, and the stream that plays it."""

    def __init__(self, server: FakeServer, heard: Heard, header: bytes) -> None:
        self.server = server
        self.heard = heard
        self._format = AudioFormat(
            AudioCodec.FLAC, PCMFormat(RATE, 2, 16), codec_header=header
        )
        self._first_us = server.clock_us + 1_000_000  # when the first sample plays

    def send(self, chunk: bytes, first_block: int) -> None:
        play_us = self._first_us + first_block * BLOCK * 1_000_000 // RATE
        self.server.tell("audio_chunk", play_us, chunk, self._format, 0)

    def late_ms(self, pieces: int) -> list[float]:
        """How much later than it should each of so many pieces is heard."""
        self.server.clock_us = self._first_us - 50_000
        self.server.clock_step_us = CLOCK_STEP_US
        wait_until(lambda: len(self.heard.pieces) >= pieces)
        late: list[float] = []
        for heard_us, samples in self.heard.pieces:
            place = (round(float(samples[0]) * 32768) - 1) * STEP
            late.append((heard_us - self._first_us) / 1000 - place * 1000 / RATE)
        return late


@pytest.fixture
def player(
    flac: tuple[bytes, list[bytes]], monkeypatch: pytest.MonkeyPatch
) -> Iterator[Player]:
    header, _ = flac
    server = FakeServer(monkeypatch)
    heard = Heard(server)
    with open_stream(server, heard):
        yield Player(server, heard, header)


def assert_in_time(late: list[float], pieces: int) -> None:
    """As exactly as the clock goes."""
    assert len(late) == pieces
    assert all(-0.1 < ms < CLOCK_STEP_US / 1000 + 0.1 for ms in late), late


def test_chunks_that_arrive_at_once_play_at_their_own_times(
    player: Player, flac: tuple[bytes, list[bytes]]
) -> None:
    _, blocks = flac
    for number, block in enumerate(blocks):
        player.send(block, number)

    pieces = BLOCKS * BLOCK // PIECE
    assert_in_time(player.late_ms(pieces), pieces)


@pytest.mark.parametrize(("before", "after"), [(0, 21), (20, 1)])
def test_flac_plays_at_its_own_time_after_a_jump(
    player: Player, flac: tuple[bytes, list[bytes]], before: int, after: int
) -> None:
    """The next block starts 20 blocks (480 ms) earlier or later than expected."""
    _, blocks = flac
    player.send(blocks[before], before)
    player.send(blocks[after], after)

    assert_in_time(player.late_ms(2), 2)
    starts = [round(float(samples[0]) * 32768) for _, samples in player.heard.pieces]
    assert starts == [number * BLOCK // STEP + 1 for number in sorted((before, after))]


def test_all_blocks_of_a_chunk_follow_each_other(
    player: Player, flac: tuple[bytes, list[bytes]]
) -> None:
    """aiosendspin puts one in a chunk, but another server may put in more."""
    _, blocks = flac
    for number in range(0, 24, 3):
        player.send(b"".join(blocks[number : number + 3]), number)

    pieces = 24 * BLOCK // PIECE
    assert_in_time(player.late_ms(pieces), pieces)


def clear(server: FakeServer) -> None:
    server.tell("stream_clear", clear_of("player"))


@pytest.mark.parametrize("interrupt", [clear, FakeServer.start_stream])
def test_audio_after_an_interruption_plays_at_its_own_time(
    player: Player,
    flac: tuple[bytes, list[bytes]],
    interrupt: Callable[[FakeServer], None],
) -> None:
    _, blocks = flac
    for number in range(10):
        player.send(blocks[number], number)
    interrupt(player.server)
    for number in range(10, BLOCKS):
        player.send(blocks[number], number)

    pieces = (BLOCKS - 10) * BLOCK // PIECE
    assert_in_time(player.late_ms(pieces), pieces)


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

    # Without the damaged block, and the parts of a piece before and after it
    pieces = 9 * BLOCK // PIECE + (BLOCKS - 10) * BLOCK // PIECE
    assert_in_time(player.late_ms(pieces), pieces)


def test_an_empty_chunk_changes_nothing(
    player: Player, flac: tuple[bytes, list[bytes]]
) -> None:
    _, blocks = flac
    for number, block in enumerate(blocks):
        player.send(block, number)
        player.send(b"", number + 1)

    pieces = BLOCKS * BLOCK // PIECE
    assert_in_time(player.late_ms(pieces), pieces)


def test_damaged_audio_is_told_once_a_stream(
    player: Player, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="ledfx.sendspin.stream"):
        for number in range(20):
            player.send(RUBBISH, number)
        assert len(logged(caplog, "ledfx.sendspin.stream")) == 1
        player.server.start_stream()
        player.send(RUBBISH, 20)
    assert len(logged(caplog, "ledfx.sendspin.stream")) == 2
