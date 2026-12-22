"""SIGTERM (systemctl stop, docker stop, kill) shuts LedFx down cleanly."""

import asyncio
import os
import signal
import sys
from pathlib import Path
from types import FrameType
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from ledfx.assets import AssetWork
from ledfx.audio_service import AudioService
from ledfx.core import LedFxCore
from ledfx.drawing import Drawing
from ledfx.log_queue import LogQueue
from ledfx.signal_handlers import SignalHandler, restore_all
from ledfx.silence_scene import StartupRecoveryOutcome
from tests.test_utilities.running_ledfx import start_ledfx

posix_only = pytest.mark.skipif(
    sys.platform == "win32", reason="os.kill(SIGTERM) terminates at once on Windows"
)


def bare_core() -> LedFxCore:
    core = object.__new__(LedFxCore)
    core.loop = asyncio.new_event_loop()
    core.exit_code = None
    return core


@posix_only
def test_sigterm_stops_the_core(monkeypatch: pytest.MonkeyPatch) -> None:
    core = bare_core()
    stray: list[int] = []

    def not_handled(signum: int, frame: FrameType | None) -> None:
        stray.append(signum)

    async def start(open_ui: bool, pause_all: bool) -> None:
        os.kill(os.getpid(), signal.SIGTERM)

    stops: list[int] = []

    async def stop(exit_code: int) -> None:
        stops.append(exit_code)
        core.exit_code = exit_code
        core.loop.stop()

    monkeypatch.setattr(core, "async_start", start)
    monkeypatch.setattr(core, "async_stop", stop)
    previous = signal.signal(signal.SIGTERM, not_handled)
    watchdog = core.loop.call_later(2, core.loop.stop)
    try:
        assert core.start() == 6
        # The handler is LedFx's only while it runs.
        assert signal.getsignal(signal.SIGTERM) is not_handled
    finally:
        signal.signal(signal.SIGTERM, previous)
        watchdog.cancel()
        core.loop.close()
    assert stops == [6]
    assert stray == []


def test_sigterm_without_loop_signal_support_uses_signal_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Windows event loops have no add_signal_handler.
    core = object.__new__(LedFxCore)
    core.loop = MagicMock()
    core.loop.add_signal_handler.side_effect = NotImplementedError
    installed: list[SignalHandler] = []

    def previous(signum: int, frame: FrameType | None) -> None:
        pass

    def set_handler(signum: int, handler: SignalHandler) -> SignalHandler:
        installed.append(handler)
        return signal.SIG_DFL

    def get_handler(signum: int) -> SignalHandler:
        return previous

    monkeypatch.setattr("ledfx.core.signal.signal", set_handler)
    monkeypatch.setattr("ledfx.core.signal.getsignal", get_handler)
    stop = MagicMock()
    monkeypatch.setattr(core, "stop", stop)

    handlers = core._install_stop_signal_handlers()
    handler = installed[0]
    assert callable(handler)
    handler(signal.SIGTERM, None)
    # The handler runs on the main thread; the stop runs on the loop.
    (callback,) = core.loop.call_soon_threadsafe.call_args.args
    callback()
    stop.assert_called_once_with(6)

    restore_all(handlers)
    assert installed[-1] is previous


async def test_second_stop_does_not_shut_down_again() -> None:
    # A second SIGTERM, or SIGTERM during an API shutdown, must not start
    # another shutdown.
    core = object.__new__(LedFxCore)
    core.loop = MagicMock()
    core.events = MagicMock()
    core.preview_sampler = MagicMock()
    core.drawing = Drawing()
    core.audio_device_monitor = None
    core._smtc_now_playing = None
    core._mpris_now_playing = None
    core.audio_service = MagicMock(spec=AudioService)
    core.http = MagicMock(stop=AsyncMock())
    core.devices = MagicMock(async_shutdown_devices=AsyncMock())
    core.thread_executor = MagicMock()
    core.asset_work = MagicMock(spec=AssetWork)
    core.exit_code = None
    core.config_store = MagicMock()
    core.log_queue = MagicMock(spec=LogQueue)

    await core.async_stop(6)
    await core.async_stop(6)

    core.events.fire_event.assert_called_once()
    core.http.stop.assert_awaited_once_with()
    core.config_store.flush_sync.assert_called_once_with()
    core.thread_executor.shutdown.assert_called_once_with()
    assert core.exit_code == 6


@posix_only
@pytest.mark.timeout(120)
def test_sigterm_stops_a_running_ledfx(tmp_path: Path) -> None:
    ledfx = start_ledfx(tmp_path)
    try:
        ledfx.process.send_signal(signal.SIGTERM)
        returncode = ledfx.process.wait(15)
    finally:
        ledfx.kill()
    log_text = ledfx.log()
    assert "Stopping LedFx" in log_text, log_text[-3000:]
    assert returncode == 0, log_text[-3000:]


async def test_a_stop_during_recovery_starts_no_output() -> None:
    # SIGTERM while recovery reads its journal: the shutdown listeners have
    # already blanked the LEDs, so no startup scene or playlist may follow.
    core = object.__new__(LedFxCore)

    async def recover_startup() -> StartupRecoveryOutcome:
        core._stopping = True
        return StartupRecoveryOutcome.NO_RECOVERY

    core.silence_scene = MagicMock(recover_startup=recover_startup, state="normal")
    core.virtuals = MagicMock()
    with (
        patch.object(LedFxCore, "_activate_startup_scene") as scene,
        patch.object(LedFxCore, "_handle_startup_playlist", AsyncMock()) as playlist,
    ):
        await core._start_output(pause_all=True)

    scene.assert_not_called()
    playlist.assert_not_awaited()
    core.silence_scene.start_monitoring.assert_not_called()
    core.virtuals.set_paused.assert_not_called()
