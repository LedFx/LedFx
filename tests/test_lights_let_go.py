"""Letting go of the lights: LedFx stops sending, so that something else can light
them, and takes them back later. What runs goes on meanwhile, with its previews."""

import asyncio
import time
from collections.abc import Callable, Coroutine, Iterator, Mapping
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray
from typing_extensions import override

from ledfx.configuration.fields import DeviceIdStr, VirtualIdStr
from ledfx.configuration.models import PatternPart
from ledfx.devices import Device, DeviceManager
from ledfx.errors import Invalid
from ledfx.utils import BaseRegistry
from ledfx.virtuals import Virtual
from tests.test_frame_sender import SerialStrip
from tests.test_utilities.device_context import context_of_core, device_context
from tests.test_utilities.device_output import settle, wait_for_sends
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import (
    add_virtual,
    install_virtuals,
    no_render,
    stop_virtuals,
)

SOLID: Mapping[str, object] = {"type": "single_color", "config": {}}


@BaseRegistry.no_registration
class PacketStrip(SerialStrip):
    """A strip that is sent its frames in flush, as over UDP."""

    SENDS_CAN_WAIT = False


@BaseRegistry.no_registration
class ReturningStrip(PacketStrip):
    """A strip that goes back to its own effect, as a WLED."""

    @property
    @override
    def keeps_last_frame(self) -> bool:
        return False


async def open_strip(kind: type[SerialStrip]) -> SerialStrip:
    config = kind.Config.model_validate({"name": "strip", "pixel_count": 2})
    device = kind(device_context(), config)
    device.activate()
    await settle(device)
    return device


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.005)


def frame(number: float) -> NDArray[np.float64]:
    return np.full((2, 3), float(number))


@pytest.mark.parametrize("kind", [SerialStrip, PacketStrip])
async def test_a_light_goes_black_before_it_is_let_go(kind: type[SerialStrip]) -> None:
    device = await open_strip(kind)
    device.flush(frame(1))
    wait_for_sends(device)

    device.let_go()
    device.flush(frame(2))
    await settle(device)

    assert device.outputs[0].sent() == ["sent 1", "sent 0"]
    assert device.outputs[0].happened[-1] == "closed"
    assert len(device.outputs) == 1
    await device.async_shutdown()


async def test_black_takes_the_place_of_a_lit_frame_that_waits() -> None:
    device = await open_strip(SerialStrip)
    sender = device._frame_sender
    assert sender is not None
    device.gate.clear()
    device.flush(frame(1))
    while sender._waiting is not None:  # until the sender has taken it
        await asyncio.sleep(0.001)
    device.flush(frame(2))

    device.let_go()
    device.gate.set()
    await settle(device)

    assert device.outputs[0].sent() == ["sent 1", "sent 0"]
    await device.async_shutdown()


async def test_letting_go_does_not_wait_for_a_slow_send() -> None:
    device = await open_strip(SerialStrip)
    output = device.outputs[0]
    output.hold()
    device.flush(frame(1))
    output.wait_for("sending 1")
    device.flush(frame(2))

    started = time.perf_counter()
    device.let_go()
    took = time.perf_counter() - started

    output.release()
    await settle(device)
    assert took < 1.0
    assert output.sent() == ["sent 1", "sent 0"]
    assert output.happened[-1] == "closed"
    await device.async_shutdown()


