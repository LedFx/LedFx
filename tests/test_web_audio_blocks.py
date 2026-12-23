"""Web audio is analysed in blocks of 1/60 s, whatever the browser's are."""

from collections.abc import Generator, Iterator
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import numpy as np
import pybase64
import pytest

from ledfx.api import websocket
from ledfx.api.websocket import WebAudioStream, websocket_handlers
from ledfx.events import AudioDeviceListChangedEvent, Event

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
def web_audio() -> Generator[Blocks, None, None]:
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


def send(
    message_type: str, data: object = None, connection: MagicMock | None = None
) -> None:
    message = {"type": message_type, "client": CLIENT, "data": data}
    websocket_handlers[message_type](connection or MagicMock(), message)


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


def test_without_a_sample_rate_a_message_has_a_limit_too(blocks: Blocks) -> None:
    send("audio_stream_data", [0.5] * 96001)
    assert blocks.received == []

    send("audio_stream_data", [0.5] * 96000)
    assert [len(block) for block in blocks.received] == [96000]


@pytest.mark.parametrize("config", [None, {"sampleRate": 8000}])
def test_messages_that_are_too_long_are_logged_once(
    blocks: Blocks, config: object, caplog: pytest.LogCaptureFixture
) -> None:
    """A client can send them without end. After a good one, the next is news."""
    send("audio_stream_config", config)
    for _ in range(3):
        send("audio_stream_data", [0.5] * 96001)
    assert len(caplog.messages) == 1
    assert "Dropped web audio from browser-tab: 96001 samples" in caplog.text

    send("audio_stream_data", [0.5] * 1024)
    send("audio_stream_data", [0.5] * 96001)
    assert len(caplog.messages) == 2


@pytest.mark.parametrize("too_short", [[], [0.5]], ids=["no samples", "one sample"])
def test_without_a_sample_rate_a_message_can_be_too_short(
    blocks: Blocks, too_short: list[float], caplog: pytest.LogCaptureFixture
) -> None:
    """LedFx takes it as a sixtieth of a second, and can't stretch it that far."""
    for _ in range(3):
        send("audio_stream_data", too_short)
    assert blocks.received == []
    assert len(caplog.messages) == 1

    send("audio_stream_data", [0.5, 0.5])
    assert [len(block) for block in blocks.received] == [2]


@pytest.mark.parametrize("config", [None, {"sampleRate": 8000}])
def test_a_message_without_samples_is_no_good_one(
    blocks: Blocks, config: object, caplog: pytest.LogCaptureFixture
) -> None:
    """Else each long message after one is news."""
    send("audio_stream_config", config)
    for _ in range(3):
        send("audio_stream_data", [0.5] * 96001)
        send("audio_stream_data", [])
    assert len(caplog.messages) == 1


@pytest.mark.parametrize(
    ("message_type", "bad"),
    [
        ("audio_stream_data", "123"),
        ("audio_stream_data", ["0.5"]),
        ("audio_stream_data_v2", None),
        ("audio_stream_data_v2", 7),
        ("audio_stream_data_v2", "abc"),
        ("audio_stream_data_v2", "\u00e9"),
        ("audio_stream_data_v2", pybase64.b64encode(b"\x01\x00\x02").decode()),
    ],
)
def test_text_messages_that_are_no_audio_are_logged_once(
    blocks: Blocks, message_type: str, bad: object, caplog: pytest.LogCaptureFixture
) -> None:
    for _ in range(3):
        send(message_type, bad)
        send("audio_stream_data", [0.5] * 96001)  # still the same run
    assert blocks.received == []
    [line] = caplog.records
    assert "Dropped web audio from browser-tab" in line.getMessage()
    assert line.exc_info is None

    send("audio_stream_data", [0.5] * 1024)
    send(message_type, bad)
    assert len(caplog.records) == 2


@pytest.mark.parametrize("first", ["audio_stream_start", "audio_stream_config"])
def test_clients_hear_when_a_browser_becomes_an_input_and_when_it_goes(
    first: str,
) -> None:
    fired: list[tuple[Event, bool]] = []

    def heard(event: Event) -> None:
        fired.append((event, CLIENT in websocket.WEB_AUDIO_CLIENTS))

    def told() -> list[bool]:
        """Whether the input was in the list, at each notice since last asked."""
        assert all(isinstance(e, AudioDeviceListChangedEvent) for e, _ in fired)
        listed = [was_listed for _, was_listed in fired]
        fired.clear()
        return listed

    connection = MagicMock()
    connection._ledfx.events.fire_event = heard
    with web_audio():
        send(first, connection=connection)
        assert told() == [True]
        # The same input, with another sample rate.
        send("audio_stream_config", {"sampleRate": 48000}, connection)
        send("audio_stream_start", connection=connection)
        assert told() == []
        send("audio_stream_stop", connection=connection)
        assert told() == [False]
        send("audio_stream_stop", connection=connection)
        assert told() == []


def test_a_stopped_client_is_not_listed() -> None:
    with web_audio():
        for message_type, data in [*STARTED, ("audio_stream_stop", None)]:
            send(message_type, data)

        assert CLIENT not in websocket.WEB_AUDIO_CLIENTS
