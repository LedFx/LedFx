"""The shorter way from an effect to its lights: a frame that nothing lies over is made
in whole numbers in one go. It has to look like one that went the long way."""

import random
import threading
import time
import timeit
from collections.abc import Callable, Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray
from typing_extensions import override

from ledfx.configuration.models import Segment
from ledfx.effects import Effect, EffectRegistry
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.metro import MetroEffect
from ledfx.effects.oneshots.oneshot import Flash
from ledfx.effects.single_color import SingleColorEffect
from ledfx.events import Event, VirtualUpdateEvent
from ledfx.utils import BaseRegistry
from ledfx.virtuals import READ_WITHIN_S, Virtual
from tests.test_every_effect_at_two_frame_rates import SameEachTime, music
from tests.test_on_demand_analysis import Player
from tests.test_utilities.drawn_room import STRIP, DrawnRoom, Frame, drawn_room
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import cfg

PIXELS = 256
FRAMES = 30
SHOWS_THE_SCREEN = {"clone"}


def effect_types() -> list[str]:
    return sorted(EffectRegistry(fake_ledfx()).classes().keys() - SHOWS_THE_SCREEN)


@pytest.fixture
def room(monkeypatch: pytest.MonkeyPatch) -> Iterator[DrawnRoom]:
    yield from room_that_takes(monkeypatch, whole_numbers=True)


@pytest.fixture
def light(room: DrawnRoom) -> Virtual:
    return room.core.virtuals.get_or_raise(STRIP)


def room_that_takes(
    monkeypatch: pytest.MonkeyPatch, *, whole_numbers: bool
) -> Iterator[DrawnRoom]:
    monkeypatch.setattr(
        "ledfx.devices.dummy.DummyDevice.TAKES_WHOLE_NUMBERS", whole_numbers
    )
    monkeypatch.setattr("ledfx.virtuals.FINISHED_FROM_LEDS", PIXELS)
    yield from drawn_room(monkeypatch, pixels=PIXELS)


def went_the_short_way(room: DrawnRoom) -> bool:
    return room.core.devices.get("lamp")._pixels.dtype == np.uint8


def next_frame(room: DrawnRoom) -> Frame:
    room.take_frames()
    room.draw(1 / 60)
    return room.take_frames()[-1]


def frames_of(
    effect_type: str, monkeypatch: pytest.MonkeyPatch, *, short: bool
) -> list[Frame]:
    """What the light is sent, with the same music, clock and chances each time."""
    random.seed(1)
    np.random.seed(1)
    seeded = np.random.default_rng
    monkeypatch.setattr(np.random, "RandomState", SameEachTime)
    monkeypatch.setattr(np.random, "default_rng", lambda seed=0: seeded(seed))
    making = room_that_takes(monkeypatch, whole_numbers=short)
    room = next(making)
    now = room.loop.time
    monkeypatch.setattr(timeit, "default_timer", now)
    for clock in ("time", "monotonic", "perf_counter"):
        monkeypatch.setattr(time, clock, now)
    monkeypatch.setattr(MetroEffect, "start_time", now(), raising=False)
    player = Player()
    monkeypatch.setattr(player.source, "volume", player.volume)
    monkeypatch.setattr(player.source, "_audio_stream_active", True, raising=False)
    service = room.core.audio_service
    monkeypatch.setattr(type(service), "min_volume", property(lambda _service: 0.2))
    monkeypatch.setattr(service, "tempo_bpm", lambda: 120.0)
    light = room.core.virtuals.get_or_raise(STRIP)
    light.replace_config(light.config.model_copy(update={"rows": 16}))
    light.take_transition("None", 0)
    light.replace_config(light.config.model_copy(update={"max_brightness": 0.7}))
    room.core.virtuals.set_effect(STRIP, effect_type, cfg({}))
    effect = light.active_effect
    assert effect is not None
    if isinstance(effect, AudioReactiveEffect):
        effect.audio = player.source
    frames = []
    for number, block in zip(range(FRAMES), music(), strict=False):
        random.seed(number)
        np.random.seed(number)
        player.play(block, level=float(np.abs(block).max()))
        if isinstance(effect, AudioReactiveEffect):
            effect._audio_data_updated()
        frames.append(next_frame(room))
        assert went_the_short_way(room) is short or number == 0
    next(making, None)
    return frames


