"""A FLAC decoder that gets stuck or gives up doesn't hold the Sendspin input.

pyFLAC never ends if an empty chunk came while it was busy, and it gives up for
good at a chunk that was damaged.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

import numpy as np
import pytest

from tests.test_sendspin_flac_timing import (
    BLOCKS,
    Player,
    clear,
    flac,
    player,
    wait_until,
)

__all__ = ["flac", "player"]  # fixtures

pytest.importorskip("aiosendspin", exc_type=ImportError)

STREAM_LOGGER = "ledfx.sendspin.stream"


def ends_soon(action: Callable[[], None]) -> bool:
    """Whether action ends within some seconds. If not, its thread is left."""
    thread = threading.Thread(target=action, daemon=True)
    thread.start()
    thread.join(5)
    return not thread.is_alive()


def test_an_empty_chunk_does_not_hold_the_stream(
    player: Player,
    flac: tuple[bytes, list[bytes]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("ledfx.sendspin.stream._FLAC_END_SECONDS", 60)
    _, blocks = flac
    for number, block in enumerate(blocks):
        player.send(block, number)
    player.send(b"", BLOCKS)

    assert ends_soon(lambda: clear(player.stream))


class StuckDecoder:
    """Doesn't end until the test lets it go."""

    state: None = None

    def __init__(self, write_callback: Callable[..., None]) -> None:
        self.write = write_callback
        self.let_go = threading.Event()

    def process(self, data: bytes) -> None: ...

    def finish(self) -> None:
        self.let_go.wait(20)


def test_ledfx_goes_on_without_a_decoder_that_does_not_end(
    player: Player,
    flac: tuple[bytes, list[bytes]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr("ledfx.sendspin.stream._FLAC_END_SECONDS", 0.05)
    stream = player.stream
    monkeypatch.setattr("ledfx.sendspin.stream.pyflac.StreamDecoder", StuckDecoder)
    _, blocks = flac
    player.send(blocks[0], 0)
    stuck = stream._flac_decoder
    assert isinstance(stuck, StuckDecoder)

    with caplog.at_level(logging.WARNING, logger=STREAM_LOGGER):
        assert ends_soon(lambda: clear(stream))

    assert stream._flac_decoder is None
    assert "did not end" in caplog.text
    stuck.write(np.zeros((1200, 2), dtype=np.int16), 48000, 2, 1200)
    assert stream._chunk_buffer == []  # its audio comes too late
    stuck.let_go.set()


RUBBISH = b"\x01" * 500


def decoder_has_stopped(player: Player) -> bool:
    from pyflac.decoder import DecoderState

    decoder = player.stream._flac_decoder
    return decoder is not None and decoder.state is DecoderState.ABORTED


def test_the_music_goes_on_after_a_damaged_chunk(
    player: Player,
    flac: tuple[bytes, list[bytes]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("ledfx.sendspin.stream._FLAC_RESTART_SECONDS", 0)
    _, blocks = flac
    for number in range(9):  # leaves half a piece over
        player.send(blocks[number], number)
    player.send(RUBBISH, 9)
    wait_until(lambda: decoder_has_stopped(player))
    player.stream._chunk_buffer.clear()

    for number in range(12, BLOCKS):
        player.send(blocks[number], number)
    wait_until(lambda: player.blocks_decoded() == BLOCKS - 12)

    late = player.late_ms()
    assert late == pytest.approx([0] * len(late), abs=0.1)


def test_a_stream_of_rubbish_starts_no_decoder_after_the_other(
    player: Player, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("ledfx.sendspin.stream._FLAC_RESTART_SECONDS", 60)
    with caplog.at_level(logging.INFO, logger=STREAM_LOGGER):
        for number in range(20):
            player.send(RUBBISH, number)
            time.sleep(0.005)
    wait_until(lambda: decoder_has_stopped(player))

    assert caplog.text.count("Creating pyFLAC StreamDecoder") == 1
