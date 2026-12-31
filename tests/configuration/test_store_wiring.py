import asyncio
import logging
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx.assets import AssetWork
from ledfx.audio_service import AudioService
from ledfx.configuration.models import LedFxConfig
from ledfx.configuration.store import ConfigStore, backup_config_file
from ledfx.core import LedFxCore
from ledfx.drawing import Drawing
from ledfx.events import Event, Resource, ResourceChangedEvent
from ledfx.log_queue import LogQueue
from ledfx.loop_thread import assert_loop_thread
from tests.test_utilities.logged import logged
from tests.test_utilities.loop_in_thread import loop_running_in_another_thread


def test_create_backup_keeps_move_semantics_for_clear_config(tmp_path: Path) -> None:
    ConfigStore(str(tmp_path), LedFxConfig(port=1)).save_now()
    backup_config_file(str(tmp_path), "DELETE", move=True)
    assert not (tmp_path / "config.json").exists()
    # New behaviour: the collision-proof name, not the old fixed one.
    backups = [
        p.name for p in tmp_path.iterdir() if p.name.startswith("config_backup_DELETE_")
    ]
    assert len(backups) == 1 and backups[0].endswith(".json")


def test_mqtt_callbacks_run_their_handlers_on_loop() -> None:
    # The paho thread must not touch config directly. on_connect
    # iterates devices, virtuals and scenes, and runs on every reconnect, so it
    # hops to the loop too.
    from paho.mqtt.client import ConnectFlags
    from paho.mqtt.packettypes import PacketTypes
    from paho.mqtt.reasoncodes import ReasonCode

    from ledfx.integrations.mqtt import MqttClient

    loop = MagicMock()
    on_connected, on_message = MagicMock(), MagicMock()
    owner = MqttClient(loop, on_connected, on_message, MagicMock(), MagicMock())
    client, msg = MagicMock(), MagicMock()
    owner.on_message(client, None, msg)
    accepted = ReasonCode(PacketTypes.CONNACK, "Success")
    owner.on_connect(client, None, ConnectFlags(session_present=False), accepted, None)
    # Each was handed to the loop with what paho reported, and nothing ran
    # on the paho thread.
    handed_over = [call.args[1:] for call in loop.call_soon_threadsafe.call_args_list]
    assert handed_over == [(client, msg), (client, accepted)]
    on_connected.assert_not_called()
    on_message.assert_not_called()


def test_mqtt_callback_after_loop_closed_is_dropped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # paho 2.1 re-raises callback exceptions, which would kill its thread.
    from ledfx.integrations.mqtt import MqttClient

    loop = MagicMock()
    loop.call_soon_threadsafe.side_effect = RuntimeError("Event loop is closed")
    owner = MqttClient(loop, MagicMock(), MagicMock(), MagicMock(), MagicMock())
    with caplog.at_level(logging.DEBUG, logger="ledfx.loop_thread"):
        owner.on_message(MagicMock(), None, MagicMock())
    assert len(logged(caplog, "ledfx.loop_thread", logging.DEBUG)) == 1


async def test_shutdown_flush_survives_stop_failure() -> None:
    # A failure earlier in async_stop must not lose the
    # debounced save.
    core = object.__new__(LedFxCore)
    core.loop = MagicMock()
    core.events = MagicMock()
    core.audio_device_monitor = None
    core._local_players = []
    core.audio_service = MagicMock(spec=AudioService)
    core.http = MagicMock(stop=AsyncMock(side_effect=RuntimeError("boom")))
    core.devices = MagicMock(async_shutdown_devices=AsyncMock())
    core.thread_executor = MagicMock()
    core.drawing = Drawing()
    core.asset_work = MagicMock(spec=AssetWork)
    core.exit_code = None
    core.config_store = MagicMock()
    core.log_queue = MagicMock(spec=LogQueue)

    await core.async_stop(4)

    core.config_store.flush_sync.assert_called_once_with()
    core.devices.async_shutdown_devices.assert_awaited_once_with()
    core.thread_executor.shutdown.assert_called_once_with()
    core.loop.stop.assert_called_once_with()
    assert core.exit_code == 1


