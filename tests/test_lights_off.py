"""Lights off: every light that LedFx lights is black until the lights are on again.
What runs on them goes on, with its previews (#2946)."""

import asyncio
import time
from collections.abc import Callable
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx import keep_sending
from ledfx.configuration.fields import DeviceId
from ledfx.configuration.models import (
    PatternPart,
    SilenceSceneConfig,
    replace_model,
)
from ledfx.devices import Device
from ledfx.devices.dummy import DummyDevice
from ledfx.devices.output_supervisor import OpenAttempt
from ledfx.events import Event, Resource, ResourceChangedEvent
from ledfx.venues import VenueManager
from ledfx.virtuals import Virtual
from tests.test_dark_stays_dark import (
    RAINBOW,
    Lamp,
    lamps,
    lit,
    quick,
    the_lights_go_dark,
)
from tests.test_frame_sender import SerialStrip
from tests.test_lights_let_go import PacketStrip, frame, open_strip
from tests.test_silence_lets_go import (
    OTHER,
    STRIP,
    ledfx,
    settle,
    sound,
    the_music_stops,
)
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.device_output import SETTLE_TIMEOUT_S, wait_for_sends
from tests.test_utilities.device_output import settle as output_settles
from tests.test_utilities.virtuals_core import add_venue, add_virtual, cfg

__all__ = ["lamps", "ledfx", "quick"]  # the fixtures

LAMP = DeviceId("lamp")


def draw(ledfx: MagicMock, virtual_id: str = STRIP, value: float = 200.0) -> None:
    """One frame of what runs on the light, as the drawing thread sends it."""
    virtual = ledfx.virtuals.get_or_raise(virtual_id)
    assert isinstance(virtual, Virtual)
    virtual.assembled_frame = np.full((virtual.effective_pixel_count, 3), value)
    virtual.flush()
    virtual._fire_update_event()


def is_lit(shown: NDArray[np.float64]) -> bool:
    return bool((shown == lit()).all())


# ---- the manager, and what runs on the lights


@pytest.mark.parametrize("stays_black", [False, True])
async def test_a_light_goes_black_at_once_and_shows_what_runs_when_it_is_on(
    ledfx: MagicMock, lamps: Callable[..., Lamp], stays_black: bool
) -> None:
    lamp = lamps(stays_black=stays_black)
    draw(ledfx)
    assert is_lit(lamp.frames[-1])

    ledfx.devices.set_lights_off(True)
    assert ledfx.devices.lights_off
    assert not lamp.frames[-1].any()
    already = len(lamp.frames)
    draw(ledfx, value=90)
    draw(ledfx)
    assert await lamp.is_black()  # also when nothing draws
    assert not any(sent.any() for sent in lamp.frames[already:])

    ledfx.devices.set_lights_off(False)
    assert not ledfx.devices.lights_off
    assert is_lit(lamp.frames[-1]), "what the effect is at now, at once"
    assert await lamp.is_quiet()


