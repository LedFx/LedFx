"""Adding a device is all or nothing (#2308): the waiting (its setup, the
read of its parts) happens before anything is stored, and the device, its
own virtual and its parts' virtuals are then stored in one step."""

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from ipaddress import IPv4Address
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import LedFxConfig, Segment, VirtualConfig
from ledfx.configuration.store import ConfigStore
from ledfx.devices import Device, DeviceManager, MatrixShape, SubVirtual
from ledfx.devices.dummy import DummyDevice
from ledfx.devices.launchpad import LaunchpadDevice
from ledfx.devices.wled import WLEDDevice
from ledfx.errors import AddressInUse, Conflict, Invalid
from ledfx.events import DeviceCreatedEvent, Event, Events
from ledfx.ids import IdKind, id_from_number, ids_from
from ledfx.messages import BadValue
from ledfx.utils import WLED, WLEDNoAnswer
from tests.test_utilities.device_core import real_devices
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_midi import midi_ports
from tests.test_utilities.listed_ids import ListedIdSource
from tests.test_utilities.sentences import refused_with
from tests.test_utilities.virtuals_core import (
    add_virtual,
    enter_safe_mode,
    entry_ids,
    entry_names,
    install_virtuals,
    stop_virtuals,
)

STRIP = {"name": "Strip", "pixel_count": 10}
FRONT = SubVirtual("front", "Front", None, [(0, 4)], rows=1)
# A virtual needs at least one row, so creating this part's fails.
IMPOSSIBLE = SubVirtual("back", "Back", None, [(5, 9)], rows=0)
# Enough for a fake WLED's answer to arrive. A sleep shorter than a tick of
# Windows's clock (16 ms) may end at once.
TIME_TO_REPORT_S = 0.05


@dataclass
class PartsRead:
    """Stands in for find_sub_virtuals: waits until it is released, then
    returns the parts."""

    parts: list[SubVirtual]
    started: asyncio.Event = field(default_factory=asyncio.Event)
    released: asyncio.Event = field(default_factory=asyncio.Event)

    async def find_sub_virtuals(self) -> list[SubVirtual]:
        self.started.set()
        await self.released.wait()
        return self.parts


@pytest.fixture
async def core(tmp_path: Path) -> AsyncIterator[MagicMock]:
    """A core with a real DeviceManager and ConfigStore, no devices, and the
    user's virtual "shelf". The store writes config.json in tmp_path as soon
    as a save is asked for."""
    core = install_virtuals(fake_ledfx())
    core.config_store = ConfigStore(str(tmp_path), core.config)
    core.loop = asyncio.get_running_loop()
    real_devices(core)
    add_virtual(core, "shelf", "Shelf", [])
    yield core
    stop_virtuals(core)


@pytest.fixture
def slow_read(monkeypatch: pytest.MonkeyPatch) -> PartsRead:
    """Adding a dummy device waits for this read of its parts."""
    read = PartsRead([FRONT])
    monkeypatch.setattr(DummyDevice, "find_sub_virtuals", read.find_sub_virtuals)
    return read


@pytest.fixture
def slow_read_of_a_wled(monkeypatch: pytest.MonkeyPatch) -> PartsRead:
    """Adding a WLED waits for this read of its segments."""
    read = PartsRead([])
    monkeypatch.setattr(WLEDDevice, "find_sub_virtuals", read.find_sub_virtuals)
    return read


def start_adding(core: MagicMock) -> "asyncio.Task[object]":
    return asyncio.create_task(core.devices.add_new_device("dummy", dict(STRIP)))


def assert_nothing_was_added(core: MagicMock) -> None:
    devices = core.devices
    assert isinstance(devices, DeviceManager)
    assert devices.ids() == []
    assert core.config.devices == []
    assert list(core.virtuals) == ["shelf"]
    assert entry_ids(core) == ["shelf"]


async def test_a_failure_while_its_virtuals_are_made_leaves_nothing(
    core: MagicMock, tmp_path: Path
) -> None:
    """Its own virtual and its first part exist by then. Nothing is saved
    either."""
    has_shut_down = asyncio.Event()
    with (
        patch.object(
            DummyDevice,
            "find_sub_virtuals",
            AsyncMock(return_value=[FRONT, IMPOSSIBLE]),
        ),
        patch.object(
            DummyDevice, "async_shutdown", AsyncMock(side_effect=has_shut_down.set)
        ) as shutdown,
    ):
        with pytest.raises(ValidationError) as refused:
            await core.devices.add_new_device("dummy", dict(STRIP))
        assert [error["loc"] for error in refused.value.errors()] == [("rows",)]
        await asyncio.wait_for(has_shut_down.wait(), timeout=5)

    assert_nothing_was_added(core)
    assert not (tmp_path / "config.json").exists()
    shutdown.assert_awaited_once()


