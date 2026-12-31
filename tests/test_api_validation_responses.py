"""Bad API input gets a 400 validation error or a clear failed reason, never
the catch-all 202 or a 500, and a rejected request changes nothing."""

import asyncio
import json
import logging
import threading
from collections.abc import Mapping
from functools import partial
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import web
from aiohttp.test_utils import make_mocked_request
from pydantic import ValidationError

from ledfx.api import RestEndpoint
from ledfx.api.assets import AssetsEndpoint
from ledfx.api.assets_download import AssetsDownloadEndpoint
from ledfx.api.assets_thumbnail import AssetsThumbnailEndpoint
from ledfx.api.audio_devices import AudioDevicesEndpoint
from ledfx.api.colors import ColorEndpoint
from ledfx.api.config import ConfigEndpoint
from ledfx.api.device import DeviceEndpoint
from ledfx.api.devices import DevicesEndpoint
from ledfx.api.find_lifx import FindLifxEndpoint
from ledfx.api.find_openrgb import FindOpenRGBDevicesEndpoint
from ledfx.api.get_gif_frames import GetGifFramesEndpoint
from ledfx.api.integrations import IntegrationsEndpoint
from ledfx.api.log import LogWebsocket
from ledfx.api.playlists import PlaylistsEndpoint
from ledfx.api.presets import PresetsEndpoint
from ledfx.api.scenes import ScenesEndpoint
from ledfx.api.sendspin_servers import SendspinServersEndpoint
from ledfx.api.virtual import VirtualEndpoint
from ledfx.api.virtual_effects import EffectsEndpoint as VirtualEffectsEndpoint
from ledfx.api.virtual_effects_delete import EffectsEndpoint as EffectsDeleteEndpoint
from ledfx.api.virtual_presets import VirtualPresetsEndpoint
from ledfx.api.virtuals import VirtualsEndpoint
from ledfx.configuration.models import DeviceEntry, Preset, Segment, VirtualEntry
from ledfx.configuration.plugin import PluginConfig
from ledfx.devices import Device, DeviceManager, SerialDevice
from ledfx.devices.artnet import ArtNetDevice
from ledfx.devices.dummy import DummyDevice
from ledfx.devices.e131 import E131Device
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.effects import EffectRegistry
from ledfx.errors import AddressInUse
from ledfx.integrations.spotify import Spotify
from ledfx.playlists import PlaylistManager
from ledfx.preset_manager import PresetManager
from ledfx.scenes import SceneManager
from ledfx.utils import BaseRegistry
from ledfx.virtuals import Virtual, VirtualManager
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.device_core import real_devices
from tests.test_utilities.fake_ledfx import core_device_frames, fake_ledfx
from tests.test_utilities.palette import saved_colors
from tests.test_utilities.v1_requests import call_v1, v1_reason, v1_request


class _Virtual:
    """Just enough of a Virtual for the endpoints; activating can fail."""

    def __init__(self, fail_activate: bool = False) -> None:
        self.id = "v1"
        self.log_name = "v1"
        self._active = False
        self._fail_activate = fail_activate
        self._active_effect: object = None
        self.active_effect = MagicMock()
        self.active_effect.type = "single_color"
        self.active_effect.config.as_dict.return_value = dict[str, object]()
        self.running_effect = self.active_effect
        self.entry: object = None
        self.update_segments = MagicMock()
        self.segments: list[object] = []
        self.is_device = False
        self.streaming = False
        self.draft: object = None
        self.off_because: object = None
        self.color_override: str | None = None
        self.shows_pad_only = False
        self.fades_out = False
        self.has_transition = False
        self.take_pad_off = MagicMock()
        self.set_effect = MagicMock()
        self.update_effect_config = MagicMock()
        self.get_effects_config = MagicMock(return_value=dict[str, object]())
        self.last_parts = MagicMock(return_value=dict[str, object]())

    def validate_segment(self, segment: object) -> object:
        return segment

    def try_to_change(self, effect: MagicMock, changes: Mapping[str, object]) -> bool:
        effect.update_config(changes)
        return True

    @property
    def runs(self) -> bool:
        return self._active

    @property
    def active(self) -> bool:
        return self._active

    @active.setter
    def active(self, value: bool) -> None:
        if self._fail_activate:
            raise RuntimeError("Virtual v1: Cannot activate, no configured effect")
        self._active = value


def _entry() -> VirtualEntry:
    return VirtualEntry.model_validate(
        {"id": "v1", "config": {"name": "v1"}, "last_effect": "single_color"}
    )


def _with_virtual(virtual: _Virtual | None = None) -> tuple[MagicMock, _Virtual]:
    """A fake core whose real VirtualManager holds one fake virtual, "v1"."""
    ledfx = fake_ledfx()
    virtual = virtual or _Virtual()
    ledfx.virtuals = VirtualManager(ledfx, core_device_frames(ledfx))
    ledfx.virtuals._virtuals["v1"] = virtual
    ledfx.effects.types.return_value = ["single_color"]
    return ledfx, virtual


# The three reported bugs


async def test_device_without_name_is_a_validation_error() -> None:
    ledfx = fake_ledfx()
    real_devices(ledfx)
    body = {"type": "dummy", "config": {"pixel_count": 10}}
    status, response = await call_v1(DevicesEndpoint(ledfx), "POST", body)
    assert status == 400
    assert [e["loc"] for e in response["errors"]] == [["name"]]
    assert not ledfx.config.devices


@pytest.fixture
def no_serial_ports(monkeypatch: pytest.MonkeyPatch) -> None:
    import serial.tools.list_ports

    monkeypatch.setattr(serial.tools.list_ports, "comports", list)


async def test_creating_a_device_on_an_absent_port_is_a_400(
    no_serial_ports: None,
) -> None:
    ledfx = fake_ledfx()
    real_devices(ledfx)
    config = {"name": "Strip", "pixel_count": 10, "com_port": "/dev/absent"}
    body = {"type": "adalight", "config": config}
    status, response = await call_v1(DevicesEndpoint(ledfx), "POST", body)
    assert status == 400
    assert [e["loc"] for e in response["errors"]] == [["com_port"]]


