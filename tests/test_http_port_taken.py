"""LedFx stops when it can't listen, after two seconds in which a tray icon can
show why. The loop goes on running meanwhile."""

import asyncio
import contextlib
import errno
import socket
from unittest.mock import AsyncMock, MagicMock

import pytest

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


async def _told_when_it_cannot_listen(
    monkeypatch: pytest.MonkeyPatch, host: str, port: int
) -> str:
    """What the tray icon shows."""
    monkeypatch.setattr("ledfx.http_manager.asyncio.sleep", AsyncMock())
    core = MagicMock(loop=asyncio.get_running_loop())
    server = HttpServer(core, host, port, 0)
    await server.start()
    core.stop.assert_called_once_with(1)
    await server.stop()
    core.icon.notify.assert_called_once()
    return core.icon.notify.call_args.args[0]


async def test_a_port_that_is_taken(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with socket.create_server(("127.0.0.1", 0)) as other_program:
        port = other_program.getsockname()[1]
        told = await _told_when_it_cannot_listen(monkeypatch, "127.0.0.1", port)

    assert f"Something is running on port {port}. Is LedFx already running?" in told
    assert "Is LedFx already running?" in caplog.text


async def test_a_port_that_the_system_refuses(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Nothing runs there: Windows keeps some ports for itself, and Linux those
    below 1024 for root."""
    site = MagicMock()
    site.return_value.start = AsyncMock(side_effect=PermissionError(errno.EACCES, "no"))
    monkeypatch.setattr("ledfx.http_manager.web.TCPSite", site)

    told = await _told_when_it_cannot_listen(monkeypatch, "127.0.0.1", 80)

    assert "This computer doesn't let LedFx use port 80." in told
    assert "This computer doesn't let LedFx use port 80." in caplog.text
    assert "running" not in told


async def test_an_address_that_the_computer_does_not_have(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The router gave it another one since somebody chose it under "Listen on"."""
    told = await _told_when_it_cannot_listen(monkeypatch, "192.0.2.7", 0)

    assert "LedFx can't listen on 192.0.2.7." in told
    assert "LedFx can't listen on 192.0.2.7." in caplog.text
    assert "running" not in told