@pytest.mark.parametrize(
    "failing_step",
    ["ledfx.devices.DeviceEntry", "ledfx.configuration.store.ConfigStore.add_device"],
)
async def test_a_device_that_cannot_be_stored_is_not_registered(
    core: MagicMock, tmp_path: Path, failing_step: str
) -> None:
    with (
        patch(failing_step, side_effect=ValueError("refused")),
        pytest.raises(ValueError, match="refused"),
    ):
        await core.devices.add_new_device("dummy", dict(STRIP))
    assert_nothing_was_added(core)
    assert not (tmp_path / "config.json").exists()


async def test_a_failed_add_can_be_repeated(core: MagicMock) -> None:
    with (
        patch.object(
            DummyDevice, "find_sub_virtuals", AsyncMock(side_effect=OSError("gone"))
        ),
        pytest.raises(OSError, match="gone"),
    ):
        await core.devices.add_new_device("dummy", dict(STRIP))

    device = await core.devices.add_new_device("dummy", dict(STRIP))
    assert device.name == "Strip"
    assert entry_names(core) == ["Shelf", "Strip"]


@pytest.mark.parametrize("safe_mode", [False, True])
async def test_a_cancelled_add_leaves_nothing(
    core: MagicMock, slow_read: PartsRead, safe_mode: bool
) -> None:
    """In safe mode too, where the managers refuse a removal."""
    if safe_mode:
        enter_safe_mode(core)
    adding = start_adding(core)
    await slow_read.started.wait()
    adding.cancel()
    with pytest.raises(asyncio.CancelledError):
        await adding
    assert_nothing_was_added(core)


async def test_nobody_can_use_a_device_before_it_is_added(
    core: MagicMock, slow_read: PartsRead
) -> None:
    """So a failed add leaves no virtual on a device that is gone."""
    with ids_from(ListedIdSource([1])):
        adding = start_adding(core)
        await slow_read.started.wait()
    assert core.devices.ids() == []
    strip_id = id_from_number(IdKind.DEVICE, 1)
    with pytest.raises(Invalid):
        core.virtuals.set_segments(VirtualId("shelf"), [Segment(strip_id, 0, 4, False)])

    slow_read.released.set()
    await adding
    assert core.devices.ids() == [strip_id]
    assert entry_names(core) == ["Shelf", "Strip", "Strip-Front"]


async def test_a_device_being_added_holds_its_name(
    core: MagicMock, slow_read: PartsRead
) -> None:
    """Against another device and against a virtual: the add that came
    first gets the name."""
    adding = start_adding(core)
    await slow_read.started.wait()
    with refused_with(Conflict, "device_name_taken"):
        await core.devices.add_new_device("dummy", {"name": "strip", "pixel_count": 5})
    with refused_with(Conflict, "device_name_taken"):
        core.virtuals.add(VirtualConfig(name="STRIP"))
    assert core.devices.first_free_name("Strip") == "Strip (2)"

    slow_read.released.set()
    await adding
    assert list(core.devices.names().values()) == ["Strip"]


async def test_a_device_being_added_holds_its_address(core: MagicMock) -> None:
    """The one its host name resolved to. Its own lookup, while it is set up,
    has no answer yet."""
    lookup = asyncio.Event()

    async def wait_in_the_first_add(_device: WLEDDevice) -> None:
        if not lookup.is_set():
            lookup.set()
            await asyncio.Event().wait()

    address = IPv4Address("192.0.2.7")
    with (
        patch("ledfx.devices.context.look_up", AsyncMock(return_value=address)),
        patch.object(WLED, "get_config", AsyncMock(return_value=wled_info(30))),
        patch.object(WLEDDevice, "async_initialize", wait_in_the_first_add),
    ):
        adding = asyncio.create_task(
            core.devices.add_new_device("wled", {"ip_address": "strip.example"})
        )
        await lookup.wait()
        with refused_with(AddressInUse, "wled_added_already"):
            await core.devices.add_new_device("wled", {"ip_address": "192.0.2.7"})
        adding.cancel()
        with pytest.raises(asyncio.CancelledError):
            await adding


async def test_a_device_being_added_holds_the_address_it_looked_up(
    core: MagicMock,
) -> None:
    """Its own lookup, while it is set up, may give another address than
    the add's did."""
    looked_up = asyncio.Event()

    async def look_up_and_wait(device: WLEDDevice) -> None:
        if not looked_up.is_set():
            await device.resolve_address()
            looked_up.set()
            await asyncio.Event().wait()

    addresses = iter([IPv4Address("192.0.2.7"), IPv4Address("192.0.2.8")])

    async def answer_with_the_next(host: str) -> IPv4Address:
        return next(addresses, IPv4Address("192.0.2.8"))

    with (
        patch("ledfx.devices.context.look_up", answer_with_the_next),
        patch.object(WLED, "get_config", AsyncMock(return_value=wled_info(30))),
        patch.object(WLEDDevice, "async_initialize", look_up_and_wait),
    ):
        adding = asyncio.create_task(
            core.devices.add_new_device("wled", {"ip_address": "strip.example"})
        )
        await looked_up.wait()
        with refused_with(AddressInUse, "wled_added_already"):
            await core.devices.add_new_device("wled", {"ip_address": "192.0.2.8"})
        adding.cancel()
        with pytest.raises(asyncio.CancelledError):
            await adding


