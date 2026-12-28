"""An effect moves and fades as fast on a light with a low frame rate as on one
with a high one. Each test lets an effect run on its own from a known state."""

from collections.abc import Callable
from typing import TypeVar
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.effects import STEPS_A_SECOND, USUAL_FRAME_RATE, Effect
from ledfx.effects.blade_power_plus import BladePowerPlus
from ledfx.effects.energy import EnergyAudioEffect
from ledfx.effects.fire import Fire
from ledfx.effects.hsv_effect import HSVEffect
from ledfx.effects.melt_and_sparkle import MeltSparkle
from ledfx.effects.pitch_spectrum import PitchSpectrumAudioEffect
from ledfx.effects.rain import RainAudioEffect
from ledfx.effects.real_strobe import Strobe
from ledfx.effects.scan_and_flare import ScanAndFlareAudioEffect, Sparkle
from ledfx.effects.scroll import ScrollAudioEffect
from ledfx.effects.waiting import MOST_BLOCKS_WAITING
from ledfx.effects.water import Water
from tests.test_utilities.fake_ledfx import fake_ledfx

EffectT = TypeVar("EffectT", bound=Effect)
Pixels = NDArray[np.floating]

PIXELS = 100


def running(effect_type: type[EffectT], **config: object) -> EffectT:
    np.random.seed(0)
    core = fake_ledfx()
    core.audio_service = MagicMock()
    effect = effect_type(core, config)
    effect.activate(MagicMock(effective_pixel_count=PIXELS, frame_at=None))
    effect.now = 1000.0
    return effect


def draw(effect: Effect, frames: int, frame_rate: float) -> None:
    for _ in range(frames):
        effect.passed = 1 / frame_rate
        effect.now += effect.passed
        effect.render()


def pixels_of(effect: Effect) -> Pixels:
    assert effect.pixels is not None
    return effect.pixels


def brightness_of(effect: HSVEffect) -> Pixels:
    assert effect.hsv_array is not None
    return effect.hsv_array[:, 2]