def _serial_device(ledfx: MagicMock, com_port: str) -> SerialDevice:
    from ledfx.utils import RegistryLoader

    config = {"name": "Strip", "pixel_count": 10, "com_port": com_port}
    device = RegistryLoader(ledfx, Device, "ledfx.devices").create(
        type="adalight", id="strip", config=config, context=context_of_core(ledfx)
    )  # a load: the stored port is not checked
    assert isinstance(device, SerialDevice)
    devices = real_devices(ledfx)
    devices._objects = {"strip": device}
    return device


@pytest.mark.parametrize("full_body", [False, True], ids=["partial", "full"])
async def test_moving_a_device_to_an_absent_port_is_a_400(
    no_serial_ports: None, full_body: bool
) -> None:
    ledfx = fake_ledfx()
    device = _serial_device(ledfx, "")
    config = device.config.as_dict() if full_body else {}
    body = {"config": {**config, "com_port": "/dev/absent"}}
    status, response = await call_v1(
        DeviceEndpoint(ledfx), "PUT", body, device_id="strip"
    )
    assert status == 400
    assert [e["loc"] for e in response["errors"]] == [["com_port"]]
    assert device.config.com_port == ""


async def test_moving_a_device_to_a_present_port_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import types

    import serial.tools.list_ports

    ports = [types.SimpleNamespace(device="/dev/ttyUSB0")]
    monkeypatch.setattr(serial.tools.list_ports, "comports", lambda: ports)
    ledfx = fake_ledfx()
    device = _serial_device(ledfx, "")
    body = {"config": {"com_port": "/dev/ttyUSB0"}}
    status, _ = await call_v1(DeviceEndpoint(ledfx), "PUT", body, device_id="strip")
    assert status == 200
    assert device.config.com_port == "/dev/ttyUSB0"


@pytest.mark.parametrize("full_body", [False, True], ids=["partial", "full"])
async def test_renaming_a_device_whose_port_is_unplugged_succeeds(
    no_serial_ports: None, full_body: bool
) -> None:
    # Only a com_port the request changes is checked, not the stored one. The
    # frontend's edit dialog sends the whole stored config with the new name.
    stored = {"name": "Strip", "pixel_count": 10, "com_port": "/dev/unplugged"}
    ledfx = fake_ledfx(
        {"devices": [{"id": "strip", "type": "adalight", "config": stored}]}
    )
    device = _serial_device(ledfx, "/dev/unplugged")
    entry = ledfx.config_store.device_entry("strip")
    assert entry is not None
    config = device.config.as_dict() if full_body else {}
    body = {"config": {**config, "name": "Renamed"}}
    status, _ = await call_v1(DeviceEndpoint(ledfx), "PUT", body, device_id="strip")
    assert status == 200
    assert device.config.name == "Renamed"
    assert device.config.com_port == "/dev/unplugged"
    assert entry.config["name"] == "Renamed"
    ledfx.config_store.request_save.assert_called()


async def test_comports_lists_only_the_ports(monkeypatch: pytest.MonkeyPatch) -> None:
    import types

    import serial.tools.list_ports

    from ledfx.api.com_ports import InfoEndpoint as ComPortsEndpoint

    ports = [types.SimpleNamespace(device=d) for d in ("/dev/ttyUSB0", "COM3")]
    monkeypatch.setattr(serial.tools.list_ports, "comports", lambda: ports)
    status, body = await call_v1(ComPortsEndpoint(fake_ledfx()), "GET")
    assert (status, body) == (200, ["/dev/ttyUSB0", "COM3"])  # no "" (none)


async def test_integration_config_that_is_not_an_object_is_a_validation_error() -> None:
    ledfx = fake_ledfx()
    ledfx.integrations.get_class.return_value = Spotify
    body = {"type": "spotify", "config": 5}
    status, response = await call_v1(IntegrationsEndpoint(ledfx), "POST", body)
    assert status == 400 and response["errors"][0]["type"] == "model_type"
    ledfx.integrations.create.assert_not_called()


async def test_virtual_put_without_active_points_to_the_config_endpoint() -> None:
    ledfx, _ = _with_virtual()
    status, response = await call_v1(
        VirtualEndpoint(ledfx), "PUT", {"config": {"name": "x"}}, virtual_id="v1"
    )
    assert status == 200 and "POST it to /api/virtuals" in v1_reason(response)


# RestEndpoint.handler


@pytest.mark.parametrize("body", [[], "x", 5, None])
async def test_a_body_that_is_not_an_object_is_rejected(body: object) -> None:
    ledfx, virtual = _with_virtual()
    status, response = await call_v1(
        VirtualEndpoint(ledfx), "PUT", body, virtual_id="v1"
    )
    assert status == 200
    assert v1_reason(response) == "Request body must be a JSON object"
    assert virtual.active is False


async def test_colors_delete_still_takes_a_list() -> None:
    colors = saved_colors({"my_red": "#ff0000", "keep": "#00ff00"})
    ledfx = fake_ledfx({"user_colors": colors})
    status, response = await call_v1(ColorEndpoint(ledfx), "DELETE", ["my_red"])
    assert status == 200 and response["status"] == "success"
    assert ledfx.palette.colors.own == {"keep": "#00ff00"}
    _, response = await call_v1(ColorEndpoint(ledfx), "DELETE", {"keep": 1})
    assert v1_reason(response) == "Request body must be a JSON list of color names"
    assert ledfx.palette.colors.own == {"keep": "#00ff00"}


async def test_a_get_body_may_still_be_a_list() -> None:
    ledfx = fake_ledfx()
    ledfx.hosts = ["10.0.0.2"]
    status, response = await call_v1(
        ConfigEndpoint(ledfx), "GET", ["global_brightness"]
    )
    assert status == 200 and set(response) == {"global_brightness"}


