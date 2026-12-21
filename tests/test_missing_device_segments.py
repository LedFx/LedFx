"""A segment on a device that LedFx doesn't have: deleted from config.json by
hand, or not loaded (an unregistered type, an unusable config). The virtual
keeps it, as pixels that light nothing, and its other segments work."""

import asyncio
from collections.abc import Iterator
from typing import Literal
from unittest.mock import MagicMock

import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer

from ledfx.api.devices import DevicesEndpoint
from ledfx.api.virtual import VirtualEndpoint
from ledfx.configuration.fields import DeviceIdStr, VirtualIdStr
from ledfx.configuration.models import (
    DeviceEntry,
    Highlight,
    Scene,
    Segment,
    VirtualConfig,
)
from ledfx.devices import Device
from ledfx.effects import DummyEffect
from ledfx.effects.oneshots.oneshot import Flash
from ledfx.errors import Conflict, Invalid
from ledfx.events import Event
from ledfx.scenes import SceneManager
from ledfx.virtuals import Virtual, VirtualChanges, VirtualManager
from tests.test_api_validation_responses import _devices
from tests.test_gap_segments import add_device
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import (
    add_virtual,
    cfg,
    deliver_events,
    install_virtuals,
    no_render,
    stop_virtuals,
)
from tests.v1_golden.harness import build_app

ROOM = VirtualIdStr("room")
# "lamp" is the device that is missing.
ROOM_SEGMENTS: list[list[object]] = [
    ["strip", 0, 4, False],
    ["lamp", 0, 9, False],
    ["strip", 5, 9, True],
]
RAINBOW: dict[str, object] = {"type": "rainbow", "config": {}}