async def test_the_previews_show_what_runs(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp = lamps()
    ledfx.devices.set_lights_off(True)
    strip = ledfx.virtuals.get_or_raise(STRIP)

    shown = lamp.device.update_pixels(strip.id, [(lit(), 0, 3)], copy_sent_frame=True)
    draw(ledfx)

    assert not lamp.frames[-1].any()
    assert shown is not None and is_lit(shown)
    first_of_a_preview = lamp.device.shown_frame()
    assert first_of_a_preview is not None and is_lit(first_of_a_preview)
    assert is_lit(strip.shown_frame())


async def test_a_light_that_ledfx_does_not_use_is_left_alone(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp, unused = lamps(), lamps("unused")
    ledfx.devices.set_lights_off(True)
    assert await lamp.is_black()
    assert unused.frames == []
    assert not unused.device.is_active()


async def test_a_light_that_only_has_a_preview_is_left_alone(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp = lamps()
    config = ledfx.virtuals.get_or_raise(STRIP).config
    ledfx.virtuals.set_config(STRIP, replace_model(config, preview_only=True))
    lamp.frames.clear()
    ledfx.devices.set_lights_off(True)
    assert await lamp.is_quiet()
    ledfx.devices.set_lights_off(False)
    assert lamp.frames == []


async def test_an_effect_started_meanwhile_stays_dark(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    other = lamps("other")
    lamps()
    add_virtual(ledfx, "other", "Other", [["other", 0, 3, False]])
    ledfx.devices.set_lights_off(True)

    ledfx.virtuals.set_effect(OTHER, "single_color", cfg({}))
    draw(ledfx, OTHER)
    assert await other.is_black()
    assert ledfx.devices.lights_off

    ledfx.devices.set_lights_off(False)
    assert is_lit(other.frames[-1])


async def test_a_pad_on_a_light_without_an_effect_stays_dark(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamps()
    other = lamps("other")
    add_virtual(ledfx, "other", "Other", [["other", 0, 3, False]])
    ledfx.venues = VenueManager(ledfx)
    add_venue(ledfx, "stage", "Stage", 1, 1)
    ledfx.venues.update("stage", virtual_ids=[OTHER])
    ledfx.devices.set_lights_off(True)

    ledfx.venues.activate_override("stage", 0)
    assert ledfx.virtuals.get_or_raise(OTHER).shows_pad_only
    draw(ledfx, OTHER)
    assert await other.is_black()

    ledfx.devices.set_lights_off(False)
    assert is_lit(other.frames[-1])
    ledfx.venues.clear_override("stage")
    assert not other.frames[-1].any()
    assert not other.device.is_active()


@pytest.mark.parametrize("started_meanwhile", [False, True])
async def test_a_light_whose_effect_ends_stays_black_until_the_lights_are_on(
    ledfx: MagicMock, lamps: Callable[..., Lamp], started_meanwhile: bool
) -> None:
    lamp = lamps()
    if started_meanwhile:
        ledfx.virtuals.set_active(STRIP, False)
        assert not lamp.device.is_active()
    ledfx.devices.set_lights_off(True)
    if started_meanwhile:
        ledfx.virtuals.set_effect(STRIP, "single_color", cfg({}))
        await lamp.next_frames(1)
    draw(ledfx)

    ledfx.virtuals.set_active(STRIP, False)
    assert await lamp.is_black()

    lamp.frames.clear()
    ledfx.devices.set_lights_off(False)
    assert not lamp.device.is_active()
    assert not any(sent.any() for sent in lamp.frames), "nothing runs there"


async def test_off_twice_and_on_twice_tell_once(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamps()
    told: list[bool] = []

    def note(event: ResourceChangedEvent) -> None:
        if event.resource is Resource.SYSTEM:
            told.append(ledfx.devices.lights_off)

    ledfx.events.add_listener(note, Event.RESOURCE_CHANGED)
    for off in (True, True, False, False):
        ledfx.devices.set_lights_off(off)
        await settle()
    assert told == [True, False]


async def test_a_test_pattern_shows_and_the_light_is_black_after_it(
    ledfx: MagicMock, lamps: Callable[..., Lamp], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.device_patterns.RESEND_S", 0.005)
    lamp, unused = lamps(), lamps("unused")
    ledfx.devices.set_lights_off(True)
    parts = [PatternPart(0, 1, "#ffffff")]
    for device_id in ("lamp", "unused"):
        await ledfx.devices.show_pattern(DeviceId(device_id), parts, 60)
    for shown in (lamp, unused):
        shown.device.repeat_frame()
        assert shown.frames[-1][0].all()
    draw(ledfx)
    assert all(sent[0].all() for sent in await lamp.next_frames())

    ledfx.devices.end_patterns()
    await settle()
    assert await lamp.is_black()
    assert not unused.device.is_active(), "LedFx doesn't light it"
    assert await unused.is_quiet()


class RecordedOutput:
    """The output of a dummy light that notes what goes through it."""

    def __init__(self, happened: list[str]) -> None:
        self._happened = happened
        self._happened.append("opened")

    def send(self, frame: NDArray[np.generic]) -> None:
        self._happened.append("lit" if frame.any() else "black")

    def close(self) -> None:
        self._happened.append("closed")


@pytest.fixture
def happened(ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    """What happens on the outputs of the lights "lamp" and "other", by id. Each has
    a virtual: "strip" runs, "other" doesn't."""
    happened: dict[str, list[str]] = {"lamp": [], "other": []}

    async def connect(self: DummyDevice, _attempt: OpenAttempt) -> RecordedOutput:
        return RecordedOutput(happened[self.id])

    monkeypatch.setattr(DummyDevice, "_connect", connect)
    ledfx.devices.create(
        id="other",
        type="dummy",
        config={"name": "other", "pixel_count": 4},
        context=context_of_core(ledfx),
    )
    add_virtual(ledfx, "other", "Other", [["other", 0, 3, False]])
    return happened


async def light_and_leave_lit(ledfx: MagicMock, happened: dict[str, list[str]]) -> None:
    """Light "other", and stop using it: it keeps the last picture."""
    ledfx.virtuals.set_effect(OTHER, "single_color", cfg({}))
    device = ledfx.devices.get_or_raise("other")
    await output_settles(device)
    draw(ledfx, OTHER)
    ledfx.virtuals.set_active(OTHER, False)
    await output_settles(device)
    assert happened["other"][-2:] == ["lit", "closed"]
    happened["other"].clear()


async def until_nothing_gets_black(ledfx: MagicMock) -> None:
    async with asyncio.timeout(5):
        while ledfx.devices.is_kept_dark(ledfx.devices.get_or_raise("other")):
            await asyncio.sleep(0.001)
    await output_settles(ledfx.devices.get_or_raise("other"))


async def test_a_light_left_with_the_last_picture_gets_black_once(
    ledfx: MagicMock, happened: dict[str, list[str]]
) -> None:
    await light_and_leave_lit(ledfx, happened)

    ledfx.devices.set_lights_off(True)
    ledfx.virtuals.check_and_deactivate_devices()  # as when another light is done
    await until_nothing_gets_black(ledfx)
    assert happened["other"] == ["opened", "black", "closed"]
    assert not ledfx.devices.get_or_raise("other").is_active()

    ledfx.devices.set_lights_off(False)
    await asyncio.sleep(0.05)
    assert happened["other"] == ["opened", "black", "closed"]


async def test_a_light_that_ledfx_never_fed_is_not_opened(
    ledfx: MagicMock, happened: dict[str, list[str]]
) -> None:
    ledfx.devices.set_lights_off(True)
    await asyncio.sleep(0.05)
    assert happened["other"] == []


async def test_a_light_that_went_back_to_its_own_is_not_taken_again(
    ledfx: MagicMock, happened: dict[str, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Hue lamp that is the room's again, or a WLED with its own effect."""
    await light_and_leave_lit(ledfx, happened)
    monkeypatch.setattr(DummyDevice, "keeps_last_frame", False)
    ledfx.devices.set_lights_off(True)
    await asyncio.sleep(0.05)
    assert happened["other"] == []


async def test_a_light_that_shows_the_last_picture_goes_black_also_when_let_go(
    ledfx: MagicMock, happened: dict[str, list[str]]
) -> None:
    await light_and_leave_lit(ledfx, happened)
    ledfx.devices.let_go()
    ledfx.devices.set_lights_off(True)
    await until_nothing_gets_black(ledfx)
    assert happened["other"][:2] == ["opened", "black"]
    assert "lit" not in happened["other"]
    assert happened["other"][-1] == "closed"


async def test_an_effect_that_starts_while_a_light_gets_its_black_goes_on(
    ledfx: MagicMock, happened: dict[str, list[str]]
) -> None:
    await light_and_leave_lit(ledfx, happened)
    ledfx.devices.set_lights_off(True)
    ledfx.virtuals.set_effect(OTHER, "single_color", cfg({}))
    draw(ledfx, OTHER)
    await asyncio.sleep(0.05)
    assert ledfx.devices.get_or_raise("other").is_active()
    assert "lit" not in happened["other"] and "closed" not in happened["other"]

    ledfx.devices.set_lights_off(False)
    assert happened["other"][-1] == "lit"


# ---- with the pause


async def test_off_wins_over_the_pause_and_on_brings_back_the_held_picture(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp = lamps()
    draw(ledfx)
    ledfx.virtuals.set_paused(True)
    assert is_lit(lamp.frames[-1])

    ledfx.devices.set_lights_off(True)
    assert await lamp.is_black()
    assert ledfx.virtuals.paused

    ledfx.devices.set_lights_off(False)
    assert is_lit(lamp.frames[-1])
    assert ledfx.virtuals.paused
    assert await lamp.is_quiet()


async def test_a_pause_that_begins_and_ends_meanwhile_lights_nothing(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp = lamps()
    ledfx.devices.set_lights_off(True)
    ledfx.virtuals.set_paused(True)
    assert await lamp.is_black()
    ledfx.virtuals.set_paused(False)
    draw(ledfx)
    assert await lamp.is_black()


# ---- with the silence


async def test_a_dark_silence_goes_on_when_the_lights_are_on_again(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp = lamps()
    draw(ledfx)
    ledfx.devices.set_lights_off(True)
    controller = await the_lights_go_dark(ledfx)
    assert await lamp.is_black()

    lamp.frames.clear()
    ledfx.devices.set_lights_off(False)
    assert await lamp.is_black()
    assert not any(sent.any() for sent in lamp.frames)

    await sound(controller)
    draw(ledfx)
    assert is_lit(lamp.frames[-1])
    controller.stop_monitoring()


async def test_sound_that_comes_back_lights_nothing(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp = lamps()
    controller = await the_lights_go_dark(ledfx)
    ledfx.devices.set_lights_off(True)
    await sound(controller)
    assert controller.shown.state == "normal"
    draw(ledfx)
    assert await lamp.is_black()
    controller.stop_monitoring()


async def test_a_light_that_a_dark_silence_kept_stays_black_after_it(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp = lamps()
    controller = await the_lights_go_dark(ledfx)
    ledfx.devices.set_lights_off(True)
    ledfx.virtuals.clear_effect(STRIP)  # so nothing comes back to it
    await sound(controller)
    assert controller.shown.state == "normal"
    assert await lamp.is_black()

    ledfx.devices.set_lights_off(False)
    assert not lamp.device.is_active()
    controller.stop_monitoring()


async def test_lights_that_the_silence_let_go_of_go_black_and_are_let_go_again(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp = lamps()
    ledfx.config.silence_scene = SilenceSceneConfig(
        enabled=True, timeout_seconds=60, let_go=True
    )
    controller = await the_music_stops(ledfx)
    assert controller.shown.lights_let_go
    assert await lamp.is_quiet()

    ledfx.devices.set_lights_off(True)
    assert lamp.device._supervisor.wanted
    assert await lamp.is_black()
    assert controller.shown.lights_let_go

    ledfx.devices.set_lights_off(False)
    assert not lamp.device._supervisor.wanted
    assert lamp.device.is_active()
    draw(ledfx)
    assert await lamp.is_quiet()
    controller.stop_monitoring()


async def test_a_silence_that_lets_go_meanwhile_leaves_the_lights_black(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp = lamps()
    ledfx.config.silence_scene = SilenceSceneConfig(
        enabled=True, timeout_seconds=60, let_go=True
    )
    ledfx.devices.set_lights_off(True)
    controller = await the_music_stops(ledfx)
    assert controller.shown.lights_let_go
    assert lamp.device._supervisor.wanted
    assert await lamp.is_black()

    await sound(controller)
    draw(ledfx)
    assert await lamp.is_black()
    ledfx.devices.set_lights_off(False)
    assert is_lit(lamp.frames[-1])
    controller.stop_monitoring()


# ---- new lights, and the end


async def test_a_new_light_is_dark(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledfx.devices.set_lights_off(True)
    sent: list[NDArray[np.float64]] = []

    def record(_device: Device, frame: NDArray[np.float64]) -> None:
        sent.append(frame.copy())

    monkeypatch.setattr(Device, "flush", record)
    device = await ledfx.devices.add_new_device(
        "dummy", {"name": "New", "pixel_count": 4}
    )
    add_virtual(ledfx, "new", "New one", [[device.id, 0, 3, False]], effect=RAINBOW)
    draw(ledfx, "new")
    assert sent and not any(frame.any() for frame in sent)


async def test_nothing_is_sent_once_ledfx_stops(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp = lamps()
    ledfx.devices.set_lights_off(True)
    ledfx.devices.deactivate_devices()
    assert await lamp.is_quiet()
    assert not lamp.device.is_active()

    # Nor does anything of it stay for a light that opens afterwards.
    ledfx.virtuals.set_active(STRIP, False)
    lamp.device.activate()
    assert await lamp.is_quiet()
    ledfx.virtuals.check_and_deactivate_devices()
    assert not lamp.device.is_active()


# ---- a light's output


async def test_black_follows_a_test_pattern_not_what_is_drawn() -> None:
    device = await open_strip(PacketStrip)
    device._pixels = frame(3)
    device.show_black(True)
    device.show_pattern(frame(7))
    await device.send_pattern()
    device.end_pattern()
    assert device.outputs[0].sent() == ["sent 7", "sent 0"]
    await device.async_shutdown()


async def test_a_light_that_was_let_go_stays_open_for_black_after_a_pattern() -> None:
    device = await open_strip(PacketStrip)
    device.let_go()
    await output_settles(device)
    device.show_black(True)
    device.keep_showing_black()
    await output_settles(device)
    device.show_pattern(frame(7))
    await device.send_pattern()

    device.end_pattern()
    await output_settles(device)
    assert device.outputs[-1].sent()[-2:] == ["sent 7", "sent 0"]
    assert "closed" not in device.outputs[-1].happened
    await device.async_shutdown()


@pytest.mark.parametrize("kind", [SerialStrip, PacketStrip])
async def test_black_is_sent_in_place_of_every_frame(kind: type[SerialStrip]) -> None:
    device = await open_strip(kind)
    device.show_black(True)
    device.repeat_frame()
    wait_for_sends(device)
    device.show_black(False)
    device._pixels = frame(3)
    device.repeat_frame()
    wait_for_sends(device)
    assert device.outputs[0].sent() == ["sent 0", "sent 3"]
    await device.async_shutdown()


async def test_going_black_does_not_wait_for_a_send_that_hangs() -> None:
    device = await open_strip(SerialStrip)
    device.outputs[0].hold()
    device.flush(frame(1))
    device.outputs[0].wait_for("sending 1")
    device.let_go()

    started = time.perf_counter()
    device.show_black(True)
    device.keep_showing_black()
    took = time.perf_counter() - started
    # The send still hangs when the loop comes to closing the output.
    await asyncio.sleep(keep_sending.RESEND_S)
    device.outputs[0].release()
    while not device._supervisor.wanted:
        device.keep_showing_black()
        await asyncio.sleep(keep_sending.RESEND_S)
    await output_settles(device)
    device.keep_showing_black()
    wait_for_sends(device)
    assert took < 1.0
    assert device.outputs[1].sent() == ["sent 0"]
    await device.async_shutdown()


async def test_a_light_that_is_still_open_goes_black_without_opening_again() -> None:
    device = await open_strip(SerialStrip)
    sender = device._frame_sender
    assert sender is not None
    device.let_go()
    # Nothing awaits in between, so the loop has not closed the output yet.
    assert sender.join(SETTLE_TIMEOUT_S)

    device.show_black(True)
    device.keep_showing_black()
    await output_settles(device)
    wait_for_sends(device)
    assert [output.happened for output in device.outputs] == [
        ["sending 0", "sent 0", "sending 0", "sent 0"]
    ]
    await device.async_shutdown()