async def test_importing_a_non_object_config_says_so() -> None:
    status, response = await call_v1(ConfigEndpoint(fake_ledfx()), "POST", [1, 2])
    assert (
        status == 200
        and v1_reason(response) == "Imported config is not a LedFx config."
    )


async def test_a_validation_error_with_an_unencodable_input_is_still_a_400() -> None:
    with pytest.raises(ValidationError) as info:
        Preset.model_validate(object())
    response = await VirtualsEndpoint(fake_ledfx()).validation_error(info.value)
    assert response.status == 400
    assert isinstance(json.loads(response.text or "")["errors"][0]["input"], str)


async def test_invalid_json_carries_a_snackbar_reason() -> None:
    ledfx, _ = _with_virtual()
    status, response = await call_v1(
        VirtualEndpoint(ledfx), "PUT", raw="not json", virtual_id="v1"
    )
    assert status == 400 and v1_reason(response) == "Request body is not valid JSON"


async def test_an_escaped_validation_error_is_a_400_and_saves_nothing() -> None:
    # Saving a preset named 5: Preset() raises inside the PresetManager.
    ledfx, _ = _with_virtual()
    ledfx.presets = PresetManager(ledfx)
    status, response = await call_v1(
        VirtualPresetsEndpoint(ledfx), "POST", {"name": 5}, virtual_id="v1"
    )
    assert status == 400 and response["errors"][0]["loc"] == ["name"]
    assert not ledfx.config.user_presets


async def test_http_exceptions_are_not_turned_into_202() -> None:
    @BaseRegistry.no_registration
    class Raises(RestEndpoint):
        async def get(self):
            raise web.HTTPBadRequest()

    request = v1_request("GET")
    request.has_body = False
    request.match_info = dict[str, str]()
    with pytest.raises(web.HTTPBadRequest):
        await Raises(MagicMock()).handler(request)


async def test_a_refused_log_websocket_does_not_break_the_next_one() -> None:
    socket = LogWebsocket(MagicMock())
    for _ in range(2):
        with pytest.raises(web.HTTPBadRequest):
            await socket.handle(make_mocked_request("GET", "/api/log"))


# Devices


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ({"type": "dummy", "config": 5}, "Device config must be an object"),
        ({"type": "nope", "config": {}}, "Unknown device type: nope"),
        ({"type": {}, "config": {}}, "Unknown device type"),
        (
            {"type": "dummy", "config": {"name": "d", "ip_address": 5}},
            "ip_address must be a string",
        ),
    ],
)
async def test_bad_device_posts_are_named(body: object, reason: str) -> None:
    ledfx = fake_ledfx()
    real_devices(ledfx)
    status, response = await call_v1(DevicesEndpoint(ledfx), "POST", body)
    assert status == 200 and reason in v1_reason(response)
    assert not ledfx.config.devices


async def test_an_unresolvable_device_address_is_an_error_not_none(
    caplog: pytest.LogCaptureFixture,
) -> None:
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    with (
        patch(
            "ledfx.devices.context.look_up",
            AsyncMock(side_effect=OutputNotReady("nowhere did not resolve")),
        ),
        pytest.raises(ValueError, match="Could not resolve nowhere"),
    ):
        await devices.add_new_device("dummy", {"name": "d", "ip_address": "nowhere"})
    # mDNS discovery swallows the exception, so the warning is its only trace.
    assert "nowhere as it could not be resolved" in caplog.text


async def test_a_device_that_fails_to_initialise_is_not_left_registered() -> None:
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    failing = AsyncMock(side_effect=ValueError("unreachable"))
    with (
        patch.object(DummyDevice, "async_initialize", failing, create=True),
        pytest.raises(ValueError, match="unreachable"),
    ):
        await devices.add_new_device("dummy", {"name": "d", "pixel_count": 10})
    assert list(devices.values()) == []
    assert not ledfx.config.devices


async def test_shared_ip_checks_use_config_defaults() -> None:
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    existing = MagicMock(type="e131", id="old")
    existing.name = "Old"
    existing.config = E131Device.Config.model_validate(
        {"name": "Old", "ip_address": "10.0.0.5", "universe": 1}
    )
    devices._objects = {"old": existing}
    config = {"name": "New", "ip_address": "10.0.0.5", "pixel_count": 10}
    with (
        patch(
            "ledfx.devices.context.look_up",
            AsyncMock(return_value=IPv4Address("10.0.0.5")),
        ),
        pytest.raises(AddressInUse) as refused,
    ):
        await devices.add_new_device("e131", config)
    assert refused.value.holder_id == "old"


def multicast_e131(
    name: str, universe: int, pixel_count: int = 1, ip_address: str | None = None
) -> MagicMock:
    """A registered multicast E1.31 device starting on universe."""
    existing = MagicMock(type="e131", id=name.lower())
    existing.name = name
    existing.config = E131Device.Config.model_validate(
        {
            "name": name,
            "transmission": "multicast",
            "universe": universe,
            "pixel_count": pixel_count,
            "ip_address": ip_address,
        }
    )
    return existing


async def test_multicast_devices_on_one_universe_are_refused() -> None:
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    devices._objects = {"old": multicast_e131("Old", 1)}
    config = {"name": "New", "transmission": "multicast", "pixel_count": 10}
    with pytest.raises(ValueError, match="with existing device Old"):
        await devices.add_new_device("e131", config)


async def test_multicast_devices_whose_channels_overlap_are_refused() -> None:
    # Old spans universes 1 and 2 (600 channels); New starts on 2.
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    devices._objects = {"old": multicast_e131("Old", 1, pixel_count=200)}
    config = {"name": "New", "transmission": "multicast", "universe": 2}
    with pytest.raises(AddressInUse) as refused:
        await devices.add_new_device("e131", config)
    assert refused.value.holder_id == "old"
    # Behind Old's 90 channels there.
    config["channel_offset"] = 90
    added = await devices.add_new_device("e131", config)
    assert devices.get(added.id) is added


