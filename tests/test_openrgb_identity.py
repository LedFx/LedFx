"""An OpenRGB server numbers its devices anew when one comes or goes, and at each
start. A device of LedFx stays with its own one."""

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from openrgb.orgb import Device as ServerDevice
from typing_extensions import override

from ledfx.devices.openrgb import OpenRGB
from ledfx.found import FoundList
from ledfx.openrgb_identity import CHOSEN_BY_NUMBER, Wanted, identify, keys_of
from tests.test_openrgb_lifecycle import (
    FakeClient,
    FakeOpenRGBServer,
    FakeRGBDevice,
    openrgb_server,
)
from tests.test_openrgb_zones import add, core_with
from tests.test_utilities.device_output import flush_and_wait, settle
from tests.test_utilities.fake_openrgb import About
from tests.test_utilities.virtuals_core import stop_virtuals


class Server(FakeOpenRGBServer):
    """One with the devices of a list: name, LED count, serial number and place."""

    def __init__(self, *listed: tuple[str, int, str, str]) -> None:
        super().__init__(["Direct"])
        self.listed = listed
        # Called once, on the thread that connects.
        self.while_it_connects: Callable[[], None] | None = None

    def devices(self) -> list[FakeRGBDevice]:
        devices: list[FakeRGBDevice] = []
        for number, (name, led_count, serial, location) in enumerate(self.listed):
            zones = [("Keys", led_count)]
            device = FakeRGBDevice(number, self.modes, self.sock, zones)
            device.name, device.metadata = name, About(serial, location)
            devices.append(device)
        return devices

    @override
    def connect(
        self, address: str, port: int, name: str, protocol_version: int
    ) -> FakeClient:
        super().connect(address, port, name, protocol_version)
        if self.while_it_connects is not None:
            meanwhile, self.while_it_connects = self.while_it_connects, None
            meanwhile()
        self.clients[-1].devices = self.devices()
        return self.clients[-1]


FAN = ("Fan", 4, "F1", "usb1")
KEYS = ("Keyboard", 3, "", "hidraw3")
KEYS_MOVED = ("Keyboard", 3, "", "hidraw5")
RAM_A = ("RAM", 8, "", "0x58")
RAM_B = ("RAM", 8, "", "0x59")


async def run(change: Callable[[], None]) -> None:
    change()


def devices(*listed: tuple[str, int, str, str]) -> list[ServerDevice]:
    return cast(list[ServerDevice], Server(*listed).devices())


def key_of(wanted: tuple[str, int, str, str]) -> str:
    return keys_of(devices(wanted))[0]


def number_of(wanted: Wanted, *listed: tuple[str, int, str, str]) -> int | None:
    found = identify(devices(*listed), wanted)
    return None if found is None else found.device.id


def test_the_keys_stay_when_the_numbers_change() -> None:
    before = keys_of(devices(FAN, KEYS, RAM_A, RAM_B))
    assert len(set(before)) == 4
    assert keys_of(devices(RAM_B, KEYS)) == [before[3], before[1]]


def test_a_serial_number_tells_two_apart_that_changed_their_places() -> None:
    a, b = ("Strip", 8, "A", "hidraw1"), ("Strip", 8, "B", "hidraw2")
    now = [("Strip", 8, "B", "hidraw3"), ("Strip", 8, "A", "hidraw4")]
    assert number_of(Wanted(0, key_of(a), "Desk", 8), *now) == 1
    assert number_of(Wanted(1, key_of(b), "Shelf", 8), *now) == 0


def test_equal_devices_are_told_apart_by_their_order() -> None:
    assert len(set(keys_of(devices(RAM_A, RAM_A, RAM_A)))) == 3


@pytest.mark.parametrize(
    ("listed", "number"),
    [
        pytest.param([FAN, KEYS], 1, id="at its number"),
        pytest.param([KEYS, FAN], 0, id="at another number"),
        pytest.param([KEYS_MOVED, FAN], 0, id="at another place"),
        pytest.param([KEYS_MOVED, ("Keyboard", 3, "", "x")], 1, id="two are like it"),
        pytest.param([FAN, RAM_A], None, id="gone"),
    ],
)
def test_a_device_with_a_key_is_found(
    listed: list[tuple[str, int, str, str]], number: int | None
) -> None:
    wanted = Wanted(1, key_of(KEYS), "My keys", 3)
    assert number_of(wanted, *listed) == number


def test_an_equal_device_does_not_stand_in_for_one_that_is_gone() -> None:
    wanted = Wanted(1, key_of(RAM_B), "RAM 2", 8, taken=frozenset({key_of(RAM_A)}))
    assert number_of(wanted, RAM_A) is None


