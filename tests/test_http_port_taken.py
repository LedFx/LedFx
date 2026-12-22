"""LedFx stops when its port is taken, after two seconds in which a tray icon
can show why. The loop goes on running meanwhile."""

import asyncio
import contextlib
import socket
from unittest.mock import MagicMock

from ledfx.http_manager import HttpServer


async def test_the_loop_runs_on_while_the_reason_shows() -> None:
    core = MagicMock(icon=None, loop=asyncio.get_running_loop())
    with socket.create_server(("127.0.0.1", 0)) as other_program:
        port = other_program.getsockname()[1]
        server = HttpServer(core, "127.0.0.1", port, 0)
        starting = asyncio.create_task(server.start())
        done, _ = await asyncio.wait([starting], timeout=1)

        assert not done
        core.stop.assert_not_called()

        await starting
        core.stop.assert_called_once_with(1)
        with contextlib.suppress(asyncio.CancelledError):
            await server.stop()