@pytest.mark.parametrize("effect_type", effect_types())
def test_an_effect_looks_the_same_both_ways(
    effect_type: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        long = frames_of(effect_type, patch, short=False)
    with monkeypatch.context() as patch:
        short = frames_of(effect_type, patch, short=True)

    # Senders cut off what is behind the point.
    apart = np.abs(np.floor(long) - short)
    assert apart.max() <= 1


def flash(light: Virtual) -> None:
    assert light.add_oneshot(Flash([0, 0, 255], 0, 60_000, 0, 1))


def wash(light: Virtual) -> None:
    light.set_dmx_wash((80, 40, 20))


def pad(light: Virtual) -> None:
    light.set_color_override("#00ffff")


def calibration(light: Virtual) -> None:
    light.set_calibration(True)


def offset(light: Virtual) -> None:
    light.replace_config(light.config.model_copy(update={"center_offset": 1}))


def fade_out(light: Virtual) -> None:
    light.take_transition("Add", 1)
    light.fade_out(Virtual.deactivate)


def change_of_effect(light: Virtual) -> None:
    light.take_transition("Add", 1)
    light._ledfx.virtuals.set_effect(STRIP, "single_color", cfg({"color": "#0000ff"}))


@pytest.mark.parametrize(
    "layer", [flash, wash, pad, calibration, offset, fade_out, change_of_effect]
)
def test_a_layer_over_the_effect_shows(
    room: DrawnRoom, light: Virtual, layer: Callable[[Virtual], None]
) -> None:
    pixels = np.zeros((PIXELS, 3))
    pixels[0] = [255, 0, 0]  # so that an offset shows
    effect = light.active_effect
    assert effect is not None
    draw = effect.render

    def draw_one_pixel() -> None:
        draw()
        effect.pixels = pixels

    effect.render = draw_one_pixel
    plain = next_frame(room)
    assert went_the_short_way(room)

    layer(light)

    assert not np.array_equal(next_frame(room), plain)
    assert not went_the_short_way(room)


def test_a_copied_picture_is_stretched_with_its_fractions(
    room: DrawnRoom, light: Virtual
) -> None:
    light.replace_config(light.config.model_copy(update={"mapping": "copy"}))

    next_frame(room)

    assert not went_the_short_way(room)


def test_whoever_reads_a_frame_gets_fractions(
    room: DrawnRoom, light: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    """They get one kind of frame from every light."""
    updates: list[NDArray[np.generic]] = []

    def note(event: Event) -> None:
        if isinstance(event, VirtualUpdateEvent):
            updates.append(event.pixels)

    monkeypatch.setattr(room.core.events, "has_listeners", MagicMock(return_value=True))
    monkeypatch.setattr(room.core.events, "fire_event", note)
    next_frame(room)
    assert went_the_short_way(room)

    assert light.assembled_frame is not None
    assert light.assembled_frame.dtype == np.float64
    shown = light.shown_frame()
    assert shown is not None and shown.dtype == np.float64
    assert updates[-1].dtype == np.float64


def test_the_first_look_at_a_dimmed_light_is_close(
    room: DrawnRoom, light: Virtual
) -> None:
    """It was drawn before anybody read it: its main brightness is taken out again."""
    room.core.virtuals.set_effect(STRIP, "single_color", cfg({"color": "#0a64c8"}))
    room.draw(2)
    room.core.config.global_brightness = 0.5
    next_frame(room)
    assert went_the_short_way(room)

    first = light.undimmed_frame

    assert first is not None
    np.testing.assert_allclose(first[0], [10, 100, 200], atol=2)


def test_a_light_that_is_read_keeps_its_fractions(
    room: DrawnRoom, light: Virtual
) -> None:
    """Another light shows it as it is without the main brightness."""
    room.core.config.global_brightness = 0.1
    room.core.virtuals.set_effect(STRIP, "single_color", cfg({"color": "#0a141f"}))
    room.draw(2)
    assert went_the_short_way(room)
    first = light.undimmed_frame
    assert first is not None and first.dtype == np.float64

    room.draw(1 / 60)

    assert light.undimmed_frame is not None
    np.testing.assert_allclose(light.undimmed_frame[0], [10, 20, 31])

    room.draw(READ_WITHIN_S + 0.1)
    assert went_the_short_way(room)


@pytest.mark.parametrize("name", ["assembled_frame", "undimmed_frame"])
def test_whoever_reads_a_frame_is_noted(
    room: DrawnRoom, light: Virtual, name: str
) -> None:
    next_frame(room)
    assert went_the_short_way(room)

    getattr(light, name)
    next_frame(room)

    assert not went_the_short_way(room)


def test_a_finished_frame_that_was_left_behind_says_nothing_of_the_next_ones_brightness(
    room: DrawnRoom, light: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    next_frame(room)
    assert went_the_short_way(room)
    effect = light.active_effect
    assert isinstance(effect, Effect)
    finish = effect.finished_frame
    brightness = light._dimmed_by = 0.5

    def hang_until_left_behind(dimmed: float) -> NDArray[np.uint8] | None:
        light.lock = threading.Lock()  # as Virtual._leave_frame_behind
        return finish(dimmed)

    monkeypatch.setattr(effect, "finished_frame", hang_until_left_behind)

    assert light.assemble_frame() is not None

    assert light._dimmed_by == brightness


def test_a_small_light_goes_the_long_way(
    room: DrawnRoom, light: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    """There, the short way would cost more than it saves."""
    monkeypatch.setattr("ledfx.virtuals.FINISHED_FROM_LEDS", PIXELS + 1)
    light.invalidate_cached_props()

    next_frame(room)

    assert not went_the_short_way(room)


@BaseRegistry.no_registration
class OwnPixels(SingleColorEffect):
    """As an extension may have it."""

    @override
    def get_pixels(self) -> NDArray[np.floating] | None:
        return np.full((PIXELS, 3), 7.0)


def test_an_effects_own_get_pixels_is_asked(
    room: DrawnRoom, light: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    effect = light.active_effect
    assert isinstance(effect, Effect)
    monkeypatch.setattr(effect, "__class__", OwnPixels)

    np.testing.assert_array_equal(next_frame(room), np.full((PIXELS, 3), 7.0))


def test_a_frame_that_was_handed_over_stays_as_it_is(
    room: DrawnRoom, light: Virtual
) -> None:
    next_frame(room)
    device = room.core.devices.get("lamp")
    frame = device._pixels
    assert went_the_short_way(room) and not frame.flags.writeable

    device.turn_pixels_black_of(light.id)

    assert not device.shown_frame().any()
    np.testing.assert_array_equal(frame, np.tile([255, 0, 0], (PIXELS, 1)))


def test_two_lights_on_a_device_each_show_their_part(room: DrawnRoom) -> None:
    virtuals = room.core.virtuals
    half = PIXELS // 2
    virtuals.set_segments(STRIP, [Segment("lamp", 0, half - 1, False)])
    room.add_light("other", ["lamp", half, PIXELS - 1, False])
    virtuals.set_effect("other", "single_color", cfg({"color": "#0000ff"}))
    room.draw(0.5)

    shown = room.core.devices.get("lamp").shown_frame()

    np.testing.assert_array_equal(shown[:half], np.tile([255, 0, 0], (half, 1)))
    np.testing.assert_array_equal(shown[half:], np.tile([0, 0, 255], (half, 1)))
