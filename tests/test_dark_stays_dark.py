"""A light that LedFx turned dark stays dark (#2832): one that goes back to
something of its own when no frame comes gets black again and again, for as long as
the silence or the pause lasts."""

import asyncio
import time
from collections.abc import Callable, Mapping
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx import keep_sending
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import SilenceSceneConfig
from ledfx.derived_changes import DerivedChanges
from ledfx.devices import Device
from ledfx.devices.dummy import DummyDevice
from ledfx.effects import Effect
from ledfx.events import (
    Event,
    LedFxShutdownEvent,
    Resource,
    ResourceChangedEvent,
)
from ledfx.silence_scene import SilenceSceneController
from ledfx.utils import RegistryLoader
from ledfx.venues import VenueManager
from ledfx.virtuals import PadNotShown
from tests.test_frame_sender import SerialStrip
from tests.test_silence_lets_go import (
    OTHER,
    STRIP,
    ledfx,
    settle,
    sound,
    the_music_stops,
)
from tests.test_utilities.device_context import context_of_core, device_context
from tests.test_utilities.virtuals_core import add_venue, add_virtual, cfg

__all__ = ["ledfx"]  # the fixture

RAINBOW: Mapping[str, object] = {"type": "rainbow", "config": {}}
GREEN = "#00ff00"


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(keep_sending, "RESEND_S", 0.005)


class Lamp:
    """What a dummy device sends. As a WLED it needs frames to stay black."""

    def __init__(
        self, device: Device, monkeypatch: pytest.MonkeyPatch, *, stays_black: bool
    ) -> None:
        self.device = device
        self.frames: list[NDArray[np.float64]] = []
        monkeypatch.setattr(device, "flush", self._record)
        monkeypatch.setitem(_STAYS_BLACK, device.id, stays_black)

    def _record(self, frame: NDArray[np.float64]) -> None:
        self.frames.append(frame.copy())

    async def next_frames(self, count: int = 3) -> list[NDArray[np.float64]]:
        """The frames sent from now on."""
        already = len(self.frames)
        async with asyncio.timeout(5):
            while len(self.frames) < already + count:
                await asyncio.sleep(0.001)
        return self.frames[already:]

    async def is_black(self) -> bool:
        return not any(frame.any() for frame in await self.next_frames())

    async def is_quiet(self) -> bool:
        already = len(self.frames)
        await asyncio.sleep(0.05)
        return len(self.frames) == already


_STAYS_BLACK: dict[str, bool] = {}


@pytest.fixture
def lamps(ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Lamp]:
    """Makes the lamp with this id, or takes the one that is there."""
    ledfx.config.silence_scene = SilenceSceneConfig(enabled=True, timeout_seconds=60)

    def stays_black(self: DummyDevice) -> bool:
        return _STAYS_BLACK[self.id]

    monkeypatch.setattr(DummyDevice, "stays_black", property(stays_black))

    def lamp(device_id: str = "lamp", *, stays_black: bool = False) -> Lamp:
        device = ledfx.devices.get(device_id) or ledfx.devices.create(
            id=device_id,
            type="dummy",
            config={"name": device_id, "pixel_count": 4},
            context=context_of_core(ledfx),
        )
        assert isinstance(device, Device)
        return Lamp(device, monkeypatch, stays_black=stays_black)

    return lamp


def lit() -> NDArray[np.float64]:
    return np.full((4, 3), 200.0)


async def the_lights_go_dark(ledfx: MagicMock) -> SilenceSceneController:
    controller = await the_music_stops(ledfx)
    async with asyncio.timeout(5):  # what comes back is written to the disk first
        while controller.shown.state != "silence_active":
            await asyncio.sleep(0.001)
    return controller


# ---- the silence


