"""Twinklefox: how many pixels are lit, and what sound does to them."""

from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx.effects.audio import AudioAnalysisSource, AudioReactiveEffect
from ledfx.effects.twinklefox import Twinklefox
from tests.test_utilities.fake_ledfx import fake_ledfx

FRAME = 1 / 60
POWER_FUNCS = AudioReactiveEffect.POWER_FUNCS_MAPPING


@pytest.fixture(autouse=True)
def _same_random_numbers_each_time() -> None:
    np.random.seed(0)


def _twinklefox(pixels: int = 5000, **config: object) -> Twinklefox:
    effect = Twinklefox(fake_ledfx(), config)
    effect.pixels = np.zeros((pixels, 3))
    effect.on_activate(pixels)
    # The same clock in every run: how a frame's time rounds depends on how
    # far the clock has run, so the real one makes runs differ.
    effect.last_time = effect.now = 0.0
    return effect


def _render(
    effect: Twinklefox, seconds: float = FRAME, sound: dict[str, float] | None = None
) -> None:
    """Render frames, each with a block of audio if sound is given: how loud
    each frequency range is, and 0 for those left out."""
    audio = MagicMock(spec=AudioAnalysisSource)
    for name, power_func in POWER_FUNCS.items():
        getattr(audio, power_func).return_value = (sound or {}).get(name, 0.0)
    for _ in range(round(seconds / FRAME)):
        if sound is not None:
            effect.audio_data_updated(audio)
        effect.now += FRAME
        effect.render()


def _lows(level: float) -> dict[str, float]:
    return {"Lows (beat+bass)": level}


def _lit_share(effect: Twinklefox) -> float:
    assert effect.hsv_array is not None
    return float((effect.hsv_array[:, 2] > 0.0).mean())


def _phase_step(effect: Twinklefox, sound: dict[str, float] | None = None) -> float:
    """How far one frame takes a pixel of the lowest speed."""
    effect.phase[:] = 0.1
    effect.speed_modifier[:] = 1.0
    _render(effect, sound=sound)
    return float(effect.phase[0]) - 0.1


@pytest.mark.parametrize("density", [0.1, 0.5, 1.0])
def test_density_is_the_share_of_lit_pixels_without_sound(density: float) -> None:
    effect = _twinklefox(density=density, speed=1.0)
    _render(effect)
    assert _lit_share(effect) == pytest.approx(density, abs=0.03)
    _render(effect, seconds=3)
    assert _lit_share(effect) == pytest.approx(density, abs=0.03)


@pytest.mark.parametrize(("old", "new"), [(0.3, 0.1), (1.0, 0.3), (0.05, 0.5)])
def test_a_new_density_shows_at_once_and_stays(old: float, new: float) -> None:
    effect = _twinklefox(density=old, speed=1.0)
    _render(effect, seconds=1)
    effect.update_config({"density": new})
    _render(effect)
    assert _lit_share(effect) == pytest.approx(new, abs=0.05)
    for _ in range(12):
        _render(effect, seconds=0.25)
        assert _lit_share(effect) == pytest.approx(new, abs=0.1)


def test_the_twinkles_stay_spread_out_after_a_pause() -> None:
    effect = _twinklefox()
    _render(effect, seconds=1)
    effect.now += 45
    for _ in range(5):
        _render(effect, seconds=1)
        assert _lit_share(effect) == pytest.approx(0.3, abs=0.06)


def test_the_loudest_sound_lights_every_dark_pixel() -> None:
    effect = _twinklefox(density_reactivity=1.0)
    _render(effect, seconds=1, sound=_lows(1.0))
    assert (effect.phase <= 1.001).all()


def test_a_beat_starts_the_dark_pixels_at_the_start_of_their_twinkle() -> None:
    effect = _twinklefox(density_reactivity=1.0)
    effect.phase[:] = 2.5
    _render(effect, sound=_lows(1.0))
    assert (effect.phase < 0.1).all()


