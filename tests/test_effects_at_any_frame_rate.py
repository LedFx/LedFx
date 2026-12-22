"""An effect moves and fades as fast on a light with a low frame rate as on one
with a high one. Each test lets an effect run on its own from a known state."""

from collections.abc import Callable
from typing import TypeVar
from unittest.mock import MagicMock

import numpy as np
from numpy.typing import NDArray

from ledfx.effects import USUAL_FRAME_RATE, Effect
from ledfx.effects.blade_power_plus import BladePowerPlus
from ledfx.effects.energy import EnergyAudioEffect
from ledfx.effects.hsv_effect import HSVEffect
from ledfx.effects.melt_and_sparkle import MeltSparkle
from ledfx.effects.rain import RainAudioEffect
from ledfx.effects.real_strobe import Strobe
from tests.test_utilities.fake_ledfx import fake_ledfx

EffectT = TypeVar("EffectT", bound=Effect)
Pixels = NDArray[np.floating]

PIXELS = 100


def running(effect_type: type[EffectT], **config: object) -> EffectT:
    np.random.seed(0)
    core = fake_ledfx()
    core.audio_service = MagicMock()
    effect = effect_type(core, config)
    effect.activate(MagicMock(effective_pixel_count=PIXELS))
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


def test_energy_follows_the_music_as_fast() -> None:
    def start() -> EnergyAudioEffect:
        effect = running(EnergyAudioEffect, sensitivity=0.3)
        draw(effect, 2, USUAL_FRAME_RATE)
        effect.lows_idx = PIXELS
        return effect

    # Soon, while it still rises.
    pixels = [pixels_of(effect) for effect in after_slow_frames(start, frames=2)]
    assert_alike(pixels, within=0.001)


def test_energy_keeps_a_beat_until_it_draws() -> None:
    """A light that draws less often than audio comes missed beats."""
    effect = running(EnergyAudioEffect, color_cycler=True)
    effect._ledfx.palette = MagicMock()
    effect._ledfx.palette.colors_to_cycle_through.return_value = ["#123456"]
    effect.melbank_thirds = MagicMock(return_value=[np.zeros(8)] * 3)
    for is_beat in (True, False):
        effect.audio_data_updated(
            MagicMock(volume_beat_now=MagicMock(return_value=is_beat))
        )
    draw(effect, 2, USUAL_FRAME_RATE)
    assert effect.color_cycler == 1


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