async def test_an_sacn_device_beside_an_art_net_one_at_its_address_is_refused() -> None:
    # Two protocols in one universe can't share a packet.
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    existing = MagicMock(type="artnet", id="old")
    existing.name = "Old"
    existing.config = ArtNetDevice.Config.model_validate(
        {"name": "Old", "ip_address": "10.0.0.5", "universe": 1, "pixel_count": 1}
    )
    devices._objects = {"old": existing}
    config = {"name": "New", "ip_address": "10.0.0.5", "pixel_count": 1}
    with (
        patch(
            "ledfx.devices.context.look_up",
            AsyncMock(return_value=IPv4Address("10.0.0.5")),
        ),
        pytest.raises(AddressInUse) as refused,
    ):
        await devices.add_new_device("e131", {**config, "channel_offset": 100})
    assert refused.value.holder_id == "old"


async def test_an_old_client_posting_the_multicast_keyword_gets_the_guidance() -> None:
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    config = {"name": "New", "ip_address": "multicast"}
    with pytest.raises(ValidationError, match='set transmission "multicast"'):
        await devices.add_new_device("e131", config)


async def test_a_multicast_update_onto_another_devices_universes_is_refused() -> None:
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    old = multicast_e131("Old", 1, pixel_count=200)
    moving = E131Device(
        ledfx,
        E131Device.Config.model_validate(
            {"name": "Moving", "transmission": "multicast", "universe": 5}
        ),
    )
    devices._objects = {"old": old, "moving": moving}
    ledfx.devices = devices
    _, response = await call_v1(
        DeviceEndpoint(ledfx), "PUT", {"config": {"universe": 2}}, device_id="moving"
    )
    assert "with existing device Old" in v1_reason(response)
    assert moving.config.universe == 5


def registered_multicast_e131(
    ledfx: MagicMock, device_id: str, name: str, universe: int, pixel_count: int = 1
) -> E131Device:
    """A real multicast E1.31 device, registered as device_id."""
    device = E131Device(
        ledfx,
        E131Device.Config.model_validate(
            {
                "name": name,
                "transmission": "multicast",
                "universe": universe,
                "pixel_count": pixel_count,
            }
        ),
    )
    device.__dict__["_id"] = device_id
    return device


async def test_updates_that_add_no_clash_are_applied() -> None:
    # A spans universes 1 and 2, and B starts on 2: an overlap an old
    # config can hold. Edits that give neither a new universe still apply.
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    a = registered_multicast_e131(ledfx, "a", "A", 1, pixel_count=200)
    b = registered_multicast_e131(ledfx, "b", "B", 2)
    devices._objects = {"a": a, "b": b}
    endpoint = DeviceEndpoint(ledfx)
    await call_v1(endpoint, "PUT", {"config": {"name": "A renamed"}}, device_id="a")
    await call_v1(endpoint, "PUT", {"config": {"refresh_rate": 30}}, device_id="b")
    assert a.config.name == "A renamed" and b.config.refresh_rate == 30


async def test_an_update_onto_a_third_devices_universe_is_refused() -> None:
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    a = registered_multicast_e131(ledfx, "a", "A", 1, pixel_count=200)
    b = registered_multicast_e131(ledfx, "b", "B", 2)
    c = registered_multicast_e131(ledfx, "c", "C", 3)
    devices._objects = {"a": a, "b": b, "c": c}
    _, response = await call_v1(
        DeviceEndpoint(ledfx), "PUT", {"config": {"universe": 3}}, device_id="a"
    )
    assert "with existing device C" in v1_reason(response)
    assert a.config.universe == 1


async def test_an_update_finds_a_clash_with_a_device_at_the_same_address() -> None:
    # One of them has a host name, and the other the address behind it.
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    by_name, by_address = (
        ArtNetDevice(
            ledfx,
            ArtNetDevice.Config.model_validate(
                {"name": name, "ip_address": host, "dmx_start_address": first}
            ),
        )
        for name, host, first in (("A", "strip.local", 1), ("B", "10.0.0.5", 4))
    )
    by_name.__dict__["_id"], by_address.__dict__["_id"] = "a", "b"
    by_name._destination = by_address._destination = IPv4Address("10.0.0.5")
    devices._objects = {"a": by_name, "b": by_address}
    _, response = await call_v1(
        DeviceEndpoint(ledfx),
        "PUT",
        {"config": {"dmx_start_address": 4}},
        device_id="a",
    )
    assert "with existing device B" in v1_reason(response)
    assert by_name.config.dmx_start_address == 1


def _registered_e131(
    ledfx: MagicMock, device_id: str, name: str, **settings: object
) -> E131Device:
    device = E131Device(
        ledfx,
        E131Device.Config.model_validate(
            {
                "name": name,
                "ip_address": "10.0.0.5",
                "pixel_count": 1,
                **settings,
            }
        ),
    )
    device.__dict__["_id"] = device_id
    device._destination = IPv4Address("10.0.0.5")
    return device


def _registered_artnet(
    ledfx: MagicMock, device_id: str, name: str, **settings: object
) -> ArtNetDevice:
    device = ArtNetDevice(
        ledfx,
        ArtNetDevice.Config.model_validate(
            {
                "name": name,
                "ip_address": "10.0.0.5",
                "pixel_count": 1,
                **settings,
            }
        ),
    )
    device.__dict__["_id"] = device_id
    device._destination = IPv4Address("10.0.0.5")
    return device


@pytest.mark.parametrize(
    ("setting", "old", "new"),
    [
        ("universe_size", 510, 512),
        ("packet_priority", 100, 120),
    ],
)
async def test_sacn_devices_sharing_a_universe_can_change_shared_settings_in_turn(
    setting: str, old: int, new: int
) -> None:
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    a = _registered_e131(
        ledfx, "a", "A", universe=1, channel_offset=0, **{setting: old}
    )
    b = _registered_e131(
        ledfx, "b", "B", universe=1, channel_offset=3, **{setting: old}
    )
    devices._objects = {"a": a, "b": b}
    endpoint = DeviceEndpoint(ledfx)

    _, first = await call_v1(endpoint, "PUT", {"config": {setting: new}}, device_id="a")
    assert first["status"] == "success", first
    assert getattr(a.config, setting) == new

    _, second = await call_v1(
        endpoint, "PUT", {"config": {setting: new}}, device_id="b"
    )
    assert second["status"] == "success", second
    assert getattr(b.config, setting) == new