def after_slow_frames(
    start: Callable[[], EffectT], frames: int = 16
) -> tuple[EffectT, ...]:
    """The effect at 31, 62 and 124 fps, after the time of that many frames of the
    slowest."""
    effects = []
    for frame_rate in (31, 62, 124):
        effect = start()
        draw(effect, frame_rate // 31 * frames, frame_rate)
        effects.append(effect)
    return tuple(effects)


def assert_alike(levels: list[Pixels], within: float) -> None:
    slow, usual, fast = levels
    assert usual.max() > 0
    most = within * float(usual.max())
    np.testing.assert_allclose(slow, usual, atol=most)
    np.testing.assert_allclose(fast, usual, atol=most)


def test_blade_power_plus_fades_as_fast() -> None:
    def start() -> BladePowerPlus:
        effect = running(BladePowerPlus)
        effect.bar = 0.0
        effect.hsv_array = np.ones((PIXELS, 3))
        return effect

    levels = [brightness_of(effect) for effect in after_slow_frames(start)]
    assert_alike(levels, within=0.001)


def test_blade_power_plus_shows_a_short_peak_between_two_frames() -> None:
    """A light that draws less often than audio comes missed it."""
    effect = running(BladePowerPlus, multiplier=0.5, frequency_range="Beat")

    def lit_after(*powers: float) -> int:
        for power in powers:
            effect.audio_data_updated(MagicMock(beat_power=lambda power=power: power))
        effect.hsv_array = np.zeros((PIXELS, 3))
        draw(effect, 1, USUAL_FRAME_RATE)
        return int((brightness_of(effect) == 1).sum())

    assert lit_after(0.2, 0.9, 0.4) == 90
    assert lit_after(0.3) == 30


def test_energy_follows_the_music_as_fast() -> None:
    def start() -> EnergyAudioEffect:
        effect = running(EnergyAudioEffect, sensitivity=0.3)
        draw(effect, 2, USUAL_FRAME_RATE)
        effect.lows_idx = PIXELS
        return effect

    # Soon, while it still rises.
    pixels = [pixels_of(effect) for effect in after_slow_frames(start, frames=2)]
    assert_alike(pixels, within=0.001)


def test_energy_keeps_a_beat_until_it_draws(monkeypatch: pytest.MonkeyPatch) -> None:
    """A light that draws less often than audio comes missed beats."""
    effect = running(EnergyAudioEffect, color_cycler=True)
    effect._ledfx.palette = MagicMock()
    effect._ledfx.palette.colors_to_cycle_through.return_value = ["#123456"]
    monkeypatch.setattr(
        effect, "melbank_thirds", MagicMock(return_value=[np.zeros(8)] * 3)
    )
    for is_beat in (True, False):
        effect.audio_data_updated(
            MagicMock(volume_beat_now=MagicMock(return_value=is_beat))
        )
    draw(effect, 2, USUAL_FRAME_RATE)
    assert effect.color_cycler == 1


def test_fire_burns_as_fast() -> None:
    """The level of the fire, over a time long enough for its chances to even
    out: it was twice as bright at 31 fps as at 62."""

    def level(frame_rate: int) -> float:
        effect = running(Fire)
        total = 0.0
        for _ in range(10 * frame_rate):
            draw(effect, 1, frame_rate)
            total += float(effect.spark_pixels.mean())
        return total / (10 * frame_rate)

    usual = level(62)
    assert level(31) == pytest.approx(usual, rel=0.02)
    assert level(124) == pytest.approx(usual, rel=0.02)


def test_melt_and_sparkle_fades_and_spreads_a_strobe_as_fast() -> None:
    def start() -> MeltSparkle:
        effect = running(MeltSparkle, strobe_decay_rate=0.1, strobe_blur=2.0)
        effect.hsv_array = np.zeros((PIXELS, 3))
        effect.strobe_overlay[40:60] = 1.0
        return effect

    def draw_strobe(frame_rate: int) -> Pixels:
        effect = start()
        for _ in range(frame_rate // 31 * 4):
            effect.passed = 1 / frame_rate
            effect.render_hsv()
        return effect.strobe_overlay

    assert_alike([draw_strobe(31), draw_strobe(62), draw_strobe(124)], within=0.03)


def test_pitch_spectrum_fades_as_fast() -> None:
    def start() -> PitchSpectrumAudioEffect:
        effect = running(PitchSpectrumAudioEffect, fade_rate=0.1)
        effect.avg_midi = 0.0
        effect.filtered_melbank = np.zeros(PIXELS)
        effect.pixels = np.full((PIXELS, 3), 255.0)
        return effect

    pixels = [pixels_of(effect) for effect in after_slow_frames(start)]
    assert_alike(pixels, within=0.001)


def test_a_rain_pulse_fades_as_fast() -> None:
    def start() -> RainAudioEffect:
        effect = running(RainAudioEffect)
        effect.strip_pulse([255, 255, 255])
        return effect

    pulses = [effect.pulse_pixels for effect in after_slow_frames(start)]
    assert_alike(pulses, within=0.001)


def test_the_flashes_of_strobe_fade_as_fast() -> None:
    def start() -> Strobe:
        effect = running(Strobe, strobe_decay_rate=0.1, bass_strobe_decay_rate=0.1)
        effect.strobe_overlay[:] = 255.0
        effect.bass_strobe_overlay[:] = 255.0
        return effect

    effects = after_slow_frames(start)
    assert_alike([effect.strobe_overlay for effect in effects], within=0.001)
    assert_alike([effect.bass_strobe_overlay for effect in effects], within=0.001)


def test_scroll_moves_as_far() -> None:
    def start() -> ScrollAudioEffect:
        effect = running(ScrollAudioEffect, speed=2, decay=1.0)
        effect.intensities = np.ones(3)
        return effect

    lit = [
        np.count_nonzero(pixels_of(effect)[:, 0]) for effect in after_slow_frames(start)
    ]
    assert lit == pytest.approx([64, 64, 64], abs=2)


@pytest.mark.parametrize("speed", [-150.0, -30.0, 30.0, 150.0])
@pytest.mark.parametrize("frame_rate", [31, 62, 124])
def test_a_flare_moves_as_far_both_ways(frame_rate: int, speed: float) -> None:
    """A fraction of a pixel per frame was lost: a slow flare stood still."""
    flare = Sparkle(now=0.0, pos=500, width=5, speed=speed, die_off=1.0)
    for frame in range(1, frame_rate + 1):
        flare.age(frame / frame_rate, 1 / frame_rate, pixel_count=1000)
    # It slows down evenly to a stop.
    assert flare.pos - 500 == pytest.approx(speed / 2, rel=0.05)


def scroll_that_goes_out() -> tuple[Effect, Callable[[], float]]:
    effect = running(ScrollAudioEffect, speed=1, decay=0.97)
    pixels_of(effect)[:] = 100
    return effect, lambda: float(pixels_of(effect)[-1, 0] / 100)


def note_that_goes_out() -> tuple[Effect, Callable[[], float]]:
    effect = running(PitchSpectrumAudioEffect, fade_rate=0.03)
    pixels_of(effect)[:] = 100
    effect.filtered_melbank = np.zeros(PIXELS)
    effect.avg_midi = 0
    return effect, lambda: float(pixels_of(effect)[0, 0] / 100)


def fire_that_goes_out() -> tuple[Effect, Callable[[], float]]:
    effect = running(Fire, speed=0.00001)
    effect.cooling = 0.97
    effect.spark_pixels[:] = 1
    return effect, lambda: float(effect.spark_pixels[-1])


@pytest.mark.parametrize(
    "goes_out", [scroll_that_goes_out, note_that_goes_out, fire_that_goes_out]
)
@pytest.mark.parametrize("frame_rate", [30, 60, 120])
def test_what_fades_in_whole_steps_fades_as_much_in_a_second_as_in_usual_frames(
    goes_out: Callable[[], tuple[Effect, Callable[[], float]]], frame_rate: int
) -> None:
    effect, left = goes_out()
    draw(effect, frame_rate, frame_rate)
    assert left() == pytest.approx(0.97**USUAL_FRAME_RATE, rel=1e-3)


def test_sparks_of_fire_live_as_long_as_in_usual_frames() -> None:
    effect = running(Fire, fade_chance=0.5)
    left = (1 - effect.fade_chance) ** STEPS_A_SECOND
    assert left == pytest.approx((1 - 0.5 / 10) ** USUAL_FRAME_RATE)


def test_water_calms_down_as_much_in_a_second_as_in_usual_frames() -> None:
    effect = running(Water, viscosity=6)
    assert effect._damp_factor is not None
    left = (1 - 1 / effect._damp_factor) ** STEPS_A_SECOND
    assert left == pytest.approx((1 - 1 / 2**6) ** USUAL_FRAME_RATE)


def test_flares_start_as_often() -> None:
    def start() -> ScanAndFlareAudioEffect:
        effect = running(ScanAndFlareAudioEffect, sparkles_max=20, sparkles_time=1.0)
        effect.power = 2.0
        return effect

    def flares_after(seconds: float, frame_rate: int) -> list[float]:
        effect = start()
        draw(effect, round(seconds * frame_rate), frame_rate)
        return sorted(flare.pos for flare in effect.sparkles)

    slow, usual, fast = (flares_after(4 / 30, rate) for rate in (30, 60, 120))
    assert len(slow) == len(usual) == len(fast) == 8


def test_flares_that_start_in_one_frame_are_apart_as_if_each_had_its_own() -> None:
    effect = running(ScanAndFlareAudioEffect, sparkles_max=20, sparkles_time=1.0)
    effect.power = 2.0
    draw(effect, 1, 30)
    first, second = (flare.pos for flare in effect.sparkles)
    speed = effect.sparkles[0].speed
    assert second - first == pytest.approx(speed / STEPS_A_SECOND)


def test_a_long_frame_starts_no_more_flares_than_the_most() -> None:
    effect = running(ScanAndFlareAudioEffect, sparkles_max=3, sparkles_time=1.0)
    effect.power = 2.0
    draw(effect, 1, 5)
    assert len(effect.sparkles) == 3


def test_the_waves_of_water_run_as_far() -> None:
    def start() -> Water:
        effect = running(Water, speed=1, viscosity=6)
        effect._create_drop(50, 8.0)
        return effect

    def width(effect: Water) -> int:
        wet = np.flatnonzero(np.abs(effect._buffer[effect._cur_buffer]) > 1e-9)
        return int(wet.max() - wet.min())

    slow, usual, fast = (width(effect) for effect in after_slow_frames(start))
    assert usual > 30
    assert slow == pytest.approx(usual, abs=3)
    assert fast == pytest.approx(usual, abs=3)


def test_water_takes_the_drops_of_one_block_a_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Drops of two blocks made at once fell into each other."""
    effect = running(Water)
    effect.drops_queue.append([(20, 1.0)])
    effect.drops_queue.append([(60, 1.0)])
    created: list[tuple[int, float, int]] = []
    ripples = 0
    ripple = effect._do_ripple

    def count_ripple(*args: object) -> None:
        nonlocal ripples
        ripples += 1
        ripple(*args)

    def note_drop(position: int, height: float) -> None:
        created.append((position, height, ripples))

    monkeypatch.setattr(effect, "_do_ripple", count_ripple)
    monkeypatch.setattr(effect, "_create_drop", note_drop)
    draw(effect, 1, 31)
    assert created == [(20, 1.0, 1), (60, 1.0, 2)]


@pytest.mark.parametrize(
    ("waiting", "taken"),
    [(3, [0, 1, 2]), (300, list(range(300 - MOST_BLOCKS_WAITING, 300)))],
    ids=["a few", "after a pause of the light"],
)
def test_water_takes_the_newest_blocks_and_leaves_none_waiting(
    monkeypatch: pytest.MonkeyPatch, waiting: int, taken: list[int]
) -> None:
    effect = running(Water)
    for block in range(waiting):
        effect.drops_queue.append([(50, float(block))])
    created: list[int] = []

    def note_drop(position: int, height: float) -> None:
        created.append(int(height))

    monkeypatch.setattr(effect, "_create_drop", note_drop)
    draw(effect, 1, USUAL_FRAME_RATE)
    assert created == taken
    assert not effect.drops_queue
