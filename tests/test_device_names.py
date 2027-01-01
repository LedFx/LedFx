"""Device names are unique, ignoring case and surrounding spaces, and a
device's own virtual carries its name: adding or renaming a device is
refused when another device, or a virtual other than its own, has the
name (finding 18 of the ids plan: renames never checked names)."""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Generator
from contextlib import contextmanager
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import requests

from ledfx.configuration.fields import DeviceId
from ledfx.configuration.models import VirtualConfig, replace_model
from ledfx.devices import Device, DeviceManager, SubVirtual
from ledfx.devices.wled import WLEDDevice
from ledfx.errors import Invalid, SafeMode
from ledfx.names import NameInUse
from ledfx.virtuals import Virtual
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_wled_http import http_answered_by
from tests.test_utilities.sentences import refused_with
from tests.test_utilities.virtuals_core import (
    enter_safe_mode,
    install_virtuals,
    stop_virtuals,
    virtual_called,
)
from tests.test_wled_requests import kitchen_reply


@pytest.fixture
async def core() -> AsyncIterator[MagicMock]:
    """A core with a real DeviceManager and VirtualManager, a dummy device
    "Desk" with its own virtual, and a user virtual "Shelf"."""
    core = install_virtuals(fake_ledfx())
    core.loop = asyncio.get_running_loop()
    core.devices = DeviceManager(core, context_of_core(core))
    await core.devices.add_new_device("dummy", {"name": "Desk", "pixel_count": 10})
    core.virtuals.add(VirtualConfig(name="Shelf"))
    yield core
    stop_virtuals(core)


def desk(core: MagicMock) -> Device:
    """The fixture's device, whatever it is called now."""
    device = core.devices.get(core.config.devices[0].id)
    assert device is not None
    return device


def own_virtual(core: MagicMock) -> Virtual:
    virtual = core.virtuals.own_virtual(desk(core).id)
    assert virtual is not None
    return virtual


def own_virtual_name(core: MagicMock) -> str:
    return own_virtual(core).name


def stored_names(core: MagicMock) -> tuple[list[str], list[str]]:
    devices = [str(entry.config["name"]) for entry in core.config.devices]
    virtuals = [entry.config.name for entry in core.config.virtuals]
    return devices, virtuals


@contextmanager
def name_refused(kind: str, holder_name: str) -> Generator[None]:
    """The name is taken by the {kind} called holder_name."""
    with pytest.raises(NameInUse) as refused:
        yield
    assert (refused.value.kind, refused.value.holder_name) == (kind, holder_name)


@pytest.mark.parametrize("name", ["desk", " DESK", "shelf"])
async def test_a_new_device_may_not_take_a_name_in_use(
    core: MagicMock, name: str
) -> None:
    """A device's name is its own virtual's too, so a user virtual's name
    is as taken as another device's."""
    before = stored_names(core)
    with pytest.raises(NameInUse):
        await core.devices.add_new_device("dummy", {"name": name, "pixel_count": 5})
    assert [device.name for device in core.devices.values()] == ["Desk"]
    assert stored_names(core) == before


async def test_a_device_needs_a_name(core: MagicMock) -> None:
    before = stored_names(core)
    with refused_with(Invalid, "device_name_missing"):
        await core.devices.add_new_device("dummy", {"name": " ", "pixel_count": 5})
    with refused_with(Invalid, "device_name_missing"):
        core.devices.update_device_config(desk(core), {"name": ""})
    assert (desk(core).name, own_virtual_name(core)) == ("Desk", "Desk")
    assert stored_names(core) == before


async def test_a_rename_renames_the_own_virtual(core: MagicMock) -> None:
    core.config_store.request_save.reset_mock()

    core.devices.update_device_config(desk(core), {"name": "Office"})

    assert desk(core).name == "Office"
    assert own_virtual_name(core) == "Office"
    assert stored_names(core)[1][0] == "Office"
    core.config_store.request_save.assert_called()


@pytest.mark.parametrize("name", ["Shelf", "SHELF "])
async def test_a_rename_may_not_take_a_virtuals_name(
    core: MagicMock, name: str
) -> None:
    with name_refused("virtual", "Shelf"):
        core.devices.update_device_config(desk(core), {"name": name})
    assert desk(core).name == "Desk"
    assert own_virtual_name(core) == "Desk"


async def test_a_rename_may_not_take_another_devices_name(core: MagicMock) -> None:
    await core.devices.add_new_device("dummy", {"name": "Lamp", "pixel_count": 5})
    with name_refused("device", "Lamp"):
        core.devices.update_device_config(desk(core), {"name": "lamp"})
    assert desk(core).name == "Desk"
    assert own_virtual_name(core) == "Desk"


async def test_a_device_may_change_the_case_of_its_name(core: MagicMock) -> None:
    core.devices.update_device_config(desk(core), {"name": "DESK"})
    assert (desk(core).name, own_virtual_name(core)) == ("DESK", "DESK")