async def test_a_light_stays_dark_until_the_sound_is_back(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp = lamps()
    controller = await the_lights_go_dark(ledfx)
    assert await lamp.is_black()
    assert await lamp.is_black()

    await sound(controller)
    assert controller.shown.state == "normal"
    assert ledfx.virtuals.get_or_raise(STRIP).active_effect.type == "rainbow"
    assert lamp.device.is_active()
    assert await lamp.is_quiet()  # nothing draws in this test
    # It is on for its effect alone now.
    ledfx.virtuals.clear_all_effects([STRIP])
    ledfx.virtuals.check_and_deactivate_devices()
    assert not lamp.device.is_active()
    controller.stop_monitoring()


async def test_a_light_that_stays_black_by_itself_is_turned_off(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp = lamps(stays_black=True)
    controller = await the_lights_go_dark(ledfx)
    assert not lamp.device.is_active()
    assert not lamp.frames[-1].any()
    assert await lamp.is_quiet()
    controller.stop_monitoring()


@pytest.mark.parametrize("pressed_before", [True, False])
async def test_a_pad_lights_nothing_in_the_dark(
    ledfx: MagicMock, lamps: Callable[..., Lamp], pressed_before: bool
) -> None:
    """Neither the light with an effect nor the one without (OTHER)."""
    lamp, other = lamps(), lamps("other")
    add_virtual(ledfx, "other", "Other", [["other", 0, 3, False]])
    ledfx.venues = VenueManager(ledfx)
    add_venue(ledfx, "stage", "Stage", 1, 1)
    ledfx.venues.update("stage", virtual_ids=[STRIP, OTHER])
    if pressed_before:
        ledfx.venues.activate_override("stage", 0)
        assert ledfx.virtuals.get_or_raise(OTHER).runs
    controller = await the_lights_go_dark(ledfx)
    if not pressed_before:
        ledfx.venues.activate_override("stage", 0)
    else:
        assert await other.is_black()  # again and again, as it was lit
    assert await lamp.is_black()
    assert not ledfx.virtuals.get_or_raise(OTHER).runs
    assert ledfx.venues.pad_not_shown_on("stage") == {
        STRIP: PadNotShown.SILENCE,
        OTHER: PadNotShown.SILENCE,
    }

    await sound(controller)
    assert ledfx.virtuals.get_or_raise(OTHER).shows_pad_only
    assert ledfx.venues.pad_not_shown_on("stage") == {}
    controller.stop_monitoring()


@pytest.mark.parametrize("cleared_in_the_dark", [False, True])
async def test_the_pages_hear_that_a_pad_shows_again_after_the_dark(
    ledfx: MagicMock, lamps: Callable[..., Lamp], cleared_in_the_dark: bool
) -> None:
    """Also when no light has an effect that comes back."""
    lamps()
    if not cleared_in_the_dark:
        ledfx.virtuals.clear_effect(STRIP)
        ledfx.virtuals.set_active(STRIP, False)
    ledfx.venues = VenueManager(ledfx)
    add_venue(ledfx, "stage", "Stage", 1, 1)
    ledfx.venues.update("stage", virtual_ids=[STRIP])
    ledfx.venues.activate_override("stage", 0)
    controller = await the_lights_go_dark(ledfx)
    if cleared_in_the_dark:
        ledfx.virtuals.clear_effect(STRIP)
    assert ledfx.venues.pad_not_shown_on("stage") == {STRIP: PadNotShown.SILENCE}

    told: list[str | None] = []

    def note(event: ResourceChangedEvent) -> None:
        if event.resource is Resource.PAD_SET:
            told.append(event.id)

    ledfx.derived_changes = DerivedChanges(ledfx)
    stop_watching = ledfx.derived_changes.watch([Resource.PAD_SET])
    ledfx.events.add_listener(note, Event.RESOURCE_CHANGED)
    await sound(controller)
    async with asyncio.timeout(5):
        while not told:
            await asyncio.sleep(0.001)
    assert told == ["stage"]
    assert ledfx.venues.pad_not_shown_on("stage") == {}
    stop_watching()
    controller.stop_monitoring()


async def test_a_light_that_was_off_is_left_alone(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    used, unused = lamps(), lamps("unused")
    controller = await the_lights_go_dark(ledfx)
    assert await used.is_black()
    assert not unused.device.is_active()
    assert unused.frames == []
    # Nor does it stay on once something has used it.
    unused.device.activate()
    assert unused.device.is_active()
    ledfx.virtuals.check_and_deactivate_devices()
    assert not unused.device.is_active()
    controller.stop_monitoring()


def effect_on(ledfx: MagicMock, virtual_id: VirtualId) -> str | None:
    effect = ledfx.virtuals.get_or_raise(virtual_id).active_effect
    return effect.type if isinstance(effect, Effect) else None


async def two_dark_lights(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> tuple[Lamp, Lamp, SilenceSceneController]:
    """ "strip" is on the first, "other" on the second."""
    lamp, other = lamps(), lamps("other")
    add_virtual(ledfx, "other", "Other", [["other", 0, 3, False]], effect=RAINBOW)
    controller = await the_lights_go_dark(ledfx)
    return lamp, other, controller


async def test_a_light_that_somebody_lights_leaves_the_dark_alone(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp, other, controller = await two_dark_lights(ledfx, lamps)

    ledfx.virtuals.set_effect(STRIP, "single_color", cfg({}))
    await settle()
    assert controller.shown.state == "silence_active"
    assert lamp.device.is_active()
    assert await other.is_black()
    lamp.frames.clear()
    assert await other.is_black()
    assert lamp.frames == []

    await sound(controller)
    assert controller.shown.state == "normal"
    assert effect_on(ledfx, STRIP) == "single_color"
    assert effect_on(ledfx, OTHER) == "rainbow"
    controller.stop_monitoring()


async def test_a_light_that_is_cleared_again_goes_dark_again(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    """With the sound it stays as it was left: without an effect, and given up."""
    lamp, other, controller = await two_dark_lights(ledfx, lamps)
    ledfx.virtuals.set_effect(STRIP, "single_color", cfg({}))
    await settle()

    ledfx.virtuals.clear_effect(STRIP)
    await settle()
    assert await lamp.is_black()
    assert await other.is_black()

    await sound(controller)
    assert effect_on(ledfx, STRIP) is None
    assert not lamp.device.is_active()
    assert effect_on(ledfx, OTHER) == "rainbow"
    controller.stop_monitoring()


async def test_a_light_that_is_cleared_in_the_dark_stays_cleared(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    _, _, controller = await two_dark_lights(ledfx, lamps)

    ledfx.virtuals.clear_effect(STRIP)
    await settle()

    await sound(controller)
    assert effect_on(ledfx, STRIP) is None
    assert effect_on(ledfx, OTHER) == "rainbow"
    controller.stop_monitoring()


async def test_a_light_that_was_off_goes_dark_once_it_was_lit(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    unused = lamps("other")
    lamps()
    add_virtual(ledfx, "other", "Other", [["other", 0, 3, False]])
    controller = await the_lights_go_dark(ledfx)
    ledfx.virtuals.set_effect(OTHER, "single_color", cfg({}))
    await settle()
    ledfx.virtuals.clear_effect(OTHER)
    await settle()
    assert await unused.is_black()
    controller.stop_monitoring()


async def test_what_ran_before_comes_back_after_a_temporary_effect(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp, _, controller = await two_dark_lights(ledfx, lamps)
    ledfx.virtuals.set_effect(STRIP, "single_color", cfg({}), fallback=0.05)
    assert effect_on(ledfx, STRIP) == "single_color"
    async with asyncio.timeout(5):
        while effect_on(ledfx, STRIP) is not None:
            await asyncio.sleep(0.001)
    assert await lamp.is_black()

    await sound(controller)
    assert effect_on(ledfx, STRIP) == "rainbow"
    controller.stop_monitoring()


async def test_a_light_lit_in_the_dark_keeps_the_pixels_it_shares(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    """As without the silence: who sets an effect takes the pixels."""
    lamps()
    add_virtual(ledfx, "other", "Other", [["lamp", 0, 3, False]])
    controller = await the_lights_go_dark(ledfx)
    ledfx.virtuals.set_effect(OTHER, "single_color", cfg({}))
    await settle()

    await sound(controller)
    assert ledfx.virtuals.get_or_raise(OTHER).active
    assert effect_on(ledfx, OTHER) == "single_color"
    assert not ledfx.virtuals.get_or_raise(STRIP).active
    assert effect_on(ledfx, STRIP) == "rainbow"
    controller.stop_monitoring()


async def test_a_light_that_still_fades_out_takes_no_pixels_when_the_sound_is_back(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp, other = lamps(), lamps("other")
    room = add_virtual(
        ledfx,
        "room",
        "Room",
        [["lamp", 0, 3, False], ["other", 0, 3, False]],
        effect=RAINBOW,
    )
    controller = await the_lights_go_dark(ledfx)
    ledfx.virtuals.set_effect(STRIP, "single_color", cfg({}))
    await settle()
    ledfx.virtuals.clear_effect(STRIP)
    assert ledfx.virtuals.get_or_raise(STRIP).active  # it fades

    await sound(controller)
    assert controller.shown.state == "normal"
    assert room.active
    assert effect_on(ledfx, room.id) == "rainbow"
    assert lamp.device.is_active() and other.device.is_active()
    controller.stop_monitoring()


async def test_a_light_that_was_switched_off_stays_off_when_the_sound_is_back(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    """Lit in the dark, and then switched off with its effect."""
    lamp = lamps()
    controller = await the_lights_go_dark(ledfx)
    ledfx.virtuals.set_effect(STRIP, "single_color", cfg({}))
    ledfx.virtuals.set_active(STRIP, False)
    await settle()

    await sound(controller)
    assert controller.shown.state == "normal"
    assert effect_on(ledfx, STRIP) == "single_color"
    assert not ledfx.virtuals.get_or_raise(STRIP).active
    assert not lamp.device.is_active()
    controller.stop_monitoring()


async def test_a_changed_setting_leaves_the_others_in_the_dark(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    _, other, controller = await two_dark_lights(ledfx, lamps)
    ledfx.virtuals.set_effect(STRIP, "single_color", cfg({}))
    await settle()
    # Not a color: that starts the effect anew.
    ledfx.virtuals.patch_effect(STRIP, cfg({"brightness": 0.5}))
    await settle()
    assert controller.shown.state == "silence_active"
    assert await other.is_black()
    controller.stop_monitoring()


async def test_a_restart_in_the_dark_keeps_what_somebody_lit(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamps()
    controller = await the_lights_go_dark(ledfx)
    ledfx.virtuals.set_effect(STRIP, "single_color", cfg({}))
    await settle()
    controller.stop_monitoring()

    restarted = SilenceSceneController(ledfx)
    await restarted.recover_startup()
    assert restarted.shown.state == "normal"
    assert effect_on(ledfx, STRIP) == "single_color"


async def test_a_scene_that_somebody_starts_ends_the_dark(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    """It says how all lights are to be, so the others are given up."""
    lamp, other, controller = await two_dark_lights(ledfx, lamps)
    ledfx.scenes.activate("party")
    async with asyncio.timeout(5):
        while other.device.is_active():
            await asyncio.sleep(0.001)
    assert controller.shown.state == "normal"
    assert lamp.device.is_active()
    assert await lamp.is_quiet()
    controller.stop_monitoring()


async def test_a_light_that_is_drawn_for_gets_no_black_between(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    """As with an effect that something automatic starts in the silence."""
    lamp = lamps()
    controller = await the_lights_go_dark(ledfx)
    with ledfx.events.automated():
        ledfx.virtuals.set_effect(STRIP, "single_color", cfg({}))
    await settle()
    assert controller.shown.state == "silence_active"
    assert await lamp.is_quiet()

    with ledfx.events.automated():
        ledfx.virtuals.clear_all_effects([STRIP])
    assert await lamp.is_black()
    controller.stop_monitoring()


async def test_a_test_pattern_shows_in_the_dark_and_black_after_it(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp = lamps()
    controller = await the_lights_go_dark(ledfx)
    lamp.device.show_pattern(lit())
    assert all(frame.all() for frame in await lamp.next_frames())
    lamp.device.end_pattern()
    ledfx.virtuals.check_and_deactivate_devices()
    assert await lamp.is_black()
    controller.stop_monitoring()


async def test_a_frame_that_ends_late_does_not_light_it(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    """One that hung when the silence came writes its pixels all the same."""
    lamp = lamps()
    controller = await the_lights_go_dark(ledfx)
    lamp.device.update_pixels(STRIP, [(lit(), 0, 3)])
    assert await lamp.is_black()
    controller.stop_monitoring()


@pytest.mark.parametrize("dark_by", ["silence", "pause"])
async def test_a_light_with_an_error_costs_the_others_nothing(
    ledfx: MagicMock,
    lamps: Callable[..., Lamp],
    monkeypatch: pytest.MonkeyPatch,
    dark_by: str,
) -> None:
    """Whether it comes in the frame or in the send."""
    ledfx.config.flush_on_deactivate = True
    in_the_frame, in_the_send, last = lamps(), lamps("other"), lamps("last")
    for virtual_id in ("other", "last"):
        add_virtual(
            ledfx,
            virtual_id,
            virtual_id,
            [[virtual_id, 0, 3, False]],
            effect=RAINBOW,
        )
    if dark_by == "silence":
        await the_lights_go_dark(ledfx)
    broken = MagicMock(side_effect=ValueError("broken"))
    monkeypatch.setattr(in_the_frame.device, "assemble_frame", broken)
    monkeypatch.setattr(in_the_send.device, "flush", broken)
    if dark_by == "pause":
        ledfx.virtuals.set_paused(True)
    assert await last.is_black()
    assert broken.call_count > 2
    ledfx.virtuals.set_paused(False)
    ledfx.devices.deactivate_devices()


async def test_an_error_does_not_end_the_repeating() -> None:
    send = MagicMock(side_effect=ValueError("broken"))
    loop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda *_: None)
    repeater = keep_sending.Repeater(loop, send)
    repeater.start()
    async with asyncio.timeout(5):
        while send.call_count < 3:
            await asyncio.sleep(0.001)
    repeater.stop()


async def test_a_deleted_light_and_a_stop_end_it(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp, other = lamps(), lamps("other")
    add_virtual(ledfx, "other", "Other", [["other", 0, 3, False]], effect=RAINBOW)
    controller = await the_lights_go_dark(ledfx)
    ledfx.devices.destroy("other")
    assert await lamp.is_black()
    assert await other.is_quiet()

    ledfx.devices.deactivate_devices()
    assert await lamp.is_quiet()
    assert not ledfx.devices.is_kept_dark(lamp.device)
    controller.stop_monitoring()


# ---- the pause


async def test_a_pause_that_turns_the_lights_black_keeps_them_so(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    ledfx.config.flush_on_deactivate = True
    lamp, by_itself = lamps(), lamps("other", stays_black=True)
    add_virtual(ledfx, "other", "Other", [["other", 0, 3, False]], effect=RAINBOW)
    ledfx.virtuals.get_or_raise(STRIP).flush(lit())

    ledfx.virtuals.set_paused(True)
    ledfx.virtuals.set_paused(True)
    assert await lamp.is_black()
    assert len(by_itself.frames) == 1

    ledfx.virtuals.set_paused(False)
    assert await lamp.is_quiet()


async def test_the_setting_switched_off_in_a_pause_lets_go_of_the_lights(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    """So that another program can have them, as without the setting."""
    ledfx.config.flush_on_deactivate = True
    lamp = lamps()
    ledfx.virtuals.set_paused(True)
    assert await lamp.is_black()

    ledfx.config.flush_on_deactivate = False

    assert await lamp.is_quiet()


async def test_a_pause_without_the_setting_sends_nothing(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    lamp = lamps()
    ledfx.virtuals.set_paused(True)
    assert await lamp.is_quiet()


async def test_a_color_given_in_the_pause_stays_too(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    ledfx.config.flush_on_deactivate = True
    lamp = lamps()
    ledfx.virtuals.set_paused(True)
    ledfx.virtuals.force_color(STRIP, GREEN)
    for frame in await lamp.next_frames():
        np.testing.assert_array_equal(frame, [[0, 255, 0]] * 4)
    ledfx.virtuals.set_paused(False)


async def test_a_light_that_is_let_go_gets_nothing_in_a_pause(
    ledfx: MagicMock, lamps: Callable[..., Lamp]
) -> None:
    ledfx.config.flush_on_deactivate = True
    lamp = lamps()
    ledfx.devices.let_go()
    lamp.frames.clear()
    ledfx.virtuals.set_paused(True)
    await asyncio.sleep(0.05)
    assert lamp.frames == []
    ledfx.virtuals.set_paused(False)


async def test_a_shutdown_ends_the_pause_too(
    ledfx: MagicMock, lamps: Callable[..., Lamp], monkeypatch: pytest.MonkeyPatch
) -> None:
    ledfx.config.flush_on_deactivate = True
    lamp = lamps()
    ledfx.virtuals.set_paused(True)
    ledfx.events.fire_event(LedFxShutdownEvent())
    await settle()
    repeated = MagicMock()
    monkeypatch.setattr(lamp.device, "repeat_frame", repeated)
    await asyncio.sleep(0.05)
    repeated.assert_not_called()


# ---- the lights


def test_which_lights_stay_black_by_themselves() -> None:
    RegistryLoader(MagicMock(), Device, "ledfx.devices")
    context = MagicMock()
    needs_frames = {
        name
        for name, cls in Device.registry().items()
        if cls.stays_black is not Device.stays_black
    }
    assert needs_frames == {
        "adalight",
        "artnet",
        "ddp",
        "e131",
        "govee",
        "hue",
        "open_pixel_control",
        "osc",
        "twinkly",
        "twinkly_squares",
        "udp",
        "wled",
    }
    udp = Device.registry()["udp"]
    for timeout, stays_black in ((1, False), (255, True)):
        config = {"name": "a", "ip_address": "192.0.2.1", "timeout": timeout}
        device = udp(context, udp.config_model().model_validate(config))
        assert device.stays_black is stays_black


async def test_black_does_not_wait_for_a_send_that_hangs() -> None:
    config = SerialStrip.Config.model_validate({"name": "strip", "pixel_count": 2})
    device = SerialStrip(device_context(), config)
    device.activate()
    await device.wait_until_output_settles(5)
    output = device.outputs[0]
    output.hold()
    device.flush(np.full((2, 3), 1.0))
    output.wait_for("sending 1")

    started = time.perf_counter()
    for _ in range(100):
        device.keep_black()
    took = time.perf_counter() - started

    output.release()
    output.wait_until_sent(2)
    assert took < 1.0
    assert output.sent() == ["sent 1", "sent 0"]
    await device.async_shutdown()