@pytest.mark.parametrize("level", [0.6, 1.0])
def test_loud_sound_at_the_fastest_settings_keeps_the_strip_lit(level: float) -> None:
    effect = _twinklefox(speed=1.0, speed_reactivity=1.0, density_reactivity=0.0)
    _render(effect, seconds=1, sound=_lows(level))
    # Not exactly 0.3: a frame's step is about as long as a whole cycle.
    assert _lit_share(effect) == pytest.approx(0.3, abs=0.08)


def test_without_reactivity_sound_changes_nothing() -> None:
    def pixels_after(sound: dict[str, float] | None) -> np.ndarray:
        np.random.seed(1)
        effect = _twinklefox(speed=1.0, speed_reactivity=0.0, density_reactivity=0.0)
        _render(effect, seconds=1, sound=sound)
        assert effect.pixels is not None
        return effect.pixels

    np.testing.assert_array_equal(pixels_after(_lows(1.0)), pixels_after(None))


@pytest.mark.parametrize("frequency_range", POWER_FUNCS)
def test_sound_in_the_chosen_range_speeds_the_twinkles_up(frequency_range: str) -> None:
    effect = _twinklefox(frequency_range=frequency_range)
    quiet = _phase_step(effect)
    others = dict.fromkeys(POWER_FUNCS, 1.0) | {frequency_range: 0.0}
    assert _phase_step(effect, sound=others) == pytest.approx(quiet)
    assert _phase_step(effect, sound={frequency_range: 1.0}) > 1.1 * quiet


def test_twinklefox_twinkles_as_fast() -> None:
    """At any frame rate."""

    def phase_after_a_fifth(frame_rate: int) -> float:
        effect = _twinklefox(pixels=1)
        effect.phase[:] = 0.1
        effect.speed_modifier[:] = 1.0
        for _ in range(frame_rate // 5):
            effect.now += 1 / frame_rate
            effect.render()
        return float(effect.phase[0])

    slow, fast = phase_after_a_fifth(30), phase_after_a_fifth(120)
    assert slow > 0.1
    assert slow == pytest.approx(fast)


def test_the_last_sound_is_forgotten_once_the_audio_stops() -> None:
    effect = _twinklefox()
    quiet = _phase_step(effect)
    _render(effect, seconds=1, sound=_lows(1.0))
    assert _phase_step(effect) > 1.1 * quiet
    _render(effect, seconds=1)
    assert _phase_step(effect) == pytest.approx(quiet)


def test_the_speed_setting_speeds_the_twinkles_up() -> None:
    slow, fast = _twinklefox(speed=0.5), _twinklefox(speed=1.0)
    assert _phase_step(fast) == pytest.approx(8 * _phase_step(slow))


def test_each_twinkle_gets_its_own_speed_and_color() -> None:
    effect = _twinklefox(speed=1.0, density=1.0)
    speeds, hues = effect.speed_modifier.copy(), effect.hue.copy()
    _render(effect, seconds=1)  # longer than the slowest twinkle
    for before, after in ((speeds, effect.speed_modifier), (hues, effect.hue)):
        assert len(np.unique(after)) > 0.99 * len(after)
        assert (after != before).all()


@pytest.mark.parametrize(
    ("phase_peak", "brightness"),
    [(0.0, [1.0, 0.5, 0.0]), (0.5, [0.0, 1.0, 0.0]), (1.0, [0.0, 0.5, 0.0])],
)
@pytest.mark.filterwarnings("error")
def test_a_twinkle_is_brightest_at_its_peak(
    phase_peak: float, brightness: list[float]
) -> None:
    effect = _twinklefox(pixels=3, phase_peak=phase_peak)
    effect.speed_modifier[:] = 0.0
    effect.phase[:] = [0.0, 0.5, 1.5]
    effect.render_hsv()
    assert effect.hsv_array is not None
    np.testing.assert_allclose(effect.hsv_array[:, 2], brightness)


@pytest.mark.parametrize("pixels", [1, 2, 3])
def test_a_short_strip_renders(pixels: int) -> None:
    effect = _twinklefox(pixels=pixels, density=1.0, speed=1.0)
    _render(effect, seconds=1)
    assert effect.pixels is not None
    assert effect.pixels.shape == (pixels, 3)
    assert np.isfinite(effect.pixels).all()
