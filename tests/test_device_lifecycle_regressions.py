"""Regressions for device lifecycle and render-loop fixes."""

import asyncio
import json
import logging
import threading
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from ledfx.api.device import DeviceEndpoint
from ledfx.configuration.plugin import PluginConfig
from ledfx.devices import Device
from ledfx.devices.artnet import ArtNetDevice
from ledfx.devices.ddp import DDPDevice
from ledfx.devices.govee import Govee
from ledfx.devices.hue import HueDevice
from ledfx.devices.nanoleaf import NanoleafDevice
from ledfx.devices.osc import OSCServerDevice
from ledfx.devices.rpi_ws281x import RPI_WS281X
from ledfx.devices.wled import WLEDDevice
from ledfx.effects.fire import Fire
from ledfx.mdns_manager import ZeroConfRunner
from ledfx.virtuals import Virtual
from tests.test_utilities.fake_ledfx import fake_ledfx


def test_render_thread_survives_frame_exception() -> None:
    virtual = object.__new__(Virtual)
    virtual._active = True
    virtual.lock = threading.Lock()
    virtual._active_effect = MagicMock(is_active=True, pixels=None)
    frames: list[int] = []

    def assemble() -> None:
        frames.append(1)
        if len(frames) == 1:
            raise RuntimeError("effect bug")
        virtual._active = False

    virtual.assemble_frame = assemble
    with (
        patch.object(Virtual, "refresh_rate", 1000),
        patch.object(Virtual, "id", "v"),
    ):
        virtual.thread_function()
    assert len(frames) == 2


async def test_device_put_persists_merged_config() -> None:
    ledfx = fake_ledfx(
        {"devices": [{"id": "d", "type": "ddp", "config": {"ip_address": "10.0.0.5"}}]}
    )
    device = ledfx.devices.get.return_value
    device.config = PluginConfig.model_validate(
        {"ip_address": "10.0.0.5", "sync_mode": "E131"}
    )
    request = MagicMock()
    request.json = AsyncMock(return_value={"config": {"sync_mode": "E131"}})
    await DeviceEndpoint(ledfx).put("d", request)
    assert ledfx.config.devices[0].config == device.config.as_dict()
    ledfx.config_store.request_save.assert_called_once()


async def test_device_put_invalid_config_returns_structured_400() -> None:
    ledfx = fake_ledfx()
    device = WLEDDevice(
        ledfx,
        WLEDDevice.Config.model_validate(
            {"name": "wled", "ip_address": "10.0.0.2", "sync_mode": "DDP"}
        ),
    )
    ledfx.devices.get.return_value = device
    request = MagicMock()
    request.json = AsyncMock(return_value={"config": {"sync_mode": "bogus"}})
    response = await DeviceEndpoint(ledfx).put("d", request)
    body = json.loads(response.text or "")
    assert response.status == 400 and body["errors"][0]["loc"] == ["sync_mode"]
    assert device.config.sync_mode == "DDP"
    ledfx.config_store.request_save.assert_not_called()


def test_ip_change_forces_address_re_resolution() -> None:
    core = MagicMock()
    core.virtuals = dict[str, object]()
    device = DDPDevice(
        core,
        DDPDevice.config_model().model_validate(
            {"name": "DDP", "ip_address": "10.0.0.1"}
        ),
    )
    device._virtuals_objs = []
    device._destination = "10.0.0.1"
    device.update_config({"pixel_count": 10})
    assert device._destination == "10.0.0.1"
    device.update_config({"ip_address": "10.0.0.2"})
    assert device._destination is None


def test_update_config_merges_into_model_and_keeps_stored_extras() -> None:
    device = WLEDDevice(
        MagicMock(),
        WLEDDevice.Config.model_validate(
            {
                "name": "wled",
                "ip_address": "10.0.0.2",
                "pixel_count": 20,
                "rgbw_led": True,
            }
        ),
    )
    device._destination = "10.0.0.2"
    with patch.object(WLEDDevice, "setup_subdevice"):
        device.update_config({"sync_mode": "UDP"})
    assert device.config.sync_mode == "UDP"
    assert device.config.name == "wled" and device.config.pixel_count == 20
    assert device.config.model_extra == {"rgbw_led": True}
    assert device._destination == "10.0.0.2"