@pytest.mark.parametrize(
    ("base", "setting", "old", "new"),
    [
        ({}, "packet_size", 510, 512),
        ({"packet_size": 511}, "even_packet_size", True, False),
    ],
)
async def test_artnet_devices_sharing_a_universe_can_change_shared_settings_in_turn(
    base: dict[str, object], setting: str, old: object, new: object
) -> None:
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    a = _registered_artnet(
        ledfx, "a", "A", universe=0, dmx_start_address=1, **base, **{setting: old}
    )
    b = _registered_artnet(
        ledfx, "b", "B", universe=0, dmx_start_address=4, **base, **{setting: old}
    )
    devices._objects = {"a": a, "b": b}
    endpoint = DeviceEndpoint(ledfx)

    _, first = await call_v1(endpoint, "PUT", {"config": {setting: new}}, device_id="a")
    assert first["status"] == "success", first
    assert getattr(a.config, setting) == new

    _, second = await call_v1(
        endpoint, "PUT", {"config": {setting: new}}, device_id="b"
    )
    assert second["status"] == "success", second
    assert getattr(b.config, setting) == new


async def test_three_devices_in_a_row_can_change_universe_size_in_turn() -> None:
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    a = _registered_e131(ledfx, "a", "A", universe=1, channel_offset=0)
    b = _registered_e131(ledfx, "b", "B", universe=1, channel_offset=3)
    c = _registered_e131(ledfx, "c", "C", universe=1, channel_offset=6)
    devices._objects = {"a": a, "b": b, "c": c}
    endpoint = DeviceEndpoint(ledfx)

    for device_id, device in (("a", a), ("b", b), ("c", c)):
        _, resp = await call_v1(
            endpoint, "PUT", {"config": {"universe_size": 512}}, device_id=device_id
        )
        assert resp["status"] == "success", resp
        assert device.config.universe_size == 512


async def test_long_strip_sharing_next_universe_can_change_universe_size_in_turn() -> (
    None
):
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    a = _registered_e131(
        ledfx, "a", "A", universe=1, pixel_count=200, universe_size=510
    )
    b = _registered_e131(
        ledfx,
        "b",
        "B",
        universe=2,
        channel_offset=90,
        pixel_count=10,
        universe_size=510,
    )
    devices._objects = {"a": a, "b": b}
    endpoint = DeviceEndpoint(ledfx)

    _, first = await call_v1(
        endpoint, "PUT", {"config": {"universe_size": 512}}, device_id="a"
    )
    assert first["status"] == "success", first
    assert a.config.universe_size == 512

    _, second = await call_v1(
        endpoint, "PUT", {"config": {"universe_size": 512}}, device_id="b"
    )
    assert second["status"] == "success", second
    assert b.config.universe_size == 512


async def test_changing_universe_size_with_overlapping_channels_is_still_refused() -> (
    None
):
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    a = _registered_e131(
        ledfx, "a", "A", universe=1, channel_offset=0, universe_size=510
    )
    b = _registered_e131(
        ledfx, "b", "B", universe=1, channel_offset=3, universe_size=510
    )
    devices._objects = {"a": a, "b": b}
    _, resp = await call_v1(
        DeviceEndpoint(ledfx),
        "PUT",
        {"config": {"universe_size": 512, "channel_offset": 3}},
        device_id="a",
    )
    assert resp["status"] == "failed", resp
    assert "with existing device B" in v1_reason(resp)
    assert a.config.universe_size == 510


async def test_moving_into_another_universe_with_different_size_is_still_refused() -> (
    None
):
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    a = _registered_e131(
        ledfx, "a", "A", universe=1, channel_offset=0, universe_size=512
    )
    b = _registered_e131(
        ledfx, "b", "B", universe=2, channel_offset=3, universe_size=510
    )
    devices._objects = {"a": a, "b": b}
    _, resp = await call_v1(
        DeviceEndpoint(ledfx),
        "PUT",
        {"config": {"universe": 2}},
        device_id="a",
    )
    assert resp["status"] == "failed", resp
    assert "with existing device B" in v1_reason(resp)
    assert a.config.universe == 1


async def test_clearing_the_address_of_a_multicast_device_stores_none() -> None:
    # The frontend's edit form sends an empty field as "".
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    device = registered_multicast_e131(ledfx, "a", "A", 1)
    device.update_config({"ip_address": "10.0.0.5"})
    devices._objects = {"a": device}
    status, response = await call_v1(
        DeviceEndpoint(ledfx), "PUT", {"config": {"ip_address": ""}}, device_id="a"
    )
    assert (status, response["status"]) == (200, "success")
    assert device.config.ip_address is None


async def test_overlapping_multicast_devices_in_a_stored_config_are_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Both still load: the old check compared only starting universes.
    ledfx = fake_ledfx()
    ledfx.loop = asyncio.get_running_loop()
    ledfx.config_store.quarantine = False
    manager = DeviceManager(ledfx, context_of_core(ledfx))
    ledfx.devices = manager
    entries = [
        DeviceEntry(
            id="a",
            type="e131",
            config={
                "name": "A",
                "transmission": "multicast",
                "universe": 1,
                "pixel_count": 200,
            },
        ),
        DeviceEntry(
            id="b",
            type="e131",
            config={"name": "B", "transmission": "multicast", "universe": 2},
        ),
    ]
    with caplog.at_level(logging.WARNING, logger="ledfx.devices"):
        manager.create_from_config(entries)
    assert sorted(device.id for device in manager.values()) == ["a", "b"]
    [_, warned_of_b] = [record.getMessage() for record in caplog.records]
    assert "A" in warned_of_b and "B" in warned_of_b


