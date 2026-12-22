"""A device without its own virtual has no card in the UI and can't be
removed there. LedFx gives it one when it loads its config."""

import asyncio
import json
import logging
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import IO
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from ledfx.configuration.fields import DeviceIdStr
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.store import QUARANTINE_FILE_NAME, ConfigStore
from ledfx.core import LedFxCore
from ledfx.devices.dummy import DummyDevice
from ledfx.devices.hue import HueDevice
from ledfx.devices.wled import WLEDDevice
from ledfx.events import Events
from ledfx.ids import IdKind, is_id
from ledfx.log_queue import LogQueue
from ledfx.utils import WLED
from ledfx.virtuals import Virtual
from tests.test_utilities.device_core import real_devices
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import install_virtuals, stop_virtuals

STRIP = {"id": "strip", "type": "dummy", "config": {"name": "Strip", "pixel_count": 10}}
LAMP = {"id": "lamp", "type": "dummy", "config": {"name": "Lamp", "pixel_count": 5}}


def own_virtual_entry(device_id: str, name: str, last_pixel: int) -> dict[str, object]:
    return {
        "id": device_id,
        "config": {"name": name},
        "segments": [[device_id, 0, last_pixel, False]],
        "is_device": device_id,
    }


LAMPS_OWN = own_virtual_entry("lamp", "Lamp", 4)


def write_config(config_dir: Path, config: Mapping[str, object]) -> None:
    (config_dir / "config.json").write_text(
        json.dumps({"schema_version": CURRENT_SCHEMA_VERSION, **config})
    )