def test_wled_rebuilds_subdevice_on_pixel_count_change() -> None:
    device = WLEDDevice(
        MagicMock(),
        WLEDDevice.Config.model_validate(
            {
                "sync_mode": "UDP",
                "name": "wled",
                "ip_address": "10.0.0.2",
                "pixel_count": 20,
                "refresh_rate": 60,
            }
        ),
    )
    device._destination = "10.0.0.2"
    device.device_configs = {"UDP": {}}
    # As if the running sender device was built for 10 pixels.
    device._built_from = device.config.model_copy(update={"pixel_count": 10})
    old = MagicMock()
    device.subdevice = old
    sender = MagicMock()
    sender.Config.model_validate.side_effect = dict
    with patch.dict(WLEDDevice.SYNC_MODES, {"UDP": sender}):
        device.config_updated(device._config)
    old.deactivate.assert_called_once()
    assert sender.call_args.args[1]["pixel_count"] == 20


def test_wled_keeps_its_sender_when_only_the_icon_changes() -> None:
    settings = {
        "sync_mode": "E131",
        "name": "wled",
        "ip_address": "10.0.0.2",
        "pixel_count": 20,
        "refresh_rate": 60,
    }
    device = WLEDDevice(
        MagicMock(), WLEDDevice.Config.model_validate(settings | {"icon_name": "wled"})
    )
    device._built_from = device.config
    live = MagicMock()
    device.subdevice = live
    device._config = device.config.model_copy(update={"icon_name": "mdi:lamp"})
    device.config_updated(device._config)
    live.deactivate.assert_not_called()
    assert device.subdevice is live


OUTPUT_DEVICES: list[tuple[type[Device], dict[str, object]]] = [
    (NanoleafDevice, {"ip_address": "10.0.0.3", "auth_token": "t"}),
    (OSCServerDevice, {"ip_address": "10.0.0.3", "port": 9000, "pixel_count": 4}),
    (RPI_WS281X, {"pixel_count": 4, "gpio_pin": 18}),
    (ArtNetDevice, {"ip_address": "10.0.0.3", "pixel_count": 4}),
]


def _output_device(
    cls: type[Device], settings: dict[str, object]
) -> tuple[Device, MagicMock, MagicMock]:
    """A device of cls with its output start/stop replaced by mocks."""
    ledfx = MagicMock()
    config = cls.config_model().model_validate({"name": "strip", **settings})
    with patch.object(cls, "activate"):  # rpi_ws281x starts its strip in __init__
        device = cls(ledfx, config)
    activate, deactivate = MagicMock(), MagicMock()
    vars(device).update(activate=activate, deactivate=deactivate)
    return device, activate, deactivate


@pytest.mark.parametrize(("cls", "settings"), OUTPUT_DEVICES)
def test_cosmetic_change_keeps_the_output_running(
    cls: type[Device], settings: dict[str, object]
) -> None:
    device, activate, deactivate = _output_device(cls, settings)
    device.update_config({"name": "renamed", "icon_name": "mdi:lamp"})
    assert device.config.name == "renamed"
    deactivate.assert_not_called()
    activate.assert_not_called()


def test_output_change_replaces_the_artnet_sender() -> None:
    device, activate, deactivate = _output_device(*OUTPUT_DEVICES[3])
    assert isinstance(device, ArtNetDevice)
    live, candidate = MagicMock(), MagicMock()
    device._sender = live
    device._requested = True
    device._destination = "127.0.0.1"
    with patch.object(device, "_make_sender", return_value=candidate) as make:
        device.update_config({"packet_size": 512})
        make.assert_called_once()
    assert device._sender is candidate
    live.close.assert_called_once()
    device.update_config({"icon_name": "mdi:lamp"})
    candidate.close.assert_not_called()
    deactivate.assert_not_called()
    activate.assert_not_called()


def test_failed_config_hook_keeps_the_running_config() -> None:
    device, _, _ = _output_device(*OUTPUT_DEVICES[3])
    assert isinstance(device, ArtNetDevice)
    before = device._config
    live = MagicMock()
    device._sender = live
    device._requested = True
    device._destination = "127.0.0.1"
    with patch.object(
        device, "_make_sender", side_effect=OSError("socket unavailable")
    ) as make:
        with pytest.raises(OSError):
            device.update_config({"packet_size": 512})
        assert device._config is before
        assert device._sender is live
        live.close.assert_not_called()
        make.side_effect = None
        device.update_config({"packet_size": 512})
        assert make.call_count == 2


