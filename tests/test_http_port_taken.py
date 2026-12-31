"""LedFx stops when it can't listen, after two seconds in which a tray icon can
show why. The loop goes on running meanwhile."""

import asyncio
import contextlib
import errno
import json
import logging
import socket
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx.http_manager import HttpServer
from tests.test_utilities.running_ledfx import (
    PORT_TAKEN,
    START_TIMEOUT,
    RunningLedFx,
)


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


def _refuse_to_listen(monkeypatch: pytest.MonkeyPatch, error: OSError) -> None:
    site = MagicMock()
    site.return_value.start = AsyncMock(side_effect=error)
    monkeypatch.setattr("ledfx.http_manager.web.TCPSite", site)


async def test_a_port_that_is_taken(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with socket.create_server(("127.0.0.1", 0)) as other_program:
        port = other_program.getsockname()[1]
        told = await _told_when_it_cannot_listen(monkeypatch, "127.0.0.1", port)

    assert f"Something is running on port {port}. Is LedFx already running?" in told
    assert "Is LedFx already running?" in caplog.text
    # No fault of LedFx: an error would send a crash report.
    assert {r.levelno for r in caplog.records} == {logging.WARNING}


async def test_ledfx_stops_also_when_the_reason_cannot_be_shown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("ledfx.http_manager.asyncio.sleep", AsyncMock())
    core = MagicMock(loop=asyncio.get_running_loop())
    core.icon.notify.side_effect = OSError("no notifications here")
    with socket.create_server(("127.0.0.1", 0)) as other_program:
        server = HttpServer(core, "127.0.0.1", other_program.getsockname()[1], 0)
        assert not await server.start()
        await server.stop()
    core.stop.assert_called_once_with(1)


async def test_a_port_that_the_system_refuses(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Nothing runs there: Windows keeps some ports for itself, and Linux those
    below 1024 for root."""
    _refuse_to_listen(monkeypatch, PermissionError(errno.EACCES, "no"))

    told = await _told_when_it_cannot_listen(monkeypatch, "127.0.0.1", 80)

    assert "This computer doesn't let LedFx use port 80." in told
    assert "This computer doesn't let LedFx use port 80." in caplog.text
    assert "running" not in told


@pytest.mark.parametrize(
    "error",
    [
        # What asyncio makes of EADDRNOTAVAIL, without its number.
        OSError("could not bind on any address out of [('192.0.2.7', 8888)]"),
        OSError(errno.EADDRNOTAVAIL, "Cannot assign requested address"),
        socket.gaierror(socket.EAI_NONAME, "Name or service not known"),
    ],
)
async def test_an_address_that_the_computer_does_not_have(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, error: OSError
) -> None:
    """The router gave it another one since somebody chose it under "Listen on"."""
    _refuse_to_listen(monkeypatch, error)

    told = await _told_when_it_cannot_listen(monkeypatch, "192.0.2.7", 8888)

    assert "LedFx can't listen on 192.0.2.7." in told
    assert "LedFx can't listen on 192.0.2.7." in caplog.text
    assert "running" not in told


async def test_any_other_reason_is_told_as_it_is(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Another address wouldn't help."""
    _refuse_to_listen(monkeypatch, OSError(errno.EMFILE, "Too many open files"))

    told = await _told_when_it_cannot_listen(monkeypatch, "127.0.0.1", 8888)

    assert "LedFx can't listen on port 8888: [Errno" in told
    assert "Too many open files" in told
    assert "--host" not in told
    assert "Too many open files" in caplog.text


def test_a_ledfx_without_its_port_leaves_config_json_alone(tmp_path: Path) -> None:
    """Somebody starts LedFx a second time: what it read at its start is older than
    what the first one has saved meanwhile."""
    config = tmp_path / "second" / "config" / "config.json"
    # LedFx listens on all addresses unless told otherwise.
    with socket.create_server(("", 0)) as first_ledfx:
        second = RunningLedFx(tmp_path / "second", first_ledfx.getsockname()[1])
        try:
            deadline = time.monotonic() + START_TIMEOUT
            while PORT_TAKEN not in second.log():
                assert second.process.poll() is None, second.log()
                assert time.monotonic() < deadline, second.log()
                time.sleep(0.05)
            saved_by_the_first = json.loads(config.read_text(encoding="utf-8"))
            saved_by_the_first["global_brightness"] = 0.25
            config.write_text(json.dumps(saved_by_the_first), encoding="utf-8")

            assert second.process.wait(START_TIMEOUT) == 1, second.log()
        finally:
            second.kill()

    assert json.loads(config.read_text(encoding="utf-8")) == saved_by_the_first