@pytest.mark.parametrize(
    ("name", "led_count", "number", "is_sure"),
    [
        pytest.param("Keyboard", 3, 0, True, id="name and LEDs fit one"),
        pytest.param("Keyboard", 5, 1, False, id="the LEDs don't fit"),
        pytest.param("Desk", 3, 1, False, id="the name doesn't fit"),
        pytest.param("RAM", 8, 1, False, id="two fit, none at its number"),
    ],
)
def test_a_device_without_a_key(
    name: str, led_count: int, number: int, is_sure: bool
) -> None:
    listed = devices(KEYS, FAN, RAM_A, RAM_B)
    found = identify(listed, Wanted(1, None, name, led_count))
    assert found is not None
    assert (found.device.id, found.key is not None) == (number, is_sure)


def test_of_two_that_fit_a_device_without_a_key_gets_the_one_at_its_number() -> None:
    found = identify(devices(FAN, RAM_A, RAM_B), Wanted(2, None, "RAM", 8))
    assert found is not None
    assert (found.device.id, found.key) == (2, key_of(RAM_B))


@pytest.mark.parametrize(
    ("name", "number"),
    [
        pytest.param("RAM", 2, id="the other one that fits"),
        pytest.param("My RAM", None, id="only the number says which"),
    ],
)
def test_a_device_without_a_key_leaves_the_others_theirs(
    name: str, number: int | None
) -> None:
    """The one at its number is that of another device of LedFx."""
    wanted = Wanted(1, None, name, 8, taken=frozenset({key_of(RAM_A)}))
    assert number_of(wanted, FAN, RAM_A, RAM_B) == number


def test_who_chose_a_number_gets_that_device() -> None:
    wanted = Wanted(1, CHOSEN_BY_NUMBER, "Keyboard", 3, frozenset({key_of(FAN)}))
    found = identify(devices(KEYS, FAN), wanted)
    assert found is not None
    assert (found.device.id, found.key) == (1, key_of(FAN))


@pytest.fixture
def server() -> Iterator[Server]:
    server = Server(FAN, KEYS)
    with openrgb_server(server):
        yield server


@pytest.fixture
async def core(tmp_path: Path) -> AsyncIterator[MagicMock]:
    core = core_with({}, tmp_path)
    yield core
    stop_virtuals(core)


def number_and_key(core: MagicMock) -> tuple[object, str | None]:
    """As they are stored."""
    (entry,) = core.config.devices
    return entry.config.get("openrgb_id", 0), entry.hardware_id


async def test_a_device_gets_its_key_when_it_is_added(
    core: MagicMock, server: Server
) -> None:
    """Of the one with this number, whatever its name is."""
    device = await add(core, name="Fan", openrgb_id=1)
    assert device.hardware_id == key_of(KEYS)
    assert number_and_key(core) == (1, key_of(KEYS))


async def test_a_device_follows_its_own_one_to_another_number(
    core: MagicMock, server: Server
) -> None:
    device = await add(core, openrgb_id=1)
    server.listed = (KEYS, FAN)
    device.activate()
    await settle(device)
    assert device.online
    flush_and_wait(device, np.ones((3, 3)))
    # The number is in the header of what is sent.
    assert server.sock.received[4:8] == bytes(4)
    assert number_and_key(core) == (0, key_of(KEYS))


async def test_a_list_that_changes_while_a_device_streams(
    core: MagicMock, server: Server
) -> None:
    device = await add(core, openrgb_id=1)
    device.activate()
    await settle(device)
    server.listed = (KEYS, FAN)
    server.sock.has_news = True
    flush_and_wait(device, np.ones((3, 3)))
    assert not server.sock.received
    server.sock.has_news = False
    await settle(device)
    async with asyncio.timeout(10):
        while number_and_key(core)[0] != 0:
            await asyncio.sleep(0.01)
    await settle(device)
    flush_and_wait(device, np.ones((3, 3)))
    assert server.sock.received[4:8] == bytes(4)


async def test_a_device_that_is_gone_is_offline(
    core: MagicMock, server: Server
) -> None:
    device = await add(core, openrgb_id=1)
    server.listed = (FAN, RAM_A)
    device.activate()
    await settle(device)
    assert not device.online
    trouble = device.trouble
    assert trouble is not None
    assert trouble.reason == "OpenRGB doesn't find this device now."
    assert number_and_key(core) == (1, key_of(KEYS))