async def test_a_black_frame_that_fails_still_lets_the_light_go(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = await open_strip(PacketStrip)
    monkeypatch.setattr(device, "flush", MagicMock(side_effect=RuntimeError("no")))

    device.let_go()
    await settle(device)

    assert device.outputs[0].happened == ["closed"]
    await device.async_shutdown()


async def test_letting_go_twice_sends_one_black_frame() -> None:
    device = await open_strip(PacketStrip)
    device.let_go()
    device.let_go()
    await settle(device)
    assert device.outputs[0].sent() == ["sent 0"]

    device.take_back()
    await settle(device)
    assert len(device.outputs) == 2
    device.deactivate()
    assert not device.is_active()
    await device.async_shutdown()


async def test_a_light_that_returns_to_its_own_effect_gets_no_black() -> None:
    device = await open_strip(ReturningStrip)
    device.flush(frame(1))

    device.let_go()
    await settle(device)

    assert device.outputs[0].sent() == ["sent 1"]
    assert device.outputs[0].happened[-1] == "closed"
    await device.async_shutdown()


@pytest.mark.parametrize("kind", [SerialStrip, PacketStrip])
async def test_a_light_taken_back_is_sent_frames_again(
    kind: type[SerialStrip],
) -> None:
    device = await open_strip(kind)
    device.let_go()
    await settle(device)
    assert device.is_active()

    device.take_back()
    await settle(device)
    device.flush(frame(3))
    wait_for_sends(device)

    assert device.outputs[1].sent() == ["sent 3"]
    await device.async_shutdown()


async def let_go_with_a_send_that_hangs() -> SerialStrip:
    """A strip that is let go while its output takes nothing."""
    device = await open_strip(SerialStrip)
    device.outputs[0].hold()
    device.flush(frame(1))
    device.outputs[0].wait_for("sending 1")
    device.let_go()
    return device


async def test_taking_a_light_back_does_not_wait_for_a_send_that_hangs() -> None:
    device = await let_go_with_a_send_that_hangs()

    started = time.perf_counter()
    device.take_back()
    took = time.perf_counter() - started
    device.outputs[0].release()
    await until(lambda: device._supervisor.wanted)
    await settle(device)
    device.flush(frame(3))
    wait_for_sends(device)

    assert took < 1.0
    assert device.outputs[0].sent() == ["sent 1", "sent 0"]
    assert device.outputs[1].sent() == ["sent 3"]
    await device.async_shutdown()


async def test_a_light_let_go_again_meanwhile_stays_let_go() -> None:
    device = await let_go_with_a_send_that_hangs()
    device.take_back()

    device.let_go()
    device.outputs[0].release()
    await asyncio.sleep(5 * device.TAKE_BACK_AGAIN_S)
    await settle(device)

    assert not device._supervisor.wanted
    assert len(device.outputs) == 1
    device.take_back()
    await settle(device)
    assert len(device.outputs) == 2
    await device.async_shutdown()


async def test_a_light_that_shuts_down_is_not_taken_back() -> None:
    device = await let_go_with_a_send_that_hangs()
    device.take_back()

    device.outputs[0].release()
    await device.async_shutdown()
    await asyncio.sleep(5 * device.TAKE_BACK_AGAIN_S)

    assert not device.is_active()
    assert device._taking_back is None
    assert len(device.outputs) == 1


async def test_a_light_used_first_while_let_go_opens_once_taken_back() -> None:
    config = SerialStrip.Config.model_validate({"name": "strip", "pixel_count": 2})
    device = SerialStrip(device_context(), config)
    device.let_go()

    device.activate()
    await settle(device)
    assert device.is_active()
    assert device.outputs == []

    device.take_back()
    await settle(device)
    assert len(device.outputs) == 1
    await device.async_shutdown()


async def test_a_light_that_nothing_uses_any_more_stays_closed() -> None:
    device = await open_strip(PacketStrip)
    device.let_go()
    device.deactivate()

    device.take_back()
    await settle(device)

    assert not device.is_active()
    assert len(device.outputs) == 1
    await device.async_shutdown()


async def test_a_test_pattern_shows_on_a_light_that_is_let_go() -> None:
    device = await open_strip(PacketStrip)
    device.let_go()
    await settle(device)

    device.open_for_pattern()
    await settle(device)
    device.show_pattern(frame(7))
    await device.send_pattern()
    device.end_pattern()
    await settle(device)

    assert device.outputs[1].sent() == ["sent 7", "sent 0"]
    assert device.outputs[1].happened[-1] == "closed"
    assert device.is_active()
    await device.async_shutdown()


async def test_a_light_is_let_go_after_the_test_pattern_it_shows() -> None:
    device = await open_strip(PacketStrip)
    device.show_pattern(frame(7))

    device.let_go()
    await device.send_pattern()
    assert device.outputs[0].sent() == ["sent 7"]

    device.end_pattern()
    await settle(device)
    assert device.outputs[0].sent() == ["sent 7", "sent 0"]
    assert device.outputs[0].happened[-1] == "closed"
    await device.async_shutdown()


async def test_a_light_that_is_let_go_shuts_down() -> None:
    device = await open_strip(PacketStrip)
    device.let_go()

    await device.async_shutdown()

    assert not device.is_active()
    assert device.outputs[0].happened == ["sending 0", "sent 0", "closed"]


# ---- the DeviceManager, and what runs on the lights ----


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    core = install_virtuals(fake_ledfx({}))
    core.devices = DeviceManager(core, context_of_core(core))
    yield core
    stop_virtuals(core)


def lamp(ledfx: MagicMock) -> Device:
    device = ledfx.devices.create(
        id="lamp",
        type="dummy",
        config={"name": "lamp", "pixel_count": 4},
        context=context_of_core(ledfx),
    )
    assert isinstance(device, Device)
    return device


def test_the_preview_of_a_light_that_is_let_go_goes_on(ledfx: MagicMock) -> None:
    device = lamp(ledfx)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    ledfx.devices.let_go()

    pixels = np.full((4, 3), 200.0)
    shown = device.update_pixels(strip.id, [(pixels, 0, 3)], copy_sent_frame=True)

    assert shown is not None and (shown == 200).all()
    assert device.is_active()


def test_a_light_opened_for_a_test_pattern_is_sent_nothing_else(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = lamp(ledfx)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    ledfx.devices.let_go()
    sent: list[NDArray[np.float64]] = []
    monkeypatch.setattr(device, "flush", sent.append)

    device.open_for_pattern()
    device.update_pixels(strip.id, [(np.full((4, 3), 200.0), 0, 3)])
    assert sent == []

    device.show_pattern(np.full((4, 3), 7.0))
    device.update_pixels(strip.id, [(np.full((4, 3), 200.0), 0, 3)])
    assert len(sent) == 1 and (sent[0] == 7).all()


def test_a_frame_drawn_before_a_test_pattern_does_not_go_out_with_it(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = lamp(ledfx)
    strip = add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    ledfx.devices.let_go()
    device.open_for_pattern()
    sent: list[NDArray[np.float64]] = []
    monkeypatch.setattr(device, "flush", sent.append)
    assemble = device.assemble_frame

    def pattern_begins_behind_it() -> NDArray[np.float64] | None:
        drawn = assemble()
        device.show_pattern(np.full((4, 3), 7.0))
        return drawn

    monkeypatch.setattr(device, "assemble_frame", pattern_begins_behind_it)
    device.update_pixels(strip.id, [(np.full((4, 3), 200.0), 0, 3)])

    assert sent == []


def test_what_starts_while_the_lights_are_let_go_does_not_take_them(
    ledfx: MagicMock,
) -> None:
    device = lamp(ledfx)
    ledfx.devices.let_go()

    add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    assert device.is_active() and not device._supervisor.wanted

    ledfx.devices.take_back()
    assert device._supervisor.wanted
    assert not ledfx.devices.lights_let_go


async def test_a_refused_test_pattern_closes_the_light_again(
    ledfx: MagicMock,
) -> None:
    device = lamp(ledfx)
    add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    ledfx.devices.let_go()

    past_the_end = PatternPart(start=0, end=9, color="#ffffff")
    with pytest.raises(Invalid):
        await ledfx.devices.show_pattern(DeviceIdStr("lamp"), [past_the_end], 5)

    assert device.is_active() and not device._supervisor.wanted


async def test_a_refused_test_pattern_leaves_the_one_that_shows(
    ledfx: MagicMock,
) -> None:
    device = lamp(ledfx)
    ledfx.devices.let_go()
    pattern = PatternPart(start=0, end=3, color="#ffffff")

    def not_sent(sending: Coroutine[object, object, None]) -> MagicMock:
        sending.close()
        return MagicMock()

    ledfx.loop.create_task.side_effect = not_sent
    await ledfx.devices.show_pattern(DeviceIdStr("lamp"), [pattern], 5)

    past_the_end = PatternPart(start=0, end=9, color="#ffffff")
    with pytest.raises(Invalid):
        await ledfx.devices.show_pattern(DeviceIdStr("lamp"), [past_the_end], 5)

    assert device.shows_pattern and device._supervisor.wanted


async def test_a_light_added_meanwhile_is_let_go_too(ledfx: MagicMock) -> None:
    ledfx.devices.let_go()

    new = await ledfx.devices.add_new_device("dummy", {"name": "new", "pixel_count": 4})
    new.activate()

    assert new.is_active() and not new._supervisor.wanted


def test_a_virtual_stopped_meanwhile_leaves_the_light_closed(
    ledfx: MagicMock,
) -> None:
    device = lamp(ledfx)
    add_virtual(ledfx, "strip", "strip", [["lamp", 0, 3, False]], effect=SOLID)
    ledfx.devices.let_go()

    ledfx.virtuals.set_active(VirtualIdStr("strip"), False)
    ledfx.devices.take_back()

    assert not device.is_active() and not device._supervisor.wanted


# ---- which lights get a black frame ----


@pytest.mark.parametrize(
    ("type_id", "config", "keeps"),
    [
        ("ddp", {"ip_address": "192.0.2.1"}, True),
        ("e131", {"ip_address": "192.0.2.1"}, True),
        ("nanoleaf", {"ip_address": "192.0.2.1"}, True),
        ("udp", {"ip_address": "192.0.2.1"}, False),
        ("udp", {"ip_address": "192.0.2.1", "timeout": 255}, True),
        ("wled", {"ip_address": "192.0.2.1", "sync_mode": "DDP"}, False),
        ("wled", {"ip_address": "192.0.2.1", "sync_mode": "UDP"}, False),
        # LedFx tells it 1 s, whatever the setting says.
        (
            "wled",
            {"ip_address": "192.0.2.1", "sync_mode": "UDP", "timeout": 255},
            False,
        ),
        ("hue", {"ip_address": "192.0.2.1", "group_name": "Lounge"}, False),
        ("twinkly_squares", {"ip_address": "192.0.2.1"}, False),
        ("govee", {"ip_address": "192.0.2.1"}, False),
        ("lifx", {"ip_address": "192.0.2.1"}, False),
        ("zengee", {"ip_address": "192.0.2.1"}, False),
        ("launchpad", {}, False),
    ],
)
def test_which_lights_keep_the_last_frame(
    ledfx: MagicMock, type_id: str, config: dict[str, object], keeps: bool
) -> None:
    device = ledfx.devices.create(
        id="light",
        type=type_id,
        config={"name": "light", "pixel_count": 4, **config},
        context=context_of_core(ledfx),
    )

    assert device.keeps_last_frame is keeps