async def test_multicast_devices_on_other_universes_are_checked_no_further() -> None:
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    devices._objects = {"old": multicast_e131("Old", 1)}
    config = {"name": "New", "transmission": "multicast", "universe": 2}
    added = await devices.add_new_device("e131", config)
    assert devices.get(added.id) is added


async def test_a_multicast_device_shares_no_address_with_a_unicast_one() -> None:
    ledfx = fake_ledfx()
    devices = real_devices(ledfx)
    old = multicast_e131("Old", 1, ip_address="10.0.0.5")
    devices._objects = {"old": old}
    config = {"name": "New", "ip_address": "10.0.0.5", "pixel_count": 10}
    with patch(
        "ledfx.devices.context.look_up",
        AsyncMock(return_value=IPv4Address("10.0.0.5")),
    ):
        added = await devices.add_new_device("e131", config)
    assert devices.get(added.id) is added


async def test_device_update_rejects_a_config_that_is_not_an_object() -> None:
    ledfx = fake_ledfx()
    device = ledfx.devices.get.return_value
    _, response = await call_v1(
        DeviceEndpoint(ledfx), "PUT", {"config": 5}, device_id="d1"
    )
    assert v1_reason(response) == "'config' must be an object"
    device.update_config.assert_not_called()


async def test_device_update_errors_are_not_500s_and_name_the_device() -> None:
    ledfx = fake_ledfx()
    ledfx.devices.update_device_config.side_effect = ValueError("busy")
    status, response = await call_v1(
        DeviceEndpoint(ledfx), "PUT", {"config": {}}, device_id="d1"
    )
    assert status == 200 and "busy" in v1_reason(response)
    ledfx.devices.get.return_value = None
    _, response = await call_v1(DeviceEndpoint(ledfx), "PUT", {}, device_id="d1")
    assert v1_reason(response) == "Device with ID d1 not found"


# Integrations


async def test_integration_update_cannot_change_type() -> None:
    ledfx = fake_ledfx({"integrations": [{"id": "sp", "type": "spotify"}]})
    ledfx.integrations.get_class.return_value = Spotify
    ledfx.integrations.get.return_value.type = "qlc"
    body = {"id": "sp", "type": "spotify", "config": {"name": "x"}}
    _, response = await call_v1(IntegrationsEndpoint(ledfx), "POST", body)
    assert "is a qlc integration" in v1_reason(response)
    ledfx.integrations.destroy.assert_not_called()


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_integration_toggle_and_delete_name_the_missing_id(method: str) -> None:
    ledfx = fake_ledfx()
    ledfx.integrations.get.return_value = None
    endpoint = IntegrationsEndpoint(ledfx)
    _, response = await call_v1(endpoint, method, {"id": "nope"})
    assert v1_reason(response) == "Integration with id nope not found"
    _, response = await call_v1(endpoint, method, {"id": {}})
    assert v1_reason(response) == "Required attribute 'id' was not provided"


@pytest.mark.parametrize(
    "body", [{"type": {}, "config": {}}, {"id": [], "type": "spotify", "config": {}}]
)
async def test_integration_post_rejects_unhashable_ids(body: object) -> None:
    ledfx = fake_ledfx()
    ledfx.integrations.get_class.return_value = Spotify
    status, response = await call_v1(IntegrationsEndpoint(ledfx), "POST", body)
    assert status == 200 and response["status"] == "failed"
    ledfx.integrations.create.assert_not_called()
    ledfx.integrations.destroy.assert_not_called()


async def test_integration_info_filter_needs_an_object() -> None:
    ledfx = fake_ledfx()
    request = v1_request("GET", [])
    request.body_exists = True
    response = await IntegrationsEndpoint(ledfx).get(request)
    assert (
        v1_reason(json.loads(response.text or ""))
        == "Request body must be a JSON object"
    )


# Virtuals


async def test_virtual_put_rejects_a_non_bool_active() -> None:
    ledfx, virtual = _with_virtual()
    for active in ("false", 1):
        _, response = await call_v1(
            VirtualEndpoint(ledfx), "PUT", {"active": active}, virtual_id="v1"
        )
        assert v1_reason(response) == '"active" must be true or false'
    assert virtual.active is False


async def test_virtual_activation_failure_is_not_a_500() -> None:
    ledfx, virtual = _with_virtual(_Virtual(fail_activate=True))
    entry = _entry()
    virtual.entry = entry
    before = entry.model_dump()
    status, response = await call_v1(
        VirtualEndpoint(ledfx), "PUT", {"active": False}, virtual_id="v1"
    )
    assert status == 200 and "Cannot activate" in v1_reason(response)
    ledfx.config_store.request_save.assert_not_called()
    assert entry.model_dump() == before


@pytest.mark.parametrize("failure", ["set_effect", "stale_config"])
async def test_failed_effect_restore_on_activation_is_not_a_202(failure: str) -> None:
    ledfx, virtual = _with_virtual()
    virtual.running_effect = None
    entry = _entry()
    virtual.entry = entry
    before = entry.model_dump()
    virtual.get_effects_config.return_value = {"brightness": 1.0}
    if failure == "set_effect":
        virtual.set_effect.side_effect = ValueError(
            "Cannot activate, no configured device segments"
        )
    else:
        ledfx.effects.create.side_effect = ValidationError.from_exception_data(
            "Preset", [{"type": "missing", "loc": ("name",), "input": {}}]
        )
    status, response = await call_v1(
        VirtualEndpoint(ledfx), "PUT", {"active": True}, virtual_id="v1"
    )
    assert status == 200 and v1_reason(response).startswith("Unable to set virtual v1")
    ledfx.config_store.request_save.assert_not_called()
    virtual.update_effect_config.assert_not_called()
    assert entry.model_dump() == before
    assert virtual.active is False