class Starts:
    """Starts LedFx's devices and virtuals from the config.json in a folder,
    as often as a test asks for."""

    def __init__(self, config_dir: Path) -> None:
        self.config_dir = config_dir
        self._cores: list[MagicMock] = []

    def start(
        self,
        *,
        safe_mode: bool = False,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> MagicMock:
        """The started core. Without a loop, no event reaches a listener."""
        core = fake_ledfx()
        if loop is not None:
            core.loop = loop
        core.events = Events(core)
        install_virtuals(core)
        core.config_store = ConfigStore.load(str(self.config_dir))
        core.config = core.config_store.data
        if safe_mode:
            core.config_store.error = "config.json could not be backed up"
        real_devices(core).create_from_config(core.config.devices)
        core.virtuals.create_from_config(core.config.virtuals)
        core.virtuals.add_missing_own_virtuals()
        self._cores.append(core)
        return core

    def stop_all(self) -> None:
        for core in self._cores:
            stop_virtuals(core)


@pytest.fixture
def starts(tmp_path: Path) -> Iterator[Starts]:
    starts = Starts(tmp_path)
    yield starts
    starts.stop_all()


def own_virtual(core: MagicMock, device_id: str) -> Virtual:
    virtual = core.virtuals.own_virtual(device_id)
    assert isinstance(virtual, Virtual)
    return virtual


def stored_virtual_ids(config_dir: Path) -> list[str]:
    stored = json.loads((config_dir / "config.json").read_text())
    return [entry["id"] for entry in stored["virtuals"]]


def test_a_device_without_its_own_virtual_gets_one(
    starts: Starts, caplog: pytest.LogCaptureFixture
) -> None:
    """Logged once for the device, and nothing for one that has its own."""
    write_config(starts.config_dir, {"devices": [STRIP, LAMP], "virtuals": [LAMPS_OWN]})
    with caplog.at_level(logging.INFO, logger="ledfx.virtuals"):
        core = starts.start()
    virtual = own_virtual(core, "strip")
    assert (virtual.name, virtual.segments) == ("Strip", [["strip", 0, 9, False]])
    assert virtual.active_effect is None
    assert is_id(IdKind.VIRTUAL, virtual.id)
    assert list(core.virtuals) == ["lamp", virtual.id]
    assert [
        record.getMessage()
        for record in caplog.records
        if "virtual for device" in record.getMessage()
    ] == ["Creating a virtual for device Strip (strip)"]
    assert "Creating a virtual for device Lamp" not in caplog.text


def test_a_new_own_virtual_is_streamed_to_by_a_running_virtual(
    starts: Starts,
) -> None:
    span = {
        "id": "span",
        "config": {"name": "Span"},
        "segments": [["strip", 0, 9, False]],
        "active": True,
        "effect": {"type": "single_color", "config": {"color": "#ff0000"}},
    }
    write_config(starts.config_dir, {"devices": [STRIP], "virtuals": [span]})
    core = starts.start()
    assert core.virtuals.get("span").active
    assert own_virtual(core, "strip").streaming


def test_a_long_device_name_gives_an_id_that_can_be_addressed(
    starts: Starts,
) -> None:
    long_name = "Strip " + "x" * 200
    device = {**STRIP, "config": {**STRIP["config"], "name": long_name}}
    write_config(starts.config_dir, {"devices": [device], "virtuals": []})
    core = starts.start()
    virtual = own_virtual(core, "strip")
    assert virtual.name == long_name
    assert is_id(IdKind.VIRTUAL, virtual.id)


def test_a_second_start_adds_nothing(starts: Starts) -> None:
    write_config(starts.config_dir, {"devices": [STRIP]})
    virtual = own_virtual(starts.start(), "strip")
    assert stored_virtual_ids(starts.config_dir) == [virtual.id]
    assert list(starts.start().virtuals) == [virtual.id]
    assert stored_virtual_ids(starts.config_dir) == [virtual.id]


def test_nothing_is_saved_in_safe_mode(starts: Starts) -> None:
    write_config(starts.config_dir, {"devices": [STRIP]})
    before = (starts.config_dir / "config.json").read_text()
    core = starts.start(safe_mode=True)
    assert own_virtual(core, "strip").name == "Strip"
    assert (starts.config_dir / "config.json").read_text() == before


def test_a_name_another_virtual_has_is_numbered(starts: Starts) -> None:
    users = {"id": "strip", "config": {"name": "strip "}}
    write_config(starts.config_dir, {"devices": [STRIP], "virtuals": [users]})
    assert own_virtual(starts.start(), "strip").name == "Strip (2)"


def test_a_quarantined_own_virtual_is_not_replaced(
    starts: Starts, caplog: pytest.LogCaptureFixture
) -> None:
    """A second one would stand in the way of putting the first back. The
    quarantine file still tells at the next start."""
    damaged = {**own_virtual_entry("strip", "Strip", 9), "config": dict[str, object]()}
    write_config(starts.config_dir, {"devices": [STRIP], "virtuals": [damaged]})
    for _start in range(2):
        caplog.clear()
        assert list(starts.start().virtuals) == []
        assert "Strip" in caplog.text and QUARANTINE_FILE_NAME in caplog.text

    repaired = own_virtual_entry("strip", "Strip", 9)
    write_config(starts.config_dir, {"devices": [STRIP], "virtuals": [repaired]})
    assert list(starts.start().virtuals) == ["strip"]


def test_a_quarantine_file_that_cannot_be_read_adds_nothing(starts: Starts) -> None:
    """LedFx can't tell then whether the device's virtual is in it."""
    write_config(starts.config_dir, {"devices": [STRIP]})
    (starts.config_dir / QUARANTINE_FILE_NAME).mkdir()
    assert list(starts.start().virtuals) == []


def test_a_quarantine_file_with_a_byte_order_mark_is_read(starts: Starts) -> None:
    """Windows's Notepad can put one at the start of a file."""
    write_config(starts.config_dir, {"devices": [STRIP]})
    record = {"path": "virtuals.0", "value": own_virtual_entry("strip", "Strip", 9)}
    quarantine = starts.config_dir / QUARANTINE_FILE_NAME
    quarantine.write_text(json.dumps(record), encoding="utf-8-sig")
    assert list(starts.start().virtuals) == []


def test_a_dropped_virtual_that_was_not_recorded_is_not_replaced(
    starts: Starts, caplog: pytest.LogCaptureFixture
) -> None:
    """The disk is full, say. Nothing tells then whose virtual it was."""
    damaged = {**own_virtual_entry("strip", "Strip", 9), "config": dict[str, object]()}
    write_config(starts.config_dir, {"devices": [STRIP], "virtuals": [damaged]})

    def open_when_the_disk_is_full(
        path: str,
        mode: str = "r",
        *,
        encoding: str | None = None,
        errors: str | None = None,
    ) -> IO[str]:
        if mode == "a":
            raise OSError("disk full")
        return open(path, mode, encoding=encoding, errors=errors)

    with patch(
        "ledfx.configuration.store.open", open_when_the_disk_is_full, create=True
    ):
        core = starts.start()
    assert list(core.virtuals) == []
    assert "Devices without a virtual get none" in caplog.text


def test_other_quarantine_records_do_not_matter(starts: Starts) -> None:
    """Nor does a line that the user's editor damaged."""
    write_config(starts.config_dir, {"devices": [STRIP]})
    (starts.config_dir / QUARANTINE_FILE_NAME).write_bytes(
        b"not json\n"
        b"\xff not even text\n"
        b'{"path": "devices.0", "value": {"id": "strip"}}\n'
        b'{"path": "integrations.0", "value": {"is_device": "strip"}}\n'
        b'{"path": "virtuals.0.config.rows", "value": -1}\n'
    )
    assert own_virtual(starts.start(), "strip").name == "Strip"


def test_a_device_that_fails_does_not_stop_the_next(
    starts: Starts, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_config(starts.config_dir, {"devices": [STRIP, LAMP]})
    update_segments = Virtual.update_segments

    def refuse_the_strip(virtual: Virtual, segments: list[list[object]]) -> None:
        if virtual.is_device == "strip":
            raise ValueError("refused")
        update_segments(virtual, segments)

    monkeypatch.setattr(Virtual, "update_segments", refuse_the_strip)
    core = starts.start()
    assert [virtual.name for virtual in core.virtuals.values()] == ["Lamp"]
    assert "Strip" in caplog.text


async def test_a_wled_not_reached_yet_is_fitted_when_it_answers(
    starts: Starts,
) -> None:
    """Its virtual has one pixel until the device says how many LEDs it
    has."""
    wled = {
        "id": "shelf",
        "type": "wled",
        "config": {"name": "Shelf", "ip_address": "192.0.2.5"},
    }
    write_config(starts.config_dir, {"devices": [wled]})
    core = starts.start(loop=asyncio.get_running_loop())
    virtual = own_virtual(core, "shelf")
    assert virtual.segments == [["shelf", 0, 0, False]]

    device = core.devices.get("shelf")
    assert isinstance(device, WLEDDevice)
    answer = {"leds": {"count": 30, "rgbw": False}}
    with patch.object(WLED, "get_config", AsyncMock(return_value=answer)):
        await device.async_initialize()
    await asyncio.sleep(0)
    assert virtual.segments == [["shelf", 0, 29, False]]


HUE = {
    "id": "hue",
    "type": "hue",
    "config": {"name": "Hue", "ip_address": "127.0.0.1", "group_name": "Zone"},
}


@pytest.mark.parametrize("pixel_count", [{}, {"pixel_count": None}])
def test_a_hue_whose_zone_was_never_found_gets_one_with_one_pixel(
    starts: Starts, pixel_count: dict[str, object]
) -> None:
    """LedFx stores no such Hue, but an edited or imported config can hold one.
    It has no pixel_count, and that ended the start."""
    device = {**HUE, "config": {**HUE["config"], **pixel_count}}
    write_config(starts.config_dir, {"devices": [device]})
    core = starts.start()
    virtual = own_virtual(core, "hue")
    assert virtual.segments == [["hue", 0, 0, False]]

    # The zone is found, and has four channels.
    core.devices.get("hue")._set_config_values(pixel_count=4)
    core.virtuals.fit_to_device(DeviceIdStr("hue"))
    assert virtual.segments == [["hue", 0, 3, False]]


def test_a_virtual_on_a_hue_whose_zone_was_never_found_loads(starts: Starts) -> None:
    own = {
        "id": "hue",
        "is_device": "hue",
        "config": {"name": "Hue"},
        "segments": [["hue", 0, 3, False]],
        "active": True,
        "effect": {"type": "single_color", "config": {"color": "#ff0000"}},
    }
    write_config(starts.config_dir, {"devices": [HUE], "virtuals": [own]})
    core = starts.start()
    assert own_virtual(core, "hue").segments == [["hue", 0, 0, False]]


class VirtualsAreLoaded(Exception):
    """Ends a core's start before it loads integrations and opens its port."""


@pytest.fixture
def start_core(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[[Mapping[str, object]], LedFxCore]]:
    """Starts a real core from a config, up to where its virtuals are loaded."""
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    integrations = MagicMock()
    integrations.create_from_config.side_effect = VirtualsAreLoaded
    monkeypatch.setattr(
        "ledfx.core.IntegrationManager", MagicMock(return_value=integrations)
    )
    for name in (
        "HttpServer",
        "init_image_cache",
        "SMTCNowPlayingProvider",
        "MPRISNowPlayingProvider",
        "ZeroConfRunner",
        # The sources are shared by every test.
        "register_enum_source",
    ):
        monkeypatch.setattr(f"ledfx.core.{name}", MagicMock())
    cores: list[LedFxCore] = []

    def start(config: Mapping[str, object]) -> LedFxCore:
        write_config(tmp_path, config)
        core = LedFxCore(str(tmp_path), offline_mode=True)
        cores.append(core)
        with pytest.raises(VirtualsAreLoaded):
            core.loop.run_until_complete(core.async_start())
        return core

    yield start
    for core in cores:
        core.thread_executor.shutdown()
        core.loop.close()
    asyncio.set_event_loop(None)


def test_a_starting_core_does_it(
    start_core: Callable[[Mapping[str, object]], LedFxCore],
) -> None:
    core = start_core({"devices": [STRIP]})
    assert [virtual.name for virtual in core.virtuals.values()] == ["Strip"]


@pytest.mark.parametrize(
    ("segments", "segments_now"),
    [
        pytest.param([[0, 9, False]], [[0, 14, False]], id="whole"),
        pytest.param([[0, 9, True]], [[0, 14, True]], id="whole, reversed"),
        pytest.param([[0, 7, False]], [[0, 7, False]], id="a part"),
        pytest.param(
            [[0, 4, False], [5, 9, True]], [[0, 4, False], [5, 9, True]], id="in parts"
        ),
    ],
)
def test_a_device_that_finds_more_pixels_at_the_start(
    start_core: Callable[[Mapping[str, object]], LedFxCore],
    monkeypatch: pytest.MonkeyPatch,
    segments: list[list[object]],
    segments_now: list[list[object]],
) -> None:
    """Its own virtual spans them all, if it spanned all it had. One that the
    user laid out otherwise, and one that is not its own, stay as they are."""

    async def find_more_pixels(device: DummyDevice) -> None:
        device._set_config_values(pixel_count=15)

    monkeypatch.setattr(
        DummyDevice, "async_initialize", find_more_pixels, raising=False
    )
    saved: list[object] = []

    def note_what_is_saved(store: ConfigStore) -> None:
        saved.append(store.data.virtuals[0].segments)

    monkeypatch.setattr(ConfigStore, "request_save", note_what_is_saved)
    own = own_virtual_entry("strip", "Strip", 9)
    own["segments"] = [["strip", *segment] for segment in segments]
    other = own_virtual_entry("strip", "Other", 9) | {"id": "other", "is_device": False}
    core = start_core({"devices": [STRIP], "virtuals": [own, other]})
    assert {virtual.name: virtual.segments for virtual in core.virtuals.values()} == {
        "Strip": [["strip", *segment] for segment in segments_now],
        "Other": [["strip", 0, 9, False]],
    }
    assert saved[-1] == [["strip", *segment] for segment in segments_now]


def test_a_device_that_corrects_its_pixels_as_it_is_created(
    start_core: Callable[[Mapping[str, object]], LedFxCore],
) -> None:
    """Twinkly Squares have 64 for each panel, whatever config.json says."""
    config = {"name": "Squares", "ip_address": "127.0.0.1", "panel_count": 2}
    squares = {
        "id": "squares",
        "type": "twinkly_squares",
        "config": {**config, "pixel_count": 64},
    }
    own = own_virtual_entry("squares", "Squares", 63)
    core = start_core({"devices": [squares], "virtuals": [own]})
    (virtual,) = core.virtuals.values()
    assert virtual.segments == [["squares", 0, 127, False]]


def test_a_device_that_was_never_reached_until_now(
    start_core: Callable[[Mapping[str, object]], LedFxCore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It has no count in config.json, and its virtual has one pixel."""

    async def find_the_lights(device: HueDevice) -> None:
        device._set_config_values(pixel_count=7)

    monkeypatch.setattr(HueDevice, "async_initialize", find_the_lights)
    own = own_virtual_entry("hue", "Hue", 0)
    core = start_core({"devices": [HUE], "virtuals": [own]})
    (virtual,) = core.virtuals.values()
    assert virtual.segments == [["hue", 0, 6, False]]


def test_the_virtual_of_a_device_that_cannot_be_created_is_left_alone(
    start_core: Callable[[Mapping[str, object]], LedFxCore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(device: DummyDevice, *_args: object) -> None:
        raise ValueError("no such thing")

    monkeypatch.setattr(DummyDevice, "__init__", fail)
    own = own_virtual_entry("strip", "Strip", 9)
    core = start_core({"devices": [STRIP], "virtuals": [own]})
    assert core.devices.get("strip") is None
    assert [virtual.segments for virtual in core.virtuals.values()] == [
        [["strip", 0, 9, False]]
    ]