async def test_two_devices_added_at_once_get_different_ids(
    core: MagicMock, slow_read: PartsRead
) -> None:
    """The id of one that is still being added is taken."""
    with ids_from(ListedIdSource([1, 1, 2])):
        adding = start_adding(core)
        await slow_read.started.wait()
        second = asyncio.create_task(
            core.devices.add_new_device("dummy", {"name": "Lamp", "pixel_count": 5})
        )
        await asyncio.sleep(0)  # until it reads its parts
    slow_read.released.set()
    await asyncio.gather(adding, second)
    assert core.devices.ids() == [
        id_from_number(IdKind.DEVICE, 1),
        id_from_number(IdKind.DEVICE, 2),
    ]


async def test_a_device_is_announced_once_it_has_its_virtuals(
    core: MagicMock, slow_read: PartsRead
) -> None:
    virtuals_when_announced: list[str] = []

    def event_fired(event: Event) -> None:
        if isinstance(event, DeviceCreatedEvent):
            virtuals_when_announced.extend(entry_names(core))

    core.events.fire_event.side_effect = event_fired
    slow_read.released.set()
    await core.devices.add_new_device("dummy", dict(STRIP))
    assert virtuals_when_announced == ["Shelf", "Strip", "Strip-Front"]


async def test_an_add_that_waits_when_ledfx_stops_adds_nothing(
    core: MagicMock, slow_read: PartsRead, tmp_path: Path
) -> None:
    """Its device is shut down with the others, and not registered or stored
    if the wait ends before the stop cancels the add."""
    with patch.object(DummyDevice, "async_shutdown", AsyncMock()) as shutdown:
        adding = start_adding(core)
        await slow_read.started.wait()
        core.stopping = True  # the first thing LedFxCore.async_stop does
        await core.devices.async_shutdown_devices()
        shutdown.assert_awaited_once()
        slow_read.released.set()
        with refused_with(BadValue, "ledfx_is_stopping"):
            await adding
    assert_nothing_was_added(core)
    assert not (tmp_path / "config.json").exists()


def wled_info(led_count: int) -> dict[str, object]:
    """What a WLED called "Firmware name" answers to json/info."""
    return {
        "name": "Firmware name",
        "mac": "aabbccddeeff",
        "vid": 2409250,
        "leds": {"count": led_count, "rgbw": False},
    }


@pytest.mark.parametrize(
    ("posted_name", "stored_name"),
    [("Shelf light", "Shelf light"), (None, "Firmware name")],
)
async def test_a_wled_is_stored_with_the_name_it_was_added_under(
    core: MagicMock, posted_name: str | None, stored_name: str
) -> None:
    config: dict[str, object] = {"ip_address": "192.0.2.7"}
    if posted_name is not None:
        config["name"] = posted_name
    with patch.object(WLED, "get_config", AsyncMock(return_value=wled_info(30))):
        device = await core.devices.add_new_device("wled", config)
    (entry,) = core.config.devices
    assert (device.name, entry.config["name"]) == (stored_name, stored_name)


