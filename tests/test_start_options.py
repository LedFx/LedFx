"""What --pause-all, --host and --port mean to a LedFx that starts."""

import asyncio
import socket
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx.configuration.models import VirtualEntry
from ledfx.core import LedFxCore
from ledfx.http_manager import HttpServer
from ledfx.log_queue import LogQueue
from ledfx.silence_scene import StartupRecoveryOutcome
from ledfx.virtuals import Virtual
from tests.test_cli_exit_codes import FakeTrayIcon, tray_without_display
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.ports import port_of_its_own
from tests.test_utilities.virtuals_core import PLAIN_IDS, running_core

__all__ = ["tray_without_display"]  # a fixture

# The running core below draws nothing by itself.
draw_frame = Virtual.draw_frame


@pytest.fixture
def lights(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


@pytest.mark.parametrize("a_client_paused_first", [False, True])
async def test_pause_all_leaves_the_lights_paused(
    lights: MagicMock, a_client_paused_first: bool
) -> None:
    """The API answers before the start is done, so a client can be first."""
    core = object.__new__(LedFxCore)
    core.virtuals = lights.virtuals
    core.silence_scene = MagicMock(
        recover_startup=AsyncMock(return_value=StartupRecoveryOutcome.RECOVERED)
    )
    if a_client_paused_first:
        core.virtuals.set_paused(True)

    await core._start_output(pause_all=True)

    assert core.virtuals.paused


@pytest.mark.parametrize("pause_all", [False, True])
async def test_pause_all_sends_not_even_a_first_frame(
    lights: MagicMock, monkeypatch: pytest.MonkeyPatch, pause_all: bool
) -> None:
    """A stored effect is drawn from the moment it starts, on another thread. Here
    that thread is as quick as it can be."""
    activate = Virtual.activate

    def activate_and_draw(virtual: Virtual) -> None:
        activate(virtual)
        draw_frame(virtual)

    monkeypatch.setattr(Virtual, "activate", activate_and_draw)
    stored = VirtualEntry.model_validate(
        {
            "id": "shelf",
            "config": {"name": "Shelf"},
            "segments": [[PLAIN_IDS.strip, 0, 49, False]],
            "effect": {"type": "rainbow", "config": {}},
        }
    )

    lights.virtuals.create_from_config([stored], pause_all=pause_all)

    shelf = lights.virtuals.get_or_raise("shelf")
    assert shelf.assembled_frame is not None, "it draws, for the previews"
    frames_sent = lights.devices.get_or_raise(PLAIN_IDS.strip).frames
    assert frames_sent == (0 if pause_all else 1)


@pytest.mark.parametrize(
    ("configured", "host", "opened"),
    [
        ("0.0.0.0", "192.0.2.7", "http://192.0.2.7:8888"),
        ("192.0.2.7", "0.0.0.0", "http://127.0.0.1:8888"),
    ],
)
def test_the_browser_opens_the_host_that_ledfx_listens_on(
    monkeypatch: pytest.MonkeyPatch, configured: str, host: str, opened: str
) -> None:
    """--host counts, not the host in the config."""
    browser = MagicMock()
    monkeypatch.setattr("ledfx.core.webbrowser.get", MagicMock(return_value=browser))
    core = object.__new__(LedFxCore)
    core.config_store = fake_ledfx({"host": configured}).config_store
    core.host = host
    core.port = 8888
    core.http = MagicMock(spec=HttpServer, base_url=f"http://{host}:8888")

    core.open_ui()

    browser.open.assert_called_once_with(opened)


async def test_port_0_is_any_free_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not the port in the settings, which another LedFx may have."""
    loop = asyncio.get_running_loop()
    monkeypatch.setattr("ledfx.core.LedFxLoop", lambda: loop)
    monkeypatch.setattr("ledfx.core.freeze_what_stays", MagicMock())
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    core = LedFxCore(str(tmp_path), host="127.0.0.1", port=0, offline_mode=True)

    await core.async_start()
    assert core.http.runner is not None
    listening = [address[1] for address in core.http.runner.addresses]
    told = (core.port, core.http.base_url)
    await core.async_stop(0)

    [port] = listening
    assert port != core.config.port
    assert told == (port, f"http://127.0.0.1:{port}")


@pytest.mark.parametrize("host", ["0.0.0.0", "127.0.0.1"])
def test_open_in_the_tray_waits_until_the_page_is_there(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tray_without_display: FakeTrayIcon,
    host: str,
) -> None:
    monkeypatch.setattr("ledfx.core.freeze_what_stays", MagicMock())
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    icon = tray_without_display
    port = port_of_its_own()
    opened: list[str] = []

    def click_open() -> None:
        assert icon.menu is not None
        [item] = [item for item in icon.menu.items if item.default]
        item(icon)

    def open_in_the_browser(url: str) -> None:
        socket.create_connection(("127.0.0.1", port), timeout=5).close()
        opened.append(url)

    browser = MagicMock(open=open_in_the_browser)
    monkeypatch.setattr("ledfx.core.webbrowser.get", MagicMock(return_value=browser))
    start = HttpServer.start

    async def start_after_two_clicks(
        server: HttpServer, ssl_certs: tuple[str, str] | None
    ) -> bool:
        # The tray has a thread of its own.
        await asyncio.to_thread(click_open)
        await asyncio.to_thread(click_open)
        assert opened == []
        return await start(server, ssl_certs)

    monkeypatch.setattr(HttpServer, "start", start_after_two_clicks)
    core = LedFxCore(str(tmp_path), icon=icon, host=host, port=port, offline_mode=True)

    async def run() -> None:
        try:
            await core.async_start()
            assert len(opened) == 1
            await asyncio.to_thread(click_open)
            assert opened == [opened[0]] * 2
        finally:
            await core.async_stop(4)

    try:
        core.loop.run_until_complete(run())
    finally:
        core.loop.close()
