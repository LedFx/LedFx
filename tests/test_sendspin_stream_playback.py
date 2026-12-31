"""Which audio LedFx hears of what a Sendspin server sends, and when."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

import numpy as np
import pytest

pytest.importorskip("aiosendspin", exc_type=ImportError)

from aiosendspin.client.models import AudioFormat, PCMFormat
from aiosendspin.models import AudioCodec

from ledfx.sendspin.playback import PlaybackBuffer
from tests.test_utilities.fake_sendspin import (
    PCM,
    PIECE,
    PIECE_US,
    RATE,
    FakeServer,
    Heard,
    open_stream,
    wait_until,
)
from tests.test_utilities.logged import logged
from tests.test_utilities.sendspin_messages import clear_of

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from numpy.typing import NDArray

SOON_US = 500_000


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> FakeServer:
    return FakeServer(monkeypatch)


@pytest.fixture
def heard(server: FakeServer) -> Iterator[Heard]:
    """Of a stream that is open."""
    heard = Heard(server)
    with open_stream(server, heard):
        server.start_stream()
        yield heard


def hear_all(server: FakeServer, heard: Heard) -> list[float]:
    """The values of all audio that is to play in the next seconds."""
    end = 0.0625
    server.send(end, PIECE, server.clock_us + 10_000_000)
    server.clock_us += 10_000_000
    wait_until(lambda: end in heard.values())
    return heard.values()[:-1]


def test_audio_plays_when_the_clients_clock_says_so(
    server: FakeServer, heard: Heard
) -> None:
    """aiosendspin's clock and the loop's drift apart by seconds."""
    server.send(0.5, 4 * PIECE, server.clock_us + SOON_US)
    time.sleep(0.05)
    assert heard.pieces == []

    server.clock_us += SOON_US + PIECE_US + 100
    wait_until(lambda: len(heard.pieces) == 2)
    time.sleep(0.05)
    assert heard.values() == [0.5, 0.5]


@pytest.mark.parametrize("jump_us", [480_000, -480_000])
def test_pcm_plays_at_its_own_time_after_a_jump(
    server: FakeServer, heard: Heard, jump_us: int
) -> None:
    begin = server.clock_us + SOON_US
    server.send(0.5, 480, begin)
    play_us = begin + 10_000 + jump_us
    server.send(0.25, PIECE, play_us)

    server.clock_step_us = 4000
    wait_until(lambda: bool(heard.pieces))
    [(heard_us, _)] = heard.pieces
    assert play_us <= heard_us < play_us + server.clock_step_us
    assert heard.values() == [0.25]


def test_audio_that_comes_far_too_late_is_told_once(
    server: FakeServer, heard: Heard, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        for _ in range(2):
            server.send(0.5, 3 * PIECE, server.clock_us - 5_000_000)

    assert hear_all(server, heard) == []
    assert len(logged(caplog, "ledfx.sendspin.playback")) == 1


def test_audio_that_comes_a_little_late_is_only_left_out(
    server: FakeServer, heard: Heard, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        server.send(0.5, 4 * PIECE, server.clock_us - 2 * PIECE_US - 100)

    assert hear_all(server, heard) == [0.5]
    assert not logged(caplog, "ledfx.sendspin.playback")


def end_stream(server: FakeServer) -> None:
    server.tell("stream_end", ["player"])


def end_all_streams(server: FakeServer) -> None:
    server.tell("stream_end", None)


def clear(server: FakeServer) -> None:
    server.tell("stream_clear", clear_of("player"))


def pause(server: FakeServer) -> None:
    server.set_playback_speed(0)


def drop_and_connect_again(server: FakeServer) -> None:
    server.tell("disconnect")
    server.wait_until_connected()


@pytest.mark.parametrize(
    "interrupt",
    [
        FakeServer.start_stream,
        end_stream,
        end_all_streams,
        clear,
        pause,
        drop_and_connect_again,
    ],
)
def test_nothing_from_before_an_interruption_is_heard_after_it(
    server: FakeServer, heard: Heard, interrupt: Callable[[FakeServer], None]
) -> None:
    server.send(0.5, 2 * PIECE + 20, server.clock_us + SOON_US)  # leaves a part over
    interrupt(server)
    server.send(0.25, PIECE, server.clock_us + 2 * SOON_US)

    assert hear_all(server, heard) == [0.25]


def test_what_happens_to_the_cover_does_not_interrupt_the_audio(
    server: FakeServer, heard: Heard
) -> None:
    from aiosendspin.models.core import StreamStartMessage, StreamStartPayload

    server.send(0.5, PIECE, server.clock_us + SOON_US)
    server.tell("stream_start", StreamStartMessage(StreamStartPayload()))
    server.tell("stream_clear", clear_of("visualizer"))
    server.tell("stream_end", ["artwork"])

    assert hear_all(server, heard) == [0.5]


def test_a_clear_from_a_time_on_keeps_the_audio_before_it(
    server: FakeServer, heard: Heard
) -> None:
    from aiosendspin.models.core import StreamClearMessage, StreamClearPayload

    begin = server.clock_us + SOON_US
    for number, value in enumerate((0.125, 0.25, 0.5)):
        server.send(value, PIECE, begin + number * PIECE_US)
    server.send(0.75, 20, begin + 3 * PIECE_US)
    later = StreamClearPayload(from_timestamp=begin + PIECE_US)
    server.tell("stream_clear", StreamClearMessage(later))
    server.send(0.875, PIECE, begin + PIECE_US)

    assert hear_all(server, heard) == [0.125, 0.875]


def test_a_failing_callback_does_not_end_the_audio(
    server: FakeServer, caplog: pytest.LogCaptureFixture
) -> None:
    heard = Heard(server)

    def fail_once(
        samples: NDArray[np.float32], frames: int, time: object, status: object
    ) -> None:
        if "no effect" not in caplog.text:
            raise ValueError("no effect")
        heard(samples, frames, time, status)

    with open_stream(server, fail_once):
        server.send(0.5, 2 * PIECE, server.clock_us + SOON_US)
        assert hear_all(server, heard) == [0.5]


def test_plain_sound_from_the_lowest_to_the_highest_sample(server: FakeServer) -> None:
    samples = [-32768, -1, 0, 1, 32767] * (PIECE // 5)
    heard = Heard(server)
    with open_stream(server, heard):
        audio = np.array(samples, dtype="<i2").tobytes()
        server.tell("audio_chunk", server.clock_us, audio, PCM, 0)
        wait_until(lambda: bool(heard.pieces))
    [(_, piece)] = heard.pieces
    assert (piece * 32768).tolist() == samples


@pytest.mark.parametrize(
    ("codec", "channels", "bits"),
    [
        (AudioCodec.PCM, 2, 16),
        (AudioCodec.PCM, 1, 24),
        (AudioCodec.OPUS, 1, 16),
    ],
)
def test_audio_that_ledfx_did_not_ask_for_is_no_noise(
    server: FakeServer,
    caplog: pytest.LogCaptureFixture,
    codec: AudioCodec,
    channels: int,
    bits: int,
) -> None:
    """And told once a stream."""
    heard = Heard(server)
    with open_stream(server, heard):
        audio_format = AudioFormat(codec, PCMFormat(RATE, channels, bits))
        for _ in range(3):
            server.tell("audio_chunk", server.clock_us, b"\1" * 9600, audio_format, 0)
        server.send(0.5, PIECE, server.clock_us)
        wait_until(lambda: bool(heard.pieces))
    assert heard.values() == [0.5]
    assert len(logged(caplog, "ledfx.sendspin.stream")) == 1


@pytest.mark.parametrize("libsndfile_is_there", [True, False])
def test_plain_sound_comes_first_and_flac_only_if_ledfx_can_decode_it(
    server: FakeServer, monkeypatch: pytest.MonkeyPatch, libsndfile_is_there: bool
) -> None:
    monkeypatch.setattr("ledfx.flac.FLAC_AVAILABLE", libsndfile_is_there)
    with open_stream(server):
        [hello] = server.hellos

    codecs = [audio.codec.value for audio in hello.player_support.supported_formats]
    assert codecs == (["pcm", "flac"] if libsndfile_is_there else ["pcm"])


def samples_from(first: int, count: int) -> NDArray[np.float32]:
    return np.arange(first, first + count, dtype=np.float32)


def test_the_buffer_gives_each_piece_at_its_microsecond() -> None:
    """The second chunk makes a whole piece of what the first left over."""
    buffer = PlaybackBuffer()
    buffer.add(samples_from(0, PIECE + 200), 1000, RATE, now_us=0)
    second_us = 1000 + (PIECE + 200) * 1_000_000 // RATE
    buffer.add(samples_from(PIECE + 200, 600), second_us, RATE, now_us=0)

    for number, due_us in enumerate((1000, 1000 + PIECE_US)):
        assert buffer.take_due(due_us - 1) is None
        piece = buffer.take_due(due_us)
        assert piece is not None
        assert piece.tolist() == samples_from(number * PIECE, PIECE).tolist()
    assert buffer.take_due(10_000_000) is None


@pytest.mark.parametrize("jump_us", [5001, -5001])
def test_the_buffer_keeps_the_new_short_chunk_after_a_jump(jump_us: int) -> None:
    buffer = PlaybackBuffer()
    buffer.add(samples_from(0, 480), SOON_US, RATE, now_us=0)
    play_us = SOON_US + 10_000 + jump_us
    buffer.add(samples_from(480, 480), play_us, RATE, now_us=0)
    buffer.add(samples_from(960, PIECE - 480), play_us + 10_000, RATE, now_us=0)

    assert buffer.take_due(play_us - 1) is None
    piece = buffer.take_due(play_us)
    assert piece is not None
    np.testing.assert_array_equal(piece, samples_from(480, PIECE))


@pytest.mark.parametrize("jitter_us", [5000, -5000])
def test_the_buffer_joins_audio_with_a_little_jitter(jitter_us: int) -> None:
    buffer = PlaybackBuffer()
    buffer.add(samples_from(0, 480), SOON_US, RATE, now_us=0)
    play_us = SOON_US + 10_000 + jitter_us
    buffer.add(samples_from(480, PIECE - 480), play_us, RATE, now_us=0)

    piece = buffer.take_due(SOON_US)
    assert piece is not None
    np.testing.assert_array_equal(piece, samples_from(0, PIECE))


@pytest.mark.parametrize(
    ("jitter_us", "joins"),
    [(5_000, True), (-5_000, True), (5_001, False), (-5_001, False)],
)
def test_join_uses_the_exact_end_of_a_split_chunk(jitter_us: int, joins: bool) -> None:
    buffer = PlaybackBuffer()
    buffer.add(samples_from(0, 1_152), 1_000_000, RATE, now_us=0)
    assert buffer.take_due(1_000_000) is not None

    # The 800 queued samples and 352 remaining samples span exactly 24 ms.
    play_us = 1_024_000 + jitter_us
    buffer.add(samples_from(1_152, PIECE), play_us, RATE, now_us=0)
    due_us = 1_000_000 + PIECE_US if joins else play_us
    assert buffer.take_due(due_us - 1) is None
    piece = buffer.take_due(due_us)
    assert piece is not None
    np.testing.assert_array_equal(piece, samples_from(PIECE if joins else 1_152, PIECE))


def test_continuous_chunks_preserve_every_sample_without_timing_drift() -> None:
    buffer = PlaybackBuffer()
    chunk_size = 9_599
    total = 700 * chunk_size
    for start in range(0, total, chunk_size):
        play_us = 1_000_000 + start * 1_000_000 // RATE
        buffer.add(samples_from(start, chunk_size), play_us, RATE, now_us=0)

    # Complete the last piece so the check includes the final leftover.
    padding = PIECE - total % PIECE
    end_us = 1_000_000 + total * 1_000_000 // RATE
    buffer.add(samples_from(total, padding), end_us, RATE, now_us=0)
    for start in range(0, total, PIECE):
        due_us = 1_000_000 + start * 1_000_000 // RATE
        assert buffer.take_due(due_us - 1) is None
        piece = buffer.take_due(due_us)
        assert piece is not None
        np.testing.assert_array_equal(piece, samples_from(start, PIECE))
    assert buffer.clear() == 0


def test_the_buffer_does_not_join_audio_at_different_rates() -> None:
    buffer = PlaybackBuffer()
    buffer.add(samples_from(0, 480), SOON_US, RATE, now_us=0)
    play_us = SOON_US + 10_000
    buffer.add(samples_from(480, PIECE), play_us, 44100, now_us=0)

    assert buffer.take_due(play_us - 1) is None
    piece = buffer.take_due(play_us)
    assert piece is not None
    np.testing.assert_array_equal(piece, samples_from(480, PIECE))


def test_an_empty_chunk_leaves_the_rest_of_the_piece_alone() -> None:
    buffer = PlaybackBuffer()
    buffer.add(samples_from(0, 480), SOON_US, RATE, now_us=0)
    buffer.add(samples_from(0, 0), 0, 44100, now_us=0)
    buffer.add(samples_from(480, PIECE - 480), SOON_US + 10_000, RATE, now_us=0)

    piece = buffer.take_due(SOON_US)
    assert piece is not None
    np.testing.assert_array_equal(piece, samples_from(0, PIECE))


def test_the_buffer_puts_audio_in_the_order_of_its_times() -> None:
    buffer = PlaybackBuffer()
    for play_us in (3000, 1000, 2000, 2000):
        buffer.add(samples_from(play_us, PIECE), play_us, RATE, now_us=0)

    assert buffer.clear(from_us=3000) == 1
    pieces = [buffer.take_due(5000) for _ in range(3)]
    assert [piece[0] for piece in pieces if piece is not None] == [1000, 2000, 2000]
    assert buffer.clear() == 0
