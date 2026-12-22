"""A close LedFx asks for is not a server drop (#2247).

Closing the stream disconnects the Sendspin client, which tells the stream's
disconnect listener, as a server drop does. Only a drop is worth a warning
and a reconnect; a close LedFx asked for logs at debug.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import pytest

if TYPE_CHECKING:
    from aiosendspin.client.models import ServerInfo

    from ledfx.sendspin.stream import SendspinAudioStream

pytest.importorskip("aiosendspin")

STREAM_LOGGER = "ledfx.sendspin.stream"


class FakeClient:
    """Stands in for aiosendspin's SendspinClient: connects at once, and
    tells its disconnect listener when it disconnects, as the real one does
    when its connection closes."""

    def __init__(self) -> None:
        self.disconnect_listener: Callable[[], None] | None = None
        self.artwork_listener: Callable[[int, bytes], None] | None = None
        self.server_info: ServerInfo | None = None

    def add_disconnect_listener(self, callback: Callable[[], None]) -> None:
        self.disconnect_listener = callback

    def add_audio_chunk_listener(self, callback: Callable[..., None]) -> None:
        pass

    add_stream_start_listener = add_audio_chunk_listener
    add_stream_end_listener = add_audio_chunk_listener
    add_stream_clear_listener = add_audio_chunk_listener
    add_metadata_listener = add_audio_chunk_listener
    add_server_command_listener = add_audio_chunk_listener

    def add_artwork_listener(self, callback: Callable[[int, bytes], None]) -> None:
        self.artwork_listener = callback

    async def connect(self, url: str) -> None:
        pass

    async def disconnect(self) -> None:
        self.server_drops()

    def server_drops(self) -> None:
        assert self.disconnect_listener is not None
        self.disconnect_listener()


@pytest.fixture
def stream() -> SendspinAudioStream:
    from ledfx.sendspin.stream import SendspinAudioStream

    stream = SendspinAudioStream(
        config={"server_url": "ws://localhost:1234"},
        callback=print,
        instance_id="test-instance",
    )
    stream._active = True  # as start() leaves it
    return stream


def warnings_logged(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == STREAM_LOGGER and record.levelno >= logging.WARNING
    ]


async def test_a_close_ledfx_asks_for_logs_no_warning(
    stream: SendspinAudioStream, caplog: pytest.LogCaptureFixture
) -> None:
    client = FakeClient()
    with (
        patch("ledfx.sendspin.stream.SendspinClient", return_value=client),
        caplog.at_level(logging.DEBUG, logger=STREAM_LOGGER),
    ):
        connection = asyncio.create_task(stream._connect_and_receive())
        await asyncio.sleep(0.05)  # connected, waiting for the stop
        stream.stop()
        assert stream._stop_event is not None
        stream._stop_event.set()  # stop() hands this to the stream's own loop
        await connection

    assert warnings_logged(caplog) == []
    assert "Sendspin connection closed" in caplog.text


async def test_a_server_drop_still_warns_and_reconnects(
    stream: SendspinAudioStream, caplog: pytest.LogCaptureFixture
) -> None:
    client = FakeClient()
    with (
        patch("ledfx.sendspin.stream.SendspinClient", return_value=client),
        caplog.at_level(logging.DEBUG, logger=STREAM_LOGGER),
    ):
        connection = asyncio.create_task(stream._connect_and_receive())
        await asyncio.sleep(0.05)
        client.server_drops()
        with pytest.raises(ConnectionError, match="disconnected"):
            await connection

    assert any("triggering reconnect" in message for message in warnings_logged(caplog))


async def test_a_failed_playback_reconnects(
    stream: SendspinAudioStream, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The scheduler hands the received audio to LedFx. When it failed, the
    connection stayed up, and LedFx heard nothing until it was closed."""

    async def fails() -> None:
        raise ValueError("no clock")

    monkeypatch.setattr(stream, "_playback_scheduler", fails)
    with (
        patch("ledfx.sendspin.stream.SendspinClient", return_value=FakeClient()),
        pytest.raises(ValueError, match="no clock"),
    ):
        await asyncio.wait_for(stream._connect_and_receive(), timeout=2)


def test_a_failed_watchdog_is_logged_while_the_stream_plays(
    stream: SendspinAudioStream,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Nothing awaits it. asyncio told of the failure only once the stream
    was closed, maybe days later."""

    async def fails() -> None:
        raise ValueError("no watchdog")

    logged_while_it_played: list[bool] = []

    async def plays() -> None:
        await asyncio.sleep(0.05)
        logged_while_it_played.append("no watchdog" in caplog.text)

    monkeypatch.setattr(stream, "_heartbeat_watchdog_loop", fails)
    monkeypatch.setattr(stream, "_reconnect_loop", plays)

    stream._run_client()

    assert logged_while_it_played == [True]


async def test_now_playing_gets_the_covers_and_is_cleared_on_a_disconnect(
    stream: SendspinAudioStream,
) -> None:
    client = FakeClient()
    now_playing = MagicMock()
    stream._now_playing_provider = now_playing
    with patch("ledfx.sendspin.stream.SendspinClient", return_value=client):
        connection = asyncio.create_task(stream._connect_and_receive())
        await asyncio.sleep(0.05)
        assert client.artwork_listener == now_playing.on_artwork
        now_playing.clear.assert_not_called()

        client.server_drops()
        with pytest.raises(ConnectionError, match="disconnected"):
            await connection

    now_playing.clear.assert_called_once_with()


@pytest.mark.parametrize("ends_by", [ConnectionError, asyncio.CancelledError])
async def test_the_wait_grows_until_a_connection_lasts(
    stream: SendspinAudioStream, ends_by: type[BaseException]
) -> None:
    """The third connection lasts a minute, the others end at once. It ends as the
    server goes, or as the watchdog cancels it."""
    now = 0.0
    connections = 0
    waits: list[float] = []

    async def connect() -> None:
        nonlocal now, connections
        connections += 1
        if connections == 3:
            now += 60
            raise ends_by
        raise ConnectionError("gone")

    async def wait_for(
        stopped: Coroutine[object, object, bool], timeout: float
    ) -> None:
        stopped.close()
        waits.append(timeout)
        stream._active = len(waits) < 9
        raise TimeoutError

    async def no_sleep(seconds: float) -> None:
        pass

    stream_asyncio = SimpleNamespace(
        **{name: getattr(asyncio, name) for name in dir(asyncio) if name[0] != "_"}
    )
    stream_asyncio.wait_for = wait_for
    stream_asyncio.sleep = no_sleep
    stream_asyncio.get_running_loop = lambda: SimpleNamespace(time=lambda: now)
    stream._stop_event = asyncio.Event()
    with (
        patch.object(stream, "_connect_and_receive", connect),
        patch("ledfx.sendspin.stream.asyncio", stream_asyncio),
    ):
        await stream._reconnect_loop()

    assert waits == [1, 2, 1, 2, 4, 8, 16, 30, 30]
