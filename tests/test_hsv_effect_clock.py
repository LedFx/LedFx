"""How an HSV effect moves with time and with the bass, and what its hues become."""

import math
from itertools import pairwise
from typing import TypeVar
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.effects.crawler import Crawler
from ledfx.effects.energy2 import Energy2
from ledfx.effects.glitch import Glitch
from ledfx.effects.hsv_effect import CATCH_UP_SECONDS, LOOP_SECONDS, HSVEffect
from ledfx.effects.lava_lamp import Lavalamp
from ledfx.effects.lows_clock import LONGEST_BLOCK_SECONDS, LowsClock
from ledfx.effects.marching import Marching
from ledfx.effects.melt import Melt
from ledfx.effects.melt_and_sparkle import MeltSparkle
from tests.test_utilities.fake_ledfx import fake_ledfx

EffectT = TypeVar("EffectT", bound=HSVEffect)

FRAME = 1 / 60
BLOCK = 1 / 60
A_DAY = 24 * 3600.0
FOLLOW_THE_BASS = [Crawler, Glitch, Lavalamp, Melt]


def started(
    effect_type: type[EffectT], now: float, pixels: int = 30, **config: object
) -> EffectT:
    """An effect that is activated when its clock says now."""
    effect = effect_type(fake_ledfx(), config)
    effect.pixels = np.zeros((pixels, 3))
    HSVEffect.on_activate(effect, pixels)
    effect.on_activate(pixels)
    effect._drawn_at = effect.now = now
    return effect


def draw(effect: HSVEffect, seconds: float = FRAME) -> None:
    effect.now += seconds
    effect.render()


def steps_of_next_frame(effect: HSVEffect) -> dict[str, float]:
    """How far a frame moves each sawtooth, the short way around."""
    before = positions(effect)
    draw(effect)
    return {
        name: abs(apart(position, before[name]))
        for name, position in positions(effect).items()
    }


def positions(effect: HSVEffect) -> dict[str, float]:
    return {name: saw.position for name, saw in effect._sawtooths.items()}


def apart(one: float, other: float) -> float:
    """In loops, the short way around."""
    return (one - other + 0.5) % 1.0 - 0.5


def loud_clock(now: float) -> LowsClock:
    """One that hears the loudest bass from now on."""
    clock = LowsClock()
    clock.hear(1.0, now)
    return clock


@pytest.mark.parametrize("uptime", [100.0, A_DAY], ids=["just started", "after a day"])
@pytest.mark.parametrize("effect_type", FOLLOW_THE_BASS)
def test_the_bass_changes_the_speed_and_makes_no_jump(
    effect_type: type[HSVEffect], uptime: float
) -> None:
    """The jumps grew with the uptime: after a day Crawler was noise."""
    quiet = started(effect_type, now=uptime)
    loud = started(effect_type, now=uptime)
    loud.lows_clock = loud_clock(now=uptime)
    for effect in (quiet, loud):
        draw(effect, seconds=0.0)
    slow, fast = steps_of_next_frame(quiet), steps_of_next_frame(loud)
    assert slow
    # The most that the bass speeds an effect up, at the default settings.
    fastest = 1 + 62 * 0.5 / 0.5
    for name, step in slow.items():
        assert step < fast[name] <= step * fastest * 1.001


def test_a_new_speed_goes_on_from_where_the_effect_is() -> None:
    effect = started(Marching, now=A_DAY, speed=0.1)
    draw(effect)
    effect.update_config({"speed": 0.2})
    assert steps_of_next_frame(effect)["t1"] == pytest.approx(
        FRAME * 0.2 * 20 / LOOP_SECONDS
    )


@pytest.mark.parametrize("effect_type", [*FOLLOW_THE_BASS, Marching])
def test_lights_with_the_same_settings_show_the_same(
    effect_type: type[HSVEffect],
) -> None:
    """At other frame rates, and started at another time: the bass counts once
    for all of them, not in each frame of each."""
    lows = LowsClock()
    end = 1000.0 + 10.0
    lights = [
        (started(effect_type, now=1000.0), 60),
        (started(effect_type, now=1000.005), 40),
        (started(effect_type, now=1007.0), 120),
    ]
    times = [1000.0 + block * BLOCK for block in range(1, round(10 / BLOCK) + 1)]
    frames = [
        (light._drawn_at + frame / rate, light)
        for light, rate in lights
        for frame in range(1, round((end - light._drawn_at) * rate))
    ]
    frames.sort(key=lambda frame: frame[0])
    for heard_at in times:
        while frames and frames[0][0] < heard_at:
            at, light = frames.pop(0)
            light.lows_clock = lows
            draw(light, seconds=at - light.now)
        lows.hear(0.5 + 0.5 * math.sin(5 * heard_at), heard_at)
    for light, _ in lights:
        draw(light, seconds=end - light.now)

    first, *others = [light for light, _ in lights]
    for other in others:
        for name, position in positions(first).items():
            gap = apart(positions(other)[name], position)
            assert gap == pytest.approx(0.0, abs=1e-6), name


