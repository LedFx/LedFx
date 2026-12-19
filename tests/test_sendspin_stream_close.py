"""A close LedFx asks for is not a server drop (#2247).

Closing the stream disconnects the Sendspin client, which tells the stream's
disconnect listener, as a server drop does. Only a drop is worth a warning
and a reconnect; a close LedFx asked for logs at debug.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

if TYPE_CHECKING:
    from ledfx.sendspin.stream import SendspinAudioStream

pytest.importorskip("aiosendspin")

STREAM_LOGGER = "ledfx.sendspin.stream"


class FakeClient:
    """Stands in for aiosendspin's SendspinClient: connects at once, and
    tells its disconnect listener when it disconnects, as the real one does
    when its connection closes."""

    def __init__(self) -> None:
        self.disconnect_listener: Callable[[], None] | None = None

    def add_disconnect_listener(self, callback: Callable[[], None]) -> None:
        self.disconnect_listener = callback

    def add_audio_chunk_listener(self, callback: Callable[..., None]) -> None:
        pass

    add_stream_start_listener = add_audio_chunk_listener
    add_stream_end_listener = add_audio_chunk_listener
    add_stream_clear_listener = add_audio_chunk_listener
    add_metadata_listener = add_audio_chunk_listener
    add_server_command_listener = add_audio_chunk_listener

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
