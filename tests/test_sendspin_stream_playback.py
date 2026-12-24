"""Which audio LedFx hears of what a Sendspin server sends, and when."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

import numpy as np
import pytest

pytest.importorskip("aiosendspin", exc_type=ImportError)

from tests.test_utilities.fake_sendspin import (
    PIECE,
    PIECE_US,
    FakeServer,
    Heard,
    open_stream,
    wait_until,
)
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


def test_audio_that_comes_far_too_late_is_told_once(
    server: FakeServer, heard: Heard, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        for _ in range(2):
            server.send(0.5, 3 * PIECE, server.clock_us - 5_000_000)

    assert hear_all(server, heard) == []
    assert caplog.text.count("late sub-chunks") == 1


def test_audio_that_comes_a_little_late_is_only_left_out(
    server: FakeServer, heard: Heard, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        server.send(0.5, 4 * PIECE, server.clock_us - 2 * PIECE_US - 100)

    assert hear_all(server, heard) == [0.5]
    assert "late sub-chunks" not in caplog.text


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