def test_failed_effect_hook_keeps_the_running_config() -> None:
    effect = Fire(MagicMock(), {})
    before, flip = effect._config, effect.flip
    with (
        patch.object(Fire, "config_updated", side_effect=ValueError("bad")),
        pytest.raises(ValueError),
    ):
        effect.update_config({"flip": not flip})
    assert effect._config is before
    assert effect.flip is flip


def test_rejected_update_keeps_the_resolved_address() -> None:
    core = MagicMock()
    core.virtuals = dict[str, object]()
    device = DDPDevice(
        core,
        DDPDevice.config_model().model_validate(
            {"name": "DDP", "ip_address": "10.0.0.1"}
        ),
    )
    device._destination = "10.0.0.1"
    original = device._config

    def reject(configured_device: DDPDevice, config: object) -> None:
        assert configured_device is device
        assert device._destination is None
        raise ValueError("bad ip")

    with (
        # autospec binds the patched method, so it gets the device.
        patch.object(DDPDevice, "config_updated", autospec=True, side_effect=reject),
        pytest.raises(ValueError),
    ):
        device.update_config({"ip_address": "not an address"})
    assert device._destination == "10.0.0.1" and device._config is original


async def test_mdns_skips_unresolved_services() -> None:
    runner = ZeroConfRunner(MagicMock())
    with (
        patch("ledfx.mdns_manager.AsyncServiceInfo") as info,
        patch("ledfx.mdns_manager.start_on_loop") as start,
    ):
        info.return_value.async_request = AsyncMock(return_value=False)
        info.return_value.server = None
        await runner.add_wled_device(MagicMock(), "_wled._tcp.local.", "x")
    start.assert_not_called()


async def test_mdns_keeps_a_service_known_only_by_hostname() -> None:
    core = MagicMock()
    runner = ZeroConfRunner(core)
    with (
        patch("ledfx.mdns_manager.AsyncServiceInfo") as info,
        patch("ledfx.mdns_manager.start_on_loop") as start,
    ):
        # SRV answered, address records timed out: the hostname still resolves.
        info.return_value.async_request = AsyncMock(return_value=False)
        info.return_value.server = "wled-kitchen.local."
        await runner.add_wled_device(MagicMock(), "_wled._tcp.local.", "x")
    start.assert_called_once()
    loop, adding_the_device = start.call_args.args
    assert loop is core.loop
    core.devices.add_new_device = AsyncMock()
    await adding_the_device
    core.devices.add_new_device.assert_awaited_once_with(
        "wled", {"ip_address": "wled-kitchen.local"}
    )


async def test_mdns_does_not_report_a_device_it_already_has(
    caplog: pytest.LogCaptureFixture,
) -> None:
    core = MagicMock()
    core.devices.add_new_device = AsyncMock(
        side_effect=ValueError("A device already uses wled-kitchen.local")
    )
    runner = ZeroConfRunner(core)
    with caplog.at_level(logging.DEBUG, logger="ledfx.mdns_manager"):
        await runner._add_found_device("wled-kitchen.local")
    assert [record.levelno for record in caplog.records] == [logging.DEBUG]


async def test_mdns_rescan_closes_the_previous_zeroconf() -> None:
    runner = ZeroConfRunner(MagicMock())
    with (
        patch("ledfx.mdns_manager.AsyncZeroconf") as zeroconf,
        patch("ledfx.mdns_manager.AsyncServiceBrowser") as browser,
    ):
        first_zc, second_zc = MagicMock(), MagicMock()
        first_browser, second_browser = MagicMock(), MagicMock()
        for mock in (first_zc, second_zc):
            mock.async_close = AsyncMock()
        for mock in (first_browser, second_browser):
            mock.async_cancel = AsyncMock()
        zeroconf.side_effect = [first_zc, second_zc]
        browser.side_effect = [first_browser, second_browser]
        await runner.discover_wled_devices()
        await runner.discover_wled_devices()
    first_browser.async_cancel.assert_awaited_once()
    first_zc.async_close.assert_awaited_once()
    second_zc.async_close.assert_not_awaited()
    assert runner.aiozc is second_zc