async def test_segment_errors_are_not_500s() -> None:
    ledfx, virtual = _with_virtual()
    ledfx.devices.get.return_value = None  # a gap has no device
    virtual.update_segments.side_effect = ValueError("bad")
    segments = [["gap", 0, 1, False]]
    status, response = await call_v1(
        VirtualEndpoint(ledfx), "POST", {"segments": segments}, virtual_id="v1"
    )
    assert status == 200 and "bad" in v1_reason(response)
    # update_segments restores itself; the endpoint doesn't call it again.
    virtual.update_segments.assert_called_once_with([Segment("gap", 0, 1, False)])
    ledfx.config_store.request_save.assert_not_called()


@pytest.mark.parametrize(
    "segments", [5, [5], [[5, 0, 1, False]], [["d1", "0", 1, False]], [["d1", 0]]]
)
def test_malformed_segments_are_a_value_error(segments: object) -> None:
    virtual = object.__new__(Virtual)
    virtual.lock = threading.Lock()
    virtual._ledfx = MagicMock(loop=None)
    with pytest.raises(ValueError, match="Invalid segment"):
        virtual.update_segments(segments)


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ({"config": 5}, '"config" must be an object'),
        ({"id": {}, "config": {}}, '"id" must be a string'),
    ],
)
async def test_bad_virtual_posts_are_named(body: object, reason: str) -> None:
    ledfx = fake_ledfx()
    _, response = await call_v1(VirtualsEndpoint(ledfx), "POST", body)
    assert v1_reason(response) == reason


async def test_new_virtual_is_validated_before_its_id_is_made() -> None:
    ledfx = fake_ledfx()
    status, response = await call_v1(VirtualsEndpoint(ledfx), "POST", {"config": {}})
    assert status == 400 and response["errors"][0]["loc"] == ["name"]
    ledfx.virtuals.create.assert_not_called()


# Virtual effects and presets


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ({"type": 5}, "Unknown effect type: 5"),
        ({"type": "nope"}, "Unknown effect type: nope"),
        ({"type": "single_color", "config": 5}, "'config' must be an object"),
    ],
)
async def test_bad_effect_posts_are_named(body: object, reason: str) -> None:
    ledfx, _ = _with_virtual()
    _, response = await call_v1(
        VirtualEffectsEndpoint(ledfx), "POST", body, virtual_id="v1"
    )
    assert v1_reason(response) == reason
    ledfx.effects.create.assert_not_called()


async def test_effect_put_without_type_updates_the_active_effect() -> None:
    ledfx, virtual = _with_virtual()
    virtual.active_effect.config = PluginConfig.model_validate({})
    virtual.active_effect.stored_config = virtual.active_effect.config
    ledfx.effects.get_class.return_value.config_model.return_value = PluginConfig
    # The real conversion, over the mocked effect class.
    ledfx.effects.validate_plain_config.side_effect = partial(
        EffectRegistry.validate_plain_config, ledfx.effects
    )
    virtual.active_effect.name = "Single Color"
    body = {"config": {"brightness": 0.5}}
    _, response = await call_v1(
        VirtualEffectsEndpoint(ledfx), "PUT", body, virtual_id="v1"
    )
    assert response["status"] == "success"
    virtual.active_effect.update_config.assert_called_once_with({"brightness": 0.5})
    ledfx.effects.create.assert_not_called()


async def test_effect_put_rejects_a_config_that_is_not_an_object() -> None:
    ledfx, virtual = _with_virtual()
    _, response = await call_v1(
        VirtualEffectsEndpoint(ledfx), "PUT", {"config": [1]}, virtual_id="v1"
    )
    assert v1_reason(response) == "'config' must be an object"
    virtual.active_effect.update_config.assert_not_called()


async def test_effect_set_failure_is_not_a_500() -> None:
    ledfx, virtual = _with_virtual()
    virtual.set_effect.side_effect = ValueError("no segments")
    status, response = await call_v1(
        VirtualEffectsEndpoint(ledfx), "POST", {"type": "single_color"}, virtual_id="v1"
    )
    assert status == 200 and "no segments" in v1_reason(response)


async def test_effect_delete_needs_a_string_type() -> None:
    ledfx, _ = _with_virtual()
    _, response = await call_v1(
        EffectsDeleteEndpoint(ledfx), "POST", {"type": {}}, virtual_id="v1"
    )
    assert v1_reason(response) == "Required attribute 'type' was not provided"


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (
            {"category": "user_presets", "effect_id": {}, "preset_id": "p"},
            "category, effect_id and preset_id must be strings",
        ),
        (
            {"category": "ledfx_presets", "effect_id": "nope", "preset_id": "reset"},
            "Unknown effect type: nope",
        ),
    ],
)
async def test_bad_preset_activations_are_named(body: object, reason: str) -> None:
    ledfx, _ = _with_virtual()
    _, response = await call_v1(
        VirtualPresetsEndpoint(ledfx), "PUT", body, virtual_id="v1"
    )
    assert v1_reason(response) == reason
    ledfx.effects.create.assert_not_called()


async def test_renaming_a_preset_of_an_effect_without_user_presets() -> None:
    ledfx = fake_ledfx()
    body = {"category": "user_presets", "preset_id": "p", "name": "n"}
    _, response = await call_v1(PresetsEndpoint(ledfx), "PUT", body, effect_id="energy")
    assert "Preset p does not exist" in v1_reason(response)


async def test_preset_delete_needs_a_string_id() -> None:
    ledfx = fake_ledfx({"user_presets": {"energy": {}}})
    body = {"category": "user_presets", "preset_id": ["p"]}
    _, response = await call_v1(
        PresetsEndpoint(ledfx), "DELETE", body, effect_id="energy"
    )
    assert v1_reason(response) == 'Required attribute "preset_id" was not provided'


# Scenes


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_scene_requests_without_an_id_are_named(method: str) -> None:
    ledfx = fake_ledfx()
    _, response = await call_v1(ScenesEndpoint(ledfx), method, {"action": "activate"})
    assert v1_reason(response) == 'Required attribute "id" was not provided'