@pytest.mark.parametrize("listener_runs_before_it_is_stored", [True, False])
async def test_a_size_reported_while_a_device_is_added(
    tmp_path: Path,
    slow_read_of_a_wled: PartsRead,
    listener_runs_before_it_is_stored: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The WLED says 30 LEDs at first and 40 to its probe. The event for that
    names a device that isn't there yet: its listener lets it pass, and the
    device's virtual is made with the size it has by then."""
    core = fake_ledfx()
    core.loop = asyncio.get_running_loop()
    core.events = Events(core)
    install_virtuals(core)
    core.config_store = ConfigStore(str(tmp_path), core.config)
    real_devices(core)
    answers = AsyncMock(side_effect=[wled_info(30), wled_info(40)])
    if not listener_runs_before_it_is_stored:
        slow_read_of_a_wled.released.set()
    with patch.object(WLED, "get_config", answers):
        adding = asyncio.create_task(
            core.devices.add_new_device("wled", {"ip_address": "192.0.2.7"})
        )
        await slow_read_of_a_wled.started.wait()
        await asyncio.sleep(TIME_TO_REPORT_S)
        slow_read_of_a_wled.released.set()
        device = await adding
    await asyncio.sleep(TIME_TO_REPORT_S)
    assert core.virtuals.own_virtual(device.id).segments == [[device.id, 0, 39, False]]
    assert [entry.config["pixel_count"] for entry in core.config.devices] == [40]
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    stop_virtuals(core)


async def test_an_add_does_not_go_into_another_config(
    core: MagicMock, slow_read: PartsRead
) -> None:
    """A reset or an import replaces the whole config, and LedFx restarts. A
    device that was being added belongs to the config from before."""
    adding = start_adding(core)
    await slow_read.started.wait()
    assert await core.config_store.replace(LedFxConfig())
    slow_read.released.set()
    with refused_with(BadValue, "ledfx_is_restarting"):
        await adding
    assert core.devices.ids() == []
    core.config = core.config_store.data
    assert (core.config.devices, core.config.virtuals) == ([], [])


@pytest.mark.parametrize("written", [True, False])
async def test_an_add_that_starts_while_the_config_is_replaced(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, written: bool
) -> None:
    """The new config is in place before it is written, and LedFx stops only
    after that. When it can't be written, LedFx goes on with the old one."""
    store = core.config_store
    old_config = store.data
    result = asyncio.get_running_loop().create_future()

    async def slow_write() -> bool:
        return await result

    monkeypatch.setattr(store, "flush", slow_write)
    replacing = asyncio.create_task(store.replace(LedFxConfig()))
    await asyncio.sleep(0)
    core.config = store.data
    assert core.config is not old_config
    with refused_with(BadValue, "ledfx_is_restarting"):
        await core.devices.add_new_device("dummy", dict(STRIP))

    result.set_result(written)
    assert await replacing is written
    core.config = store.data
    if written:
        with refused_with(BadValue, "ledfx_is_restarting"):
            await core.devices.add_new_device("dummy", dict(STRIP))
        assert (core.config.devices, core.config.virtuals) == ([], [])
    else:
        assert core.config is old_config
        await core.devices.add_new_device("dummy", dict(STRIP))
        assert entry_names(core) == ["Shelf", "Strip"]


async def test_an_add_stays_out_when_a_second_import_fails(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx still restarts with the first one."""
    store = core.config_store
    assert await store.replace(LedFxConfig())
    monkeypatch.setattr(store, "flush", AsyncMock(return_value=False))
    assert not await store.replace(LedFxConfig())
    core.config = store.data
    with refused_with(BadValue, "ledfx_is_restarting"):
        await core.devices.add_new_device("dummy", dict(STRIP))


@pytest.mark.parametrize(
    ("matrix", "rows"),
    [
        ({"w": 16, "h": 4}, 4),
        ({"w": 16, "h": 0}, 1),
        ({"h": 4}, 1),
        ({"w": 16, "h": "4"}, 1),
        (None, 1),
    ],
)
async def test_a_wled_matrix_gets_its_rows(
    core: MagicMock, matrix: object, rows: int
) -> None:
    """One that can't be counts as none, as it does for matrix_shape."""
    leds = {"count": 64, "rgbw": False, "matrix": matrix}
    info = {**wled_info(64), "leds": leds}
    with patch.object(WLED, "get_config", AsyncMock(return_value=info)):
        device = await core.devices.add_new_device("wled", {"ip_address": "192.0.2.7"})
    assert core.virtuals.own_virtual(device.id).config.rows == rows
    assert (device.matrix_shape is None) == (rows == 1)


async def test_a_wled_matrix_gets_its_rows_when_its_second_answer_fails(
    core: MagicMock,
) -> None:
    leds = {"count": 64, "rgbw": False, "matrix": {"w": 16, "h": 4}}
    info = {**wled_info(64), "leds": leds}
    answers = AsyncMock(side_effect=[info, WLEDNoAnswer("gone")])
    with patch.object(WLED, "get_config", answers):
        device = await core.devices.add_new_device("wled", {"ip_address": "192.0.2.7"})
    assert device.matrix_shape is None
    assert core.virtuals.own_virtual(device.id).config.rows == 4


async def test_a_new_matrix_gets_its_rows_from_the_device(core: MagicMock) -> None:
    """As a LIFX or Twinkly matrix does, which has no setting for them."""
    with patch.object(Device, "matrix_shape", MatrixShape(rows=4, columns=10)):
        device = await core.devices.add_new_device("dummy", dict(STRIP))
    assert core.virtuals.own_virtual(device.id).config.rows == 4


async def test_a_new_light_gets_the_rows_in_its_settings(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    midi_ports(monkeypatch, [])
    config: dict[str, object] = {"name": "Pads", "pixel_count": 81, "rows": 9}
    device = await core.devices.add_new_device("launchpad", config)
    assert isinstance(device, LaunchpadDevice)
    assert core.virtuals.own_virtual(device.id).config.rows == 9