async def test_hue_publishes_only_after_native_candidate_connects() -> None:
    device = HueDevice(
        MagicMock(),
        HueDevice.config_model().model_validate(
            {
                "name": "Hue",
                "ip_address": "127.0.0.1",
                "group_name": "Room",
                "username": "user",
                "clientkey": "11" * 16,
                "hue_application_id": "opaque",
                "pixel_count": 2,
                "entertainment_id": "12345678-1234-1234-1234-123456789abc",
                "channel_ids": [7, 12],
            }
        ),
    )
    device._ledfx.loop = asyncio.get_running_loop()
    device._ledfx.thread_executor = None
    device._destination = "127.0.0.1"
    sender = MagicMock()
    with (
        patch.object(device, "_zone_action", new=AsyncMock()),
        patch.object(device, "_sender_for_settings", return_value=sender),
    ):
        device.activate()
        assert not device.is_active()
        await asyncio.sleep(0)
        await asyncio.gather(*tuple(device._lifecycle_tasks))
        sender.connect.assert_called_once()
        assert device._sender is sender
        assert device.is_active()
        await device.async_shutdown()


def test_govee_second_deactivate_does_not_release_socket_again() -> None:
    device = object.__new__(Govee)
    device._config = Govee.config_model().model_construct(name="govee")
    server = MagicMock()
    device.udp_server = server
    with (
        patch.object(Govee, "send_deactivate"),
        patch.object(Device, "deactivate"),
    ):
        device.deactivate()
        device.deactivate()
    server.close.assert_called_once()


async def test_mdns_rescan_close_survives_cancellation() -> None:
    runner = ZeroConfRunner(MagicMock())
    old_zc = MagicMock(async_close=AsyncMock())
    cancelling = asyncio.Event()
    release = asyncio.Event()

    async def slow_cancel() -> None:
        cancelling.set()
        await release.wait()

    runner.aiozc = old_zc
    runner.aiobrowser = MagicMock(async_cancel=slow_cancel)
    with (
        patch("ledfx.mdns_manager.AsyncZeroconf"),
        patch("ledfx.mdns_manager.AsyncServiceBrowser"),
    ):
        scan = asyncio.create_task(runner.discover_wled_devices())
        await cancelling.wait()
        scan.cancel()  # e.g. the client went away mid-scan
        with pytest.raises(asyncio.CancelledError):
            await scan
        release.set()
        await asyncio.gather(*runner._closing)
    old_zc.async_close.assert_awaited_once()


async def test_mdns_close_still_closes_zeroconf_if_cancel_fails() -> None:
    zc = MagicMock(async_close=AsyncMock())
    browser = MagicMock(async_cancel=AsyncMock(side_effect=RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        await ZeroConfRunner._close(browser, zc)
    zc.async_close.assert_awaited_once()


def test_e131_sender_does_not_need_the_sacn_port() -> None:
    import socket

    from ledfx.devices.e131 import E131Device

    device = E131Device(
        MagicMock(),
        E131Device.config_model().model_validate(
            {"name": "e131", "ip_address": "127.0.0.1"}
        ),
    )
    device._destination = "127.0.0.1"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as holder:
        holder.bind(("127.0.0.1", 5568))
        device.activate()
        assert device._sender is not None
        # No frame was sent: cleanup emits no data/control traffic.
        device.deactivate()


def test_stale_initialization_update_preserves_current_destination() -> None:
    core = MagicMock()
    core.virtuals = dict[str, object]()
    device = DDPDevice(
        core,
        DDPDevice.config_model().model_validate(
            {"name": "DDP", "ip_address": "10.0.0.1"}
        ),
    )
    device._virtuals_objs = []
    old_config = device.config
    device.update_config({"ip_address": "10.0.0.2"})
    device._destination = "10.0.0.2"
    assert (
        device.update_config(
            {"ip_address": "10.0.0.1", "pixel_count": 99},
            _expected_config=old_config,
        )
        is None
    )
    assert device.config.ip_address == "10.0.0.2"
    assert device._destination == "10.0.0.2"
    assert device.pixel_count != 99