async def test_deleting_a_missing_scene_names_it() -> None:
    ledfx = fake_ledfx()
    ledfx.scenes = SceneManager(ledfx)
    _, response = await call_v1(ScenesEndpoint(ledfx), "DELETE", {"id": "nope"})
    assert v1_reason(response) == "Scene nope does not exist"


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ({"name": 5}, '"name" must be a string'),
        ({"id": 5}, '"id" must be a string'),
        ({"name": "s", "virtuals": []}, '"virtuals" must be an object'),
    ],
)
async def test_bad_scene_posts_are_named(body: object, reason: str) -> None:
    ledfx = fake_ledfx()
    _, response = await call_v1(ScenesEndpoint(ledfx), "POST", body)
    assert v1_reason(response) == reason
    assert not ledfx.config.scenes


async def test_scene_delay_is_in_seconds() -> None:
    ledfx = fake_ledfx({"scenes": {"s1": {"name": "S1"}}})
    ledfx.scenes = SceneManager(ledfx)
    body = {"id": "s1", "action": "activate_in", "ms": 5}
    _, response = await call_v1(ScenesEndpoint(ledfx), "PUT", body)
    assert v1_reason(response) == "Scene S1 will activate in 5s"
    assert ledfx.loop.call_later.call_args.args[0] == 5


# Playlists


def _playlists(ledfx: MagicMock) -> PlaylistsEndpoint:
    ledfx.playlists = PlaylistManager(ledfx)
    return PlaylistsEndpoint(ledfx)


async def test_invalid_playlist_is_a_validation_error() -> None:
    ledfx = fake_ledfx()
    body = {"name": "p", "mode": "sideways"}
    status, response = await call_v1(_playlists(ledfx), "POST", body)
    assert status == 400
    assert ["mode"] in [e["loc"] for e in response["errors"]]
    assert not ledfx.config.playlists


async def test_playlist_name_must_be_a_string() -> None:
    ledfx = fake_ledfx()
    _, response = await call_v1(_playlists(ledfx), "POST", {"name": 5})
    assert "'id' or 'name'" in v1_reason(response)


async def test_invalid_playlist_timing_is_a_validation_error() -> None:
    ledfx = fake_ledfx()
    body = {"action": "start", "id": "p", "timing": {"jitter": "lots"}}
    status, response = await call_v1(_playlists(ledfx), "PUT", body)
    assert status == 400 and response["errors"]


@pytest.mark.parametrize(
    ("method", "body"),
    [("PUT", {"action": "start", "id": [1]}), ("DELETE", {"id": {}})],
)
async def test_playlist_ids_must_be_strings(method: str, body: object) -> None:
    ledfx = fake_ledfx()
    status, response = await call_v1(_playlists(ledfx), method, body)
    assert status == 200 and "id required" in v1_reason(response)


async def test_playlist_start_is_refused_in_safe_mode() -> None:
    ledfx = fake_ledfx(
        {
            "scenes": {"s1": {"name": "S1"}},
            "playlists": {"p": {"id": "p", "name": "P", "items": [{"scene_id": "s1"}]}},
        }
    )
    ledfx.config_store.error = "the config could not be backed up"
    endpoint = _playlists(ledfx)
    status, response = await call_v1(endpoint, "PUT", {"action": "start", "id": "p"})
    assert status == 200
    assert v1_reason(response).startswith("Config changes are disabled in safe mode")
    assert (await ledfx.playlists.get_state())["active_playlist"] is None


# Assets, images, discovery, audio, Sendspin


async def test_asset_upload_must_be_multipart() -> None:
    request = v1_request("POST", raw="not json")
    request.match_info = dict[str, str]()
    response = await AssetsEndpoint(fake_ledfx()).handler(request)
    assert (
        v1_reason(json.loads(response.text or ""))
        == "Upload must be multipart/form-data"
    )


@pytest.mark.parametrize(
    ("endpoint", "method", "body", "reason"),
    [
        (AssetsEndpoint, "DELETE", {"path": 5}, "No path provided for deletion"),
        (
            AssetsDownloadEndpoint,
            "POST",
            {"path": 5},
            'Required string attribute "path" was not provided',
        ),
        (
            GetGifFramesEndpoint,
            "POST",
            {"path_url": []},
            'Required string attribute "path_url" was not provided',
        ),
        (
            FindLifxEndpoint,
            "POST",
            {"ip_address": 5},
            'Required string attribute "ip_address" was not provided',
        ),
        (
            FindOpenRGBDevicesEndpoint,
            "POST",
            {"port": []},
            "Unable to convert [] to int.",
        ),
        # A JSON Infinity is a float inf: int() raises OverflowError.
        (
            FindOpenRGBDevicesEndpoint,
            "POST",
            {"port": float("inf")},
            "Unable to convert inf to int.",
        ),
        (
            AssetsThumbnailEndpoint,
            "POST",
            {"path": "a.png", "size": float("inf")},
            "Size must be an integer",
        ),
        (
            AudioDevicesEndpoint,
            "PUT",
            {},
            "Required attribute 'audio_device' was not provided",
        ),
    ],
)
async def test_wrong_typed_fields_are_named(
    endpoint: type[RestEndpoint], method: str, body: object, reason: str
) -> None:
    ledfx = fake_ledfx()
    request = v1_request(method, body)
    request.query = dict[str, str]()
    request.match_info = dict[str, str]()
    response = await endpoint(ledfx).handler(request)
    assert v1_reason(json.loads(response.text or "")) == reason


async def test_audio_device_index_cannot_be_a_bool() -> None:
    with patch(
        "ledfx.api.audio_devices.audio_devices.valid_device_indexes",
        return_value=[0, 1],
    ):
        _, response = await call_v1(
            AudioDevicesEndpoint(fake_ledfx()), "PUT", {"audio_device": True}
        )
    assert v1_reason(response) == "Invalid device index [True]"


@patch("ledfx.api.sendspin_servers._sendspin_available", return_value=True)
async def test_sendspin_server_id_must_be_a_string(_) -> None:
    body = {"id": 5, "server_url": "ws://192.168.1.12:8927/sendspin"}
    _, response = await call_v1(SendspinServersEndpoint(fake_ledfx()), "POST", body)
    assert v1_reason(response) == "Required key not provided: 'id'"