async def test_shutdown_completes_when_flush_raises() -> None:
    # An unexpected flush error must not skip executor shutdown or loop.stop().
    core = object.__new__(LedFxCore)
    core.loop = MagicMock()
    core.events = MagicMock()
    core.preview_sampler = MagicMock()
    core.audio_device_monitor = None
    core._local_players = []
    core.audio_service = MagicMock(spec=AudioService)
    core.http = MagicMock(stop=AsyncMock())
    core.devices = MagicMock(async_shutdown_devices=AsyncMock())
    core.thread_executor = MagicMock()
    core.drawing = Drawing()
    core.asset_work = MagicMock(spec=AssetWork)
    core.exit_code = None
    core.config_store = MagicMock()
    core.log_queue = MagicMock(spec=LogQueue)
    core.config_store.flush_sync.side_effect = KeyError("boom")

    assert await core.async_stop(4) == 4

    core.devices.async_shutdown_devices.assert_awaited_once_with()
    core.config_store.flush_sync.assert_called_once_with()
    core.thread_executor.shutdown.assert_called_once_with()
    core.loop.stop.assert_called_once_with()
    assert core.exit_code == 4


def test_shutdown_before_device_registry_is_created(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Device registries are created in async_start, after the core constructor.
    # Startup failure or cancellation can therefore stop a core before this step.
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    http = MagicMock(stop=AsyncMock())
    monkeypatch.setattr("ledfx.core.HttpServer", MagicMock(return_value=http))
    core = LedFxCore(str(tmp_path), offline_mode=True)
    shutdown = core.thread_executor.shutdown
    shutdown_spy = MagicMock(wraps=shutdown)
    monkeypatch.setattr(core.thread_executor, "shutdown", shutdown_spy)
    try:
        assert not hasattr(core, "devices")
        assert core.loop.run_until_complete(core.async_stop(4)) == 4
        assert core.exit_code == 4
        http.stop.assert_awaited_once_with()
        shutdown_spy.assert_called_once_with()
        assert not core.loop.is_running()
    finally:
        shutdown()
        core.loop.close()
        asyncio.set_event_loop(None)


def _call_off_the_loop_under_a_new_core(config_dir: str) -> None:
    """What the entry point does at each start and restart, in one process."""
    core = LedFxCore(config_dir, offline_mode=True)
    try:
        with loop_running_in_another_thread() as running:
            assert_loop_thread(running.loop)
    finally:
        core.thread_executor.shutdown()
        core.loop.close()
        asyncio.set_event_loop(None)


def test_a_call_off_the_loop_raises_only_while_dev_mode_is_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.loop_thread._raises", False)
    monkeypatch.setattr("ledfx.loop_thread._dev_mode", False)
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    monkeypatch.setattr("ledfx.core.HttpServer", MagicMock())

    ConfigStore(str(tmp_path), LedFxConfig(dev_mode=True)).save_now()
    with pytest.raises(RuntimeError):
        _call_off_the_loop_under_a_new_core(str(tmp_path))

    # The user turns it off and restarts.
    ConfigStore(str(tmp_path), LedFxConfig(dev_mode=False)).save_now()
    _call_off_the_loop_under_a_new_core(str(tmp_path))


def test_a_page_that_is_open_hears_that_a_save_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    monkeypatch.setattr("ledfx.core.HttpServer", MagicMock())
    core = LedFxCore(str(tmp_path), offline_mode=True)
    changed: list[Resource] = []

    def resource_changed(event: ResourceChangedEvent) -> None:
        changed.append(event.resource)

    try:
        core.events.add_listener(resource_changed, Event.RESOURCE_CHANGED)
        monkeypatch.setattr(
            tempfile, "mkstemp", MagicMock(side_effect=PermissionError("read-only"))
        )
        assert core.config_store.save_now() is False
        core.loop.run_until_complete(asyncio.sleep(0))
        assert changed == [Resource.SYSTEM]
    finally:
        core.thread_executor.shutdown()
        core.loop.close()
        asyncio.set_event_loop(None)