async def test_of_two_equal_devices_one_goes(core: MagicMock, server: Server) -> None:
    core.found = FoundList(core)
    server.listed = (RAM_A, RAM_B)
    await add(core, name="RAM 1", openrgb_id=0)
    second = await add(core, name="RAM 2", openrgb_id=1)
    server.listed = (RAM_A,)
    second.activate()
    await settle(second)
    assert not second.online
    assert second.hardware_id == key_of(RAM_B)


async def test_a_device_from_before_the_keys_gets_one(
    core: MagicMock, server: Server
) -> None:
    device = await add(core, name="Keyboard", openrgb_id=1)
    device.hardware_id = core.config.devices[0].hardware_id = None
    server.listed = (KEYS, FAN)
    device.activate()
    await settle(device)
    assert device.online
    assert number_and_key(core) == (0, key_of(KEYS))


async def test_a_number_that_another_device_has_now(
    core: MagicMock, server: Server
) -> None:
    core.found = FoundList(core)
    server.listed = (FAN, RAM_A)
    await add(core, name="Fan", openrgb_id=0)
    ram = await add(core, name="My RAM", openrgb_id=1)
    ram.hardware_id = core.config.devices[1].hardware_id = None  # from before
    server.listed = (RAM_A, FAN)
    ram.activate()
    await settle(ram)
    assert ram.trouble is not None
    assert "Another device of LedFx has this number" in ram.trouble.reason
    # Another server can have the same devices.
    core.config.devices[0].hub_id = "hub_an0ther000"
    ram.update_config({"openrgb_id": 0})
    ram.update_config({"openrgb_id": 1})
    ram.hardware_id = None
    await settle(ram)
    assert ram.online


async def test_a_chosen_number_counts_after_a_restart(
    core: MagicMock, server: Server
) -> None:
    device = await add(core, name="Keyboard", openrgb_id=1)
    changed = {"openrgb_id": 0, "ip_address": "127.0.0.2"}
    core.devices.update_device_config(device, changed)
    assert number_and_key(core) == (0, CHOSEN_BY_NUMBER)
    (entry,) = core.config.devices
    again = OpenRGB(device._context, device.config)
    again.identify(entry.id, "openrgb")
    again.hardware_id = entry.hardware_id
    again.activate()
    await settle(again)
    assert number_and_key(core) == (0, key_of(FAN))


async def test_a_number_that_is_chosen_while_a_device_connects(
    core: MagicMock, server: Server
) -> None:
    device = await add(core, name="Keyboard", openrgb_id=1)
    changed = asyncio.Event()

    def change() -> None:
        device.update_config({"openrgb_id": 0})
        changed.set()

    server.while_it_connects = lambda: asyncio.run_coroutine_threadsafe(
        run(change), core.loop
    ).result(5)
    keys: list[str | None] = []
    with patch.object(
        OpenRGB, "_keep_key", autospec=True, side_effect=OpenRGB._keep_key
    ) as keep:
        device.activate()
        await changed.wait()
        await settle(device)
        keys = [call.args[1] for call in keep.call_args_list]
    assert keys == [CHOSEN_BY_NUMBER, key_of(FAN)]


async def test_a_device_that_nothing_identifies_keeps_to_its_number(
    core: MagicMock, server: Server
) -> None:
    device = await add(core, name="Desk", openrgb_id=1)
    device.hardware_id = core.config.devices[0].hardware_id = None
    device.activate()
    await settle(device)
    assert device.online
    assert number_and_key(core) == (1, None)


async def test_a_new_number_is_another_device(core: MagicMock, server: Server) -> None:
    device = await add(core, name="Keyboard", openrgb_id=1)
    device.activate()
    await settle(device)
    device.update_config({"openrgb_id": 0})
    await settle(device)
    assert (device.config.openrgb_id, device.hardware_id) == (0, key_of(FAN))
    # From then on LedFx follows that one.
    server.listed = (KEYS, FAN)
    device.deactivate()
    await settle(device)
    device.activate()
    await settle(device)
    assert (device.config.openrgb_id, device.hardware_id) == (1, key_of(FAN))


@pytest.mark.parametrize("change", [{"port": 6800}, {"ip_address": "127.0.0.2"}])
async def test_at_another_server_a_device_is_looked_for_anew(
    core: MagicMock, server: Server, change: dict[str, object]
) -> None:
    device = await add(core, name="Keyboard", openrgb_id=1)
    server.listed = (KEYS_MOVED, FAN)
    device.update_config(change)
    assert device.hardware_id is None
    device.activate()
    await settle(device)
    assert device.hardware_id == key_of(KEYS_MOVED)
    assert isinstance(device, OpenRGB)
    assert device.config.openrgb_id == 0