async def test_a_stored_duplicate_may_change_the_case_of_its_name(
    core: MagicMock,
) -> None:
    """A second "Desk" from a config saved before names were unique, with
    its own virtual of the same name."""
    second = await core.devices.add_new_device(
        "dummy", {"name": "Second", "pixel_count": 10}
    )
    seconds_virtual = core.virtuals.own_virtual(second.id)
    second.update_config({"name": "desk "})
    seconds_virtual.replace_config(replace_model(seconds_virtual.config, name="desk "))

    core.devices.update_device_config(second, {"name": "DESK"})

    assert (second.name, seconds_virtual.name) == ("DESK", "DESK")
    assert desk(core).name == "Desk"


async def test_resending_the_name_leaves_a_renamed_own_virtual_alone(
    core: MagicMock,
) -> None:
    """The UI's device settings send the whole config back. A device whose
    own virtual the user renamed keeps that virtual's name when the
    device's name is sent unchanged."""
    core.virtuals.rename(own_virtual(core).id, "Lamp")

    core.devices.update_device_config(desk(core), {"name": "Desk", "pixel_count": 12})

    assert desk(core).pixel_count == 12
    assert own_virtual_name(core) == "Lamp"


async def test_a_rename_in_safe_mode_is_refused(core: MagicMock) -> None:
    """The own virtual can't be renamed in safe mode, so neither can the
    device: the two names would part."""
    enter_safe_mode(core)
    with pytest.raises(SafeMode):
        core.devices.update_device_config(desk(core), {"name": "Office"})
    assert (desk(core).name, own_virtual_name(core)) == ("Desk", "Desk")


async def resolve_as_given(host: str) -> IPv4Address:
    return IPv4Address(host)


async def test_a_found_wled_takes_the_first_free_name(core: MagicMock) -> None:
    """A WLED added by its address alone (as discovery adds it) is named
    by the device. A name in use is numbered, not refused: refusing would
    lose the device."""
    await core.devices.add_new_device("dummy", {"name": "Kitchen", "pixel_count": 5})
    with (
        patch("ledfx.utils.WLED._http", http_answered_by(kitchen_reply)),
        patch("ledfx.devices.context.look_up", side_effect=resolve_as_given),
        patch.object(WLEDDevice, "async_initialize", AsyncMock()),
    ):
        found = await core.devices.add_new_device("wled", {"ip_address": "192.0.2.7"})
    assert found.name == "Kitchen (2)"
    assert core.virtuals.own_virtual(found.id).name == "Kitchen (2)"


async def test_a_wled_named_by_the_user_is_refused_a_name_in_use(
    core: MagicMock,
) -> None:
    with (
        patch("ledfx.utils.WLED._http", http_answered_by(kitchen_reply)),
        patch("ledfx.devices.context.look_up", side_effect=resolve_as_given),
        patch.object(WLEDDevice, "async_initialize", AsyncMock()),
        name_refused("device", "Desk"),
    ):
        await core.devices.add_new_device(
            "wled", {"name": "desk", "ip_address": "192.0.2.7"}
        )


def nameless_reply(url: str, *, timeout: float) -> requests.Response:
    reply = requests.Response()
    reply.status_code = 200
    reply._content = (
        b'{"brand": "WLED", "name": "", "mac": "aabbccddeeff",'
        b' "vid": 2304090, "leds": {"count": 30, "rgbw": false}}'
    )
    return reply


def null_named_reply(url: str, *, timeout: float) -> requests.Response:
    reply = requests.Response()
    reply.status_code = 200
    reply._content = (
        b'{"brand": "WLED", "name": null, "mac": "aabbccddeeff",'
        b' "vid": 2304090, "leds": {"count": 30, "rgbw": false}}'
    )
    return reply


def unnamed_reply(url: str, *, timeout: float) -> requests.Response:
    reply = requests.Response()
    reply.status_code = 200
    reply._content = (
        b'{"brand": "WLED", "mac": "aabbccddeeff",'
        b' "vid": 2304090, "leds": {"count": 30, "rgbw": false}}'
    )
    return reply


@pytest.mark.parametrize("reply", [nameless_reply, null_named_reply, unnamed_reply])
@pytest.mark.parametrize("posted", [{}, {"name": ""}], ids=["by-address", "from-ui"])
async def test_a_wled_without_a_name_is_named_by_its_mac(
    core: MagicMock,
    posted: dict[str, str],
    reply: Callable[..., requests.Response],
) -> None:
    """As one that still has WLED's default name. The bundled UI posts the
    name the WLED reports."""
    with (
        patch("ledfx.utils.WLED._http", http_answered_by(reply)),
        patch("ledfx.devices.context.look_up", side_effect=resolve_as_given),
        patch.object(WLEDDevice, "async_initialize", AsyncMock()),
    ):
        found = await core.devices.add_new_device(
            "wled", {**posted, "ip_address": "192.0.2.7"}
        )
    assert found.name == "WLED-DDEEFF"


