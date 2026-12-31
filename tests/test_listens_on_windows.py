"""LedFx's page on Windows, with a Python that has gh-93821: LedFxLoop goes on
listening after a connection that ended before it was accepted."""

import asyncio
import logging
import struct
from types import SimpleNamespace

import pytest

from ledfx import name_lookup
from ledfx.name_lookup import LedFxLoop
from tests.test_utilities.logged import logged

pytestmark = pytest.mark.skipif(
    not hasattr(name_lookup, "_Proactor"), reason="this Python goes on by itself"
)


async def greet(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    writer.write(b"hello")
    writer.close()


async def greeting(port: int) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        return await asyncio.wait_for(reader.read(), 10)
    finally:
        writer.close()


@pytest.mark.parametrize("error", [64, 5])
def test_only_a_connection_that_ended_is_passed_over(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, error: int
) -> None:
    """64 is ERROR_NETNAME_DELETED. After any other error, asyncio stops as before."""
    failures = [OSError(22, "gone", None, error) for _ in range(3)]

    def pack(layout: str, *values: object) -> bytes:
        """asyncio calls this for each connection that it accepts."""
        if failures:
            raise failures.pop()
        return struct.pack(layout, *values)

    async def serve() -> bytes:
        server = await asyncio.start_server(greet, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        for _ in range(3):
            _, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.close()
        try:
            return await greeting(port)
        finally:
            server.close()
            with pytest.raises(OSError):
                await greeting(port)

    monkeypatch.setattr("asyncio.windows_events.struct", SimpleNamespace(pack=pack))
    caplog.set_level(logging.DEBUG, "ledfx.name_lookup")
    loop = LedFxLoop()
    try:
        if error == 64:
            assert loop.run_until_complete(serve()) == b"hello"
            assert len(logged(caplog, "ledfx.name_lookup", logging.DEBUG)) == 3
        else:
            with pytest.raises(OSError):
                loop.run_until_complete(serve())
    finally:
        loop.close()