def core_with_devices(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """The devices "strip" (50 px) and "desk" (20 px)."""
    monkeypatch.setattr(Virtual, "thread_function", no_render)
    core = install_virtuals(fake_ledfx())
    _devices(core)._objects = {}
    add_device(core, "strip", {"pixel_count": 50})
    add_device(core, "desk", {"pixel_count": 20})
    yield core
    stop_virtuals(core)


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from core_with_devices(monkeypatch)


def load_room(
    ledfx: MagicMock, segments: list[list[object]] = ROOM_SEGMENTS
) -> Virtual:
    """The virtual "room", loaded from config.json with a running effect."""
    return add_virtual(ledfx, ROOM, "Room", segments, effect=RAINBOW)


def running(virtual: Virtual) -> str | None:
    effect = virtual.active_effect
    return effect.type if effect else None


def lit_by(virtual: Virtual) -> list[float]:
    """Flush a frame in which each pixel has its index + 1 as its colour, and
    return what the strip's first 10 pixels show."""
    colours = np.arange(1.0, virtual.pixel_count + 1)
    virtual.flush(np.repeat(colours[:, np.newaxis], 3, axis=1))
    return list(virtual._ledfx.devices.get("strip").assemble_frame()[:10, 0])


def test_the_other_segments_and_the_effect_start(ledfx: MagicMock) -> None:
    room = load_room(ledfx)
    assert room.segments == ROOM_SEGMENTS
    assert room.active is True
    assert running(room) == "rainbow"
    # Nothing is lost from config.json.
    assert room.entry is not None
    assert room.entry.segments == ROOM_SEGMENTS


@pytest.mark.parametrize("complex_segments", [False, True])
def test_the_other_segments_keep_their_place(
    ledfx: MagicMock, complex_segments: bool
) -> None:
    """The missing device's pixels are drawn and go nowhere, as a gap's."""
    room = load_room(ledfx)
    config = VirtualConfig(name="Room", complex_segments=complex_segments)
    ledfx.virtuals.set_config(ROOM, config)
    assert room.pixel_count == 20
    assert lit_by(room) == [1, 2, 3, 4, 5, 20, 19, 18, 17, 16]


def test_a_device_that_did_not_load_is_missing_too(ledfx: MagicMock) -> None:
    stored = DeviceEntry(id=DeviceIdStr("lamp"), type="no-such-type", config={})
    ledfx.config.devices.append(stored)
    ledfx.devices.create_from_config([stored])
    assert ledfx.devices.get("lamp") is None
    assert load_room(ledfx).active is True
    assert ledfx.config.devices == [stored]


def test_a_virtual_on_missing_devices_only_stays_off(ledfx: MagicMock) -> None:
    segments: list[list[object]] = [["lamp", 0, 9, False]]
    room = load_room(ledfx, segments)
    assert room.segments == segments
    assert room.active is False
    assert room.active_effect is None or isinstance(room.active_effect, DummyEffect)
    with pytest.raises(Conflict):
        ledfx.virtuals.set_effect(ROOM, "rainbow", None)
    assert room.active is False


def test_its_range_is_never_changed(ledfx: MagicMock) -> None:
    """Nobody knows how many pixels the device has, so a load, an update and
    a resize of another device keep the range as it is, for config.json too."""
    lamp: list[object] = ["lamp", 4000, 4999, True]
    room = load_room(ledfx, [["strip", 0, 49, False], lamp])
    ledfx.virtuals.set_segments(
        ROOM, [Segment("strip", 0, 40, False), Segment("lamp", 4000, 4999, True)]
    )
    strip = ledfx.devices.get("strip")
    strip.update_config({"pixel_count": 30})
    ledfx.virtuals.fit_to_device(DeviceIdStr("strip"))
    assert room.entry is not None
    assert room.entry.segments == [["strip", 0, 29, False], lamp]
    assert room.active is True


@pytest.mark.parametrize("complex_segments", [False, True])
@pytest.mark.parametrize("calibration", [False, True])
@pytest.mark.parametrize("mapping", ["span", "copy"])
def test_a_matrix_with_one_renders(
    ledfx: MagicMock,
    mapping: Literal["span", "copy"],
    calibration: bool,
    complex_segments: bool,
) -> None:
    """Rows, both mappings, calibration, a flash and an effect that blends in:
    each goes over the segments or the devices of the virtual."""
    room = load_room(ledfx)
    config = VirtualConfig(
        name="Room", mapping=mapping, rows=4, complex_segments=complex_segments
    )
    ledfx.virtuals.set_config(ROOM, config)
    ledfx.virtuals.set_calibration(ROOM, calibration)
    room.add_oneshot(Flash([255, 0, 0], 0, 1000, 0, 1))
    ledfx.virtuals.set_effect(ROOM, "plasma2d", cfg({}))
    room.flush(room.assemble_frame())
    assert room.pixel_count == (20 if mapping == "span" else 10)
    assert ledfx.devices.get("strip").assemble_frame().shape == (50, 3)


def test_highlighting_it_is_refused(ledfx: MagicMock) -> None:
    load_room(ledfx)
    ledfx.virtuals.set_calibration(ROOM, True)
    with pytest.raises(Invalid) as refused:
        ledfx.virtuals.set_highlight(ROOM, Highlight("lamp", 0, 9, False))
    assert refused.value.loc == ("body", "device_id")


def test_a_scene_and_its_preset_start(ledfx: MagicMock) -> None:
    room = load_room(ledfx)
    ledfx.scenes = SceneManager(ledfx)
    ledfx.config.scenes["evening"] = Scene.model_validate(
        {
            "name": "Evening",
            "virtuals": {"room": {"type": "plasma2d", "config": {}}},
        }
    )
    ledfx.config.scenes["party"] = Scene.model_validate(
        {"name": "Party", "virtuals": {"room": {"type": "rainbow", "preset": "reset"}}}
    )
    assert ledfx.scenes.activate("evening", strict=True) is True
    assert running(room) == "plasma2d"
    assert ledfx.scenes.activate("party", strict=True) is True
    assert running(room) == "rainbow"
    assert room.segments == ROOM_SEGMENTS


async def test_v1_shows_it_keeps_it_and_refuses_a_new_one(ledfx: MagicMock) -> None:
    load_room(ledfx)
    app = build_app(ledfx, [VirtualEndpoint, DevicesEndpoint])
    new = {"segments": [["strip", 0, 4, False], ["other", 0, 9, False]]}
    async with TestClient(TestServer(app)) as client:
        kept = await client.post(
            "/api/virtuals/room", json={"segments": ROOM_SEGMENTS[:2]}
        )
        assert (await kept.json())["segments"] == ROOM_SEGMENTS[:2]
        refused = await client.post("/api/virtuals/room", json=new)
        assert "Invalid device id: other" in await refused.text()
        shown = (await (await client.get("/api/virtuals/room")).json())["room"]
        assert shown["segments"] == ROOM_SEGMENTS[:2]
        assert shown["pixel_count"] == 15
        listed = (await (await client.get("/api/devices")).json())["devices"]
        assert listed["strip"]["active_virtuals"] == ["room"]
        assert "lamp" not in listed


def test_an_update_may_keep_it(ledfx: MagicMock) -> None:
    """Unchanged, wherever it is in the list."""
    room = load_room(ledfx)
    ledfx.virtuals.set_segments(
        ROOM, [Segment("lamp", 0, 9, False), Segment("strip", 0, 4, False)]
    )
    assert room.segments == [["lamp", 0, 9, False], ["strip", 0, 4, False]]
    ledfx.virtuals.set_segments(ROOM, [Segment("strip", 0, 4, False)])
    assert room.segments == [["strip", 0, 4, False]]


def test_an_update_may_not_repeat_it(ledfx: MagicMock) -> None:
    room = load_room(ledfx)
    lamp = Segment("lamp", 0, 9, False)
    with pytest.raises(Invalid) as refused:
        ledfx.virtuals.set_segments(ROOM, [lamp, Segment("strip", 0, 4, False), lamp])
    assert refused.value.loc == ("body", "segments", 2, "device_id")
    assert room.segments == ROOM_SEGMENTS


@pytest.mark.parametrize(
    "segment",
    [
        Segment("lamp", 0, 8, False),
        Segment("lamp", 0, 9, True),
        Segment("other-lamp", 0, 9, False),
    ],
)
def test_an_update_may_not_change_it_or_add_one(
    ledfx: MagicMock, segment: Segment
) -> None:
    room = load_room(ledfx)
    with pytest.raises(Invalid) as refused:
        ledfx.virtuals.set_segments(ROOM, [Segment("strip", 0, 4, False), segment])
    assert refused.value.loc == ("body", "segments", 1, "device_id")
    assert room.segments == ROOM_SEGMENTS


def test_a_patch_that_fails_gives_it_back(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    room = load_room(ledfx)

    def refuse(*_args: object) -> None:
        raise Conflict("no")

    monkeypatch.setattr(VirtualManager, "_apply_active", refuse)
    changes = VirtualChanges(segments=[Segment("strip", 0, 4, False)], active=True)
    with pytest.raises(Conflict, match="no"):
        ledfx.virtuals.patch(ROOM, changes)
    assert room.segments == ROOM_SEGMENTS


def test_removing_its_last_device_keeps_it(ledfx: MagicMock) -> None:
    """The virtual then lights nothing, like one with only gaps."""
    room = load_room(ledfx, [["lamp", 0, 9, False], ["desk", 0, 9, False]])
    ledfx.virtuals.remove_device(DeviceIdStr("desk"))
    assert room.segments == [["lamp", 0, 9, False]]
    room.flush(room.assemble_frame())


def test_another_device_can_still_be_removed(ledfx: MagicMock) -> None:
    room = load_room(ledfx, [*ROOM_SEGMENTS, ["desk", 0, 9, False]])
    ledfx.virtuals.remove_device(DeviceIdStr("desk"))
    assert room.segments == ROOM_SEGMENTS
    assert room.active is True


def test_the_missing_devices_own_virtual_is_not_streamed_to(
    ledfx: MagicMock,
) -> None:
    lamp: list[list[object]] = [["lamp", 0, 9, False]]
    own = add_virtual(ledfx, "lamp", "Lamp", lamp, is_device="lamp")
    load_room(ledfx)
    assert own.streaming is False


async def add_lamp(ledfx: MagicMock, pixel_count: int) -> Device:
    """Add the missing device again, under the id it had."""
    deliver_events(ledfx)
    ledfx.events.add_listener(
        ledfx.virtuals._on_device_geometry_changed, Event.DEVICE_GEOMETRY_CHANGED
    )
    lamp = await ledfx.devices.add_new_device(
        "dummy", {"name": "lamp", "pixel_count": pixel_count}
    )
    assert lamp.id == "lamp"
    await asyncio.sleep(0)  # the listener that fits the virtuals to it
    return lamp


@pytest.mark.parametrize("complex_segments", [False, True])
@pytest.mark.parametrize(("pixel_count", "lamp_pixels"), [(4, 4), (30, 10)])
async def test_the_device_lights_once_it_is_back(
    ledfx: MagicMock, complex_segments: bool, pixel_count: int, lamp_pixels: int
) -> None:
    """Added again while LedFx runs: the segment is fitted to it, as at a
    start, when it has fewer pixels now."""
    room = load_room(ledfx)
    config = VirtualConfig(name="Room", complex_segments=complex_segments)
    ledfx.virtuals.set_config(ROOM, config)
    lamp = await add_lamp(ledfx, pixel_count)
    assert room.segments[1] == ["lamp", 0, lamp_pixels - 1, False]
    assert room.active is True
    assert lamp.is_active()
    last = room.pixel_count
    assert lit_by(room) == [1, 2, 3, 4, 5, *range(last, last - 5, -1)]
    frame = lamp.assemble_frame()
    assert frame is not None
    assert list(frame[:lamp_pixels, 0]) == list(range(6, 6 + lamp_pixels))
    # The effect still starts, and the lamp's own virtual makes way.
    ledfx.virtuals.set_effect(ROOM, "singleColor", cfg({}))
    assert ledfx.virtuals.own_virtual("lamp").streaming is True


async def test_two_virtuals_do_not_both_draw_on_a_device_that_is_back(
    ledfx: MagicMock,
) -> None:
    """Nothing overlapped while it was missing. The later one makes way, as at
    a shrink; one on other pixels of the lamp keeps running."""
    room = load_room(ledfx)
    desk = add_virtual(
        ledfx,
        "work",
        "Work",
        [["desk", 0, 9, False], ["lamp", 5, 9, False]],
        effect=RAINBOW,
    )
    apart = add_virtual(
        ledfx,
        "apart",
        "Apart",
        [["desk", 10, 19, False], ["lamp", 10, 19, False]],
        effect=RAINBOW,
    )
    assert (room.active, desk.active, apart.active) == (True, True, True)
    lamp = await add_lamp(ledfx, 20)
    assert (room.active, desk.active, apart.active) == (True, False, True)
    assert sorted(lamp.active_virtuals) == ["apart", "room"]


async def test_a_virtual_that_cannot_refit_does_not_undo_the_add(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    room = load_room(ledfx)

    def fail() -> None:
        raise RuntimeError("the effect did not restart")

    monkeypatch.setattr(room, "_reactivate_effect", fail)
    lamp = await add_lamp(ledfx, 4)
    assert ledfx.devices.get("lamp") is lamp
    assert ledfx.virtuals.own_virtual("lamp") is not None
    assert [entry.id for entry in ledfx.config.devices] == ["lamp"]
    assert room.segments == ROOM_SEGMENTS