@pytest.mark.parametrize("effect_type", [*FOLLOW_THE_BASS, Marching])
def test_lights_are_back_in_step_after_a_change_of_speed(
    effect_type: type[HSVEffect],
) -> None:
    """Each goes on from where it was, and they used to stay apart for good."""
    lights = [started(effect_type, now=A_DAY, speed=speed) for speed in (0.2, 0.6)]
    lows = loud_clock(now=A_DAY)
    for light in lights:
        light.lows_clock = lows
        draw(light)

    lights[0].update_config({"speed": 0.4})
    for light in lights:
        draw(light, seconds=1.0)
    lights[1].update_config({"speed": 0.4})
    for _ in range(round(CATCH_UP_SECONDS / FRAME) + 2):
        for light in lights:
            draw(light)

    one, other = map(positions, lights)
    for name, position in one.items():
        assert apart(position, other[name]) == pytest.approx(0.0, abs=1e-6), name


@pytest.mark.parametrize("effect_type", [Crawler, Glitch, Melt])
def test_a_new_reactivity_makes_no_jump(effect_type: type[HSVEffect]) -> None:
    effect = started(effect_type, now=A_DAY, reactivity=0.2)
    effect.lows_clock = LowsClock()
    for tenth in range(1000, -1, -1):  # the bass was loud for 100 s
        effect.lows_clock.hear(1.0, A_DAY - tenth / 10)
    draw(effect)
    before = steps_of_next_frame(effect)
    effect.update_config({"reactivity": 0.4})
    for name, step in steps_of_next_frame(effect).items():
        # Twice the push, and at most twice the step.
        assert step <= 2.001 * before[name]


def test_a_light_glides_back_in_step() -> None:
    effect = started(Marching, now=A_DAY, speed=0.2)
    draw(effect)
    effect.update_config({"speed": 0.4})
    own_step = FRAME * 0.4 * 20 / LOOP_SECONDS
    for _ in range(round(CATCH_UP_SECONDS / FRAME) + 2):
        # At most half a loop in the time to catch up, half as fast again midway.
        extra = abs(steps_of_next_frame(effect)["t1"] - own_step)
        assert extra <= 1.5 * 0.5 * FRAME / CATCH_UP_SECONDS + 1e-6


def test_lava_that_turns_around_goes_on_from_where_it_is() -> None:
    effect = started(MeltSparkle, now=A_DAY)
    drawn: list[float] = []
    for direction in (1.0, 1.0, -1.0, -1.0, 1.0, 1.0):
        effect._direction = direction
        draw(effect)
        position = positions(effect)["t1"]
        drawn.append((direction * position + effect._turned_at) % 1.0)
    step = FRAME * effect.config.speed * 20 / LOOP_SECONDS
    moved = [apart(later, earlier) for earlier, later in pairwise(drawn)]
    assert moved == pytest.approx([step, step, -step, -step, step])


def test_the_lows_clock_runs_as_fast_as_the_bass_is_loud() -> None:
    clock = loud_clock(now=100.0)
    start = clock.read(100.0)
    assert clock.read(100.0 + BLOCK / 2) - start == pytest.approx(BLOCK / 2)
    clock.hear(1.0, 100.0 + BLOCK)
    assert clock.read(100.0 + BLOCK) - start == pytest.approx(BLOCK)


def test_the_lows_clock_stands_still_without_bass_and_without_audio() -> None:
    clock = LowsClock()
    clock.hear(0.0, 100.0)
    assert clock.read(100.05) == 0.0
    clock = loud_clock(now=100.0)
    stopped = clock.read(100.0 + LONGEST_BLOCK_SECONDS)
    assert clock.read(3700.0) == pytest.approx(stopped)
    clock.hear(1.0, 3700.0)
    assert clock.read(3700.0) == pytest.approx(stopped)


@pytest.mark.parametrize("effect_type", FOLLOW_THE_BASS)
def test_an_effect_takes_the_clock_of_the_audio_it_hears(
    effect_type: type[Crawler | Glitch | Lavalamp | Melt],
) -> None:
    effect = started(effect_type, now=100.0)
    audio = MagicMock(lows_power=MagicMock(return_value=0.5))
    effect.audio_data_updated(audio)
    assert effect.lows_clock in (
        audio.lows_clock.return_value,
        audio.slow_lows_clock.return_value,
    )


@pytest.mark.parametrize("pixels", [1, 2, 3])
def test_a_short_light_shows_every_hue(pixels: int) -> None:
    """The hue of Energy 2 moves through the whole gradient. It used to be
    rounded to as many steps as the light has pixels."""
    effect = started(Energy2, now=0.0, pixels=pixels, speed=1.0)
    colors: set[bytes] = set()
    for _ in range(200):
        effect.now += LOOP_SECONDS / 200
        effect.render()
        assert effect.pixels is not None
        brightest = effect.pixels.max(axis=1, keepdims=True)
        if (brightest > 0).all():
            colors.add(np.round(effect.pixels / brightest * 8).tobytes())
    assert len(colors) > 10
