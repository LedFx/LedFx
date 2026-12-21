"""Web audio is analysed in blocks of 1/60 s, whatever the browser's are."""

from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from ledfx.api import websocket
from ledfx.api.websocket import WebAudioStream, websocket_handlers

CLIENT = "browser-tab"


class Blocks:
    """An audio callback that keeps the blocks it is given."""

    def __init__(self) -> None:
        self.received: list[np.ndarray] = []

    def __call__(
        self, block: np.ndarray, frames: None, time: None, status: None
    ) -> None:
        self.received.append(np.array(block))


@contextmanager
def web_audio() -> Iterator[Blocks]:
    """What LedFx's audio callback gets from CLIENT's open stream."""
    blocks = Blocks()
    stream = WebAudioStream(CLIENT, blocks, blocks_per_second=60)
    stream.start()
    with (
        patch.object(websocket, "ACTIVE_AUDIO_STREAM", stream),
        patch.dict(websocket.WEB_AUDIO_CLIENTS, clear=True),
    ):
        yield blocks


@pytest.fixture
def blocks() -> Iterator[Blocks]:
    """web_audio(), with CLIENT started."""
    with web_audio() as blocks:
        send("audio_stream_start")
        yield blocks


def send(message_type: str, data: object = None) -> None:
    message = {"type": message_type, "client": CLIENT, "data": data}
    websocket_handlers[message_type](MagicMock(), message)


@pytest.mark.parametrize(
    ("sample_rate", "block_size"), [(48000, 800), (44100, 735), (96000, 1600)]
)
def test_a_block_is_a_sixtieth_of_a_second(
    blocks: Blocks, sample_rate: int, block_size: int
) -> None:
    sent = np.arange(10 * 1024, dtype=np.float32)
    send("audio_stream_config", {"sampleRate": sample_rate, "bufferSize": 1024})

    for start in range(0, len(sent), 1024):
        send("audio_stream_data", sent[start : start + 1024].tolist())

    assert {len(block) for block in blocks.received} == {block_size}
    assert len(blocks.received) == len(sent) // block_size
    # No sample is lost, repeated or moved.
    heard = np.concatenate(blocks.received)
    np.testing.assert_array_equal(heard, sent[: len(heard)])


@pytest.mark.parametrize(
    "config",
    [None, {}, {"sampleRate": None}, {"sampleRate": "48000"}, {"sampleRate": 0}],
)
def test_without_a_sample_rate_each_message_is_a_block(
    blocks: Blocks, config: object
) -> None:
    send("audio_stream_config", config)

    send("audio_stream_data", [0.5] * 1024)

    assert [len(block) for block in blocks.received] == [1024]


STARTED = [("audio_stream_start", None), ("audio_stream_config", {"sampleRate": 44100})]


@pytest.mark.parametrize(
    "earlier",
    [
        pytest.param([], id="no start"),
        pytest.param([("audio_stream_start", None)], id="start"),
        pytest.param([*STARTED, ("audio_stream_stop", None)], id="stopped"),
        pytest.param(STARTED, id="new rate while running"),
        pytest.param(
            [*STARTED, ("audio_stream_start", None)], id="left without a stop"
        ),
    ],
)
def test_the_last_sample_rate_counts_whatever_came_before(
    earlier: list[tuple[str, object]],
) -> None:
    # The frontend sends a start only for its Start button. A change of its
    # settings sends a stop, then the new config and audio.
    with web_audio() as blocks:
        for message_type, data in earlier:
            send(message_type, data)
        send("audio_stream_config", {"sampleRate": 48000})

        send("audio_stream_data", [0.5] * 1024)

        assert [len(block) for block in blocks.received] == [800]
        assert CLIENT in websocket.WEB_AUDIO_CLIENTS


@pytest.mark.parametrize(
    "later",
    [
        pytest.param(("audio_stream_start", None), id="started again"),
        pytest.param(("audio_stream_config", {}), id="config without a rate"),
        pytest.param(("audio_stream_stop", None), id="stopped"),
    ],
)
def test_an_earlier_sample_rate_is_not_kept(later: tuple[str, object]) -> None:
    with web_audio() as blocks:
        for message_type, data in [*STARTED, later]:
            send(message_type, data)

        send("audio_stream_data", [0.5] * 1024)

        assert [len(block) for block in blocks.received] == [1024]


def test_a_message_of_more_than_a_second_is_dropped(blocks: Blocks) -> None:
    send("audio_stream_config", {"sampleRate": 8000})

    send("audio_stream_data", [0.5] * 8001)
    assert blocks.received == []

    send("audio_stream_data", [0.5] * 8000)
    assert len(blocks.received) == 8000 // 133


def test_a_stopped_client_is_not_listed() -> None:
    with web_audio():
        for message_type, data in [*STARTED, ("audio_stream_stop", None)]:
            send(message_type, data)

        assert CLIENT not in websocket.WEB_AUDIO_CLIENTS