async def test_a_wled_without_a_name_keeps_the_name_it_was_posted_under(
    core: MagicMock,
) -> None:
    with (
        patch("ledfx.utils.WLED._http", http_answered_by(null_named_reply)),
        patch("ledfx.devices.context.look_up", side_effect=resolve_as_given),
        patch.object(WLEDDevice, "async_initialize", AsyncMock()),
    ):
        found = await core.devices.add_new_device(
            "wled", {"name": "Kitchen", "ip_address": "192.0.2.7"}
        )
    assert found.name == "Kitchen"


def default_named_reply(url: str, *, timeout: float) -> requests.Response:
    """The json/info reply of a WLED still under WLED's default name."""
    reply = requests.Response()
    reply.status_code = 200
    reply._content = (
        b'{"brand": "WLED", "name": "WLED", "mac": "aabbccddeeff",'
        b' "vid": 2304090, "leds": {"count": 30, "rgbw": false}}'
    )
    return reply


async def test_a_wled_posted_under_the_name_it_reports_is_numbered(
    core: MagicMock,
) -> None:
    """The bundled UI adds every WLED it found under the name the WLED
    reports (AddWledDialog). LedFx picked that name, not the user, so a
    second "WLED" is numbered, not refused."""
    with (
        patch("ledfx.utils.WLED._http", http_answered_by(default_named_reply)),
        patch("ledfx.devices.context.look_up", side_effect=resolve_as_given),
        patch.object(WLEDDevice, "async_initialize", AsyncMock()),
    ):
        first = await core.devices.add_new_device(
            "wled", {"name": "WLED", "ip_address": "192.0.2.7"}
        )
        second = await core.devices.add_new_device(
            "wled", {"name": "WLED", "ip_address": "192.0.2.8"}
        )
    assert (first.name, second.name) == ("WLED", "WLED (2)")
    assert core.virtuals.own_virtual(second.id).name == "WLED (2)"


@pytest.mark.parametrize("name", ["desk", " DESK "])
async def test_a_new_virtual_may_not_take_a_devices_name(
    core: MagicMock, name: str
) -> None:
    """A device's name is held by the device as well as by its own
    virtual: once that virtual is renamed, the name stays taken."""
    core.virtuals.rename(own_virtual(core).id, "Desk strip")
    with name_refused("device", "Desk"):
        core.virtuals.add(VirtualConfig(name=name))


async def test_a_device_may_change_its_case_beside_a_renamed_own_virtual(
    core: MagicMock,
) -> None:
    core.virtuals.rename(own_virtual(core).id, "Desk strip")
    core.devices.update_device_config(desk(core), {"name": "DESK"})
    assert desk(core).name == "DESK"


async def test_a_device_may_not_take_a_name_its_own_virtual_shares(
    core: MagicMock,
) -> None:
    """A config saved before names were unique: the own virtual and "Shelf"
    have the same name. It is the device that would newly take it."""
    virtual = own_virtual(core)
    virtual.replace_config(replace_model(virtual.config, name="Shelf"))
    with name_refused("virtual", "Shelf"):
        core.devices.update_device_config(desk(core), {"name": "Shelf"})
    assert desk(core).name == "Desk"


async def test_a_device_without_its_own_virtual_may_not_take_a_virtuals_name(
    core: MagicMock,
) -> None:
    core.virtuals.destroy(own_virtual(core).id)
    with name_refused("virtual", "Shelf"):
        core.devices.update_device_config(desk(core), {"name": "Shelf"})
    assert desk(core).name == "Desk"


async def test_a_virtual_rename_may_not_take_a_devices_name(core: MagicMock) -> None:
    core.virtuals.rename(own_virtual(core).id, "Desk strip")
    shelf = virtual_called(core, "Shelf")
    with name_refused("device", "Desk"):
        core.virtuals.rename(shelf.id, "DESK")
    assert shelf.name == "Shelf"


async def test_an_own_virtual_may_take_its_devices_name_back(core: MagicMock) -> None:
    core.virtuals.rename(own_virtual(core).id, "Desk strip")
    core.virtuals.rename(own_virtual(core).id, "desk")
    assert own_virtual_name(core) == "desk"


async def test_a_part_is_numbered_past_a_devices_name(core: MagicMock) -> None:
    await core.devices.add_new_device("dummy", {"name": "Desk-Front", "pixel_count": 5})
    core.virtuals.rename(virtual_called(core, "Desk-Front").id, "Front strip")
    desk_id = DeviceId(desk(core).id)
    core.virtuals.add_sub_virtuals(
        desk_id, [SubVirtual("front", "Front", None, [(0, 9)], rows=1)]
    )
    part = core.virtuals.part_virtual(desk_id, "front")
    assert part is not None
    assert part.name == "Desk-Front (2)"


async def test_a_renamed_device_keeps_its_id_in_the_log(
    core: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    device = desk(core)
    with caplog.at_level(logging.INFO, logger="ledfx.devices"):
        for name in ("Desk 2", "Desk 3"):
            core.devices.update_device_config(device, {"name": name})
    updates = [line for line in caplog.messages if "config updated" in line]
    assert len(updates) == 2
    assert all(f"({device.id})" in line for line in updates)
