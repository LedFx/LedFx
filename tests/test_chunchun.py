"""Chunchun: where its birds are, how they move with time and with the sound."""

from types import SimpleNamespace
from typing import cast

import numpy as np
import pytest

from ledfx.effects.audio import AudioAnalysisSource
from ledfx.effects.chunchun import WAVES_A_SECOND, Chunchun
from tests.test_utilities.fake_ledfx import fake_ledfx

A_DAY = 24 * 3600.0


def _effect(pixels: int = 64, **config: object) -> Chunchun:
    effect = Chunchun(fake_ledfx(), {"trail": 0.0, **config})
    effect.pixels = np.zeros((pixels, 3))
    effect.on_activate(pixels)
    return effect


def _hear(effect: Chunchun, power: float) -> None:
    data = SimpleNamespace(lows_power=lambda: power, high_power=lambda: 0.0)
    effect.audio_data_updated(cast(AudioAnalysisSource, data))


def _draw(effect: Chunchun, seconds: float, fps: float = 60.0) -> np.ndarray:
    for _ in range(round(seconds * fps)):
        effect.passed = 1 / fps
        effect.render()
    assert effect.pixels is not None
    return effect.pixels


def _lit(pixels: np.ndarray) -> list[int]:
    return np.flatnonzero(pixels.max(-1) > 0).tolist()


def _birds_of_wled(milliseconds: int, leds: int) -> list[int]:
    """mode_chunchun of WLED v0.14.4 at its default speed and gap, both 128, in its
    whole numbers of 16 bits."""
    counter = milliseconds * (6 + (128 >> 4)) & 0xFFFF
    birds = 2 + (leds >> 3)
    span = (128 << 8) // birds
    places = []
    for _ in range(birds):
        counter = (counter - span) & 0xFFFF
        height = round(32767 * np.sin(2 * np.pi * counter / 65536)) + 0x8000
        places.append(min(height * leds >> 16, leds - 1))
    return places


@pytest.mark.parametrize("leds", [2, 7, 64, 1000])
@pytest.mark.parametrize("seconds", [0.5, 1.0, 3.0])
def test_the_birds_are_where_wled_has_them(leds: int, seconds: float) -> None:
    wled = sorted(set(_birds_of_wled(round(seconds * 1000), leds)))
    lit = _lit(_draw(_effect(leds), seconds))
    # Whole numbers round a little otherwise, so a bird may be one LED further.
    for ours, theirs in ((lit, wled), (wled, lit)):
        assert all(min(abs(led - other) for other in theirs) <= 1 for led in ours)


def test_they_fly_as_far_at_30_and_120_frames_a_second() -> None:
    slow, fast = _effect(), _effect()
    for effect in (slow, fast):
        _hear(effect, 0.4)
    _draw(slow, 2.0, fps=30.0)
    _draw(fast, 2.0, fps=120.0)
    assert slow.wave == pytest.approx(fast.wave)
    assert slow.wave == pytest.approx(2.0 * WAVES_A_SECOND * (1 + 2 * 0.4) % 1.0)


def test_the_trail_goes_out_as_fast_at_30_and_120_frames_a_second() -> None:
    left = []
    for fps in (30.0, 120.0):
        effect = _effect(trail=0.8, gap_size=0.0)
        effect.pixels = np.full((64, 3), 255.0)
        # Away from the birds, which start in the middle.
        left.append(_draw(effect, 0.1, fps)[0, 0])
    assert 0 < left[0] < 255
    assert left[0] == pytest.approx(left[1])


@pytest.mark.parametrize(
    ("gap_size", "lowest", "highest"),
    # From the middle, the first bird flies up past more than 50 LEDs.
    [(0.0, 500, 566), (0.5, 0, 554), (1.0, 0, 999)],
)
def test_the_trail_has_no_gaps_when_a_bird_passes_many_leds(
    gap_size: float, lowest: int, highest: int
) -> None:
    effect = _effect(1000, trail=0.8, gap_size=gap_size, speed=2.0)
    _hear(effect, 1.0)
    lit = _lit(_draw(effect, 1 / 60))
    assert lit == list(range(lit[0], lit[-1] + 1))
    assert (lit[0], lit[-1]) == pytest.approx((lowest, highest), abs=2)


def test_the_light_on_the_way_is_dimmer_the_longer_ago_the_bird_was_there() -> None:
    white = "linear-gradient(90deg, rgb(255, 255, 255) 0%, rgb(255, 255, 255) 100%)"
    effect = _effect(1000, trail=0.5, gap_size=0.0, speed=10.0, gradient=white)
    way = _draw(effect, 1 / 60)
    leds = _lit(way)
    assert len(leds) > 50
    light = way[leds, 0]
    assert (np.diff(light) >= 0).all()
    assert light[0] == pytest.approx(255 * 0.5, rel=0.05)
    assert light[-1] == pytest.approx(255)


def test_the_bird_that_passed_last_colors_the_way() -> None:
    red_to_blue = "linear-gradient(90deg, rgb(255, 0, 0) 0%, rgb(0, 0, 255) 100%)"
    effect = _effect(1000, trail=0.9, gap_size=0.1, speed=10.0, gradient=red_to_blue)
    _hear(effect, 1.0)
    pixels = _draw(effect, 1 / 60)
    way = pixels[_lit(pixels)]
    # They fly up, the red one first, and each passes where the next ones are now.
    assert (np.diff(way[:, 0] / way.sum(-1)) >= -1e-9).all()
    assert way[0, 2] > way[0, 0]
    assert way[-1, 0] > way[-1, 2]


def test_the_sound_makes_them_faster_and_they_do_not_jump() -> None:
    effect = _effect()
    before = effect.wave
    _draw(effect, 1 / 60)
    quiet = effect.wave - before
    _hear(effect, 1.0)
    before = effect.wave
    _draw(effect, 1 / 60)
    assert effect.wave - before == pytest.approx(quiet * 3)  # reactivity 2


def test_they_follow_the_part_of_the_sound_that_is_chosen_or_none() -> None:
    quiet = _effect()
    _draw(quiet, 0.5)
    for config in ({"frequency_range": "High"}, {"reactivity": 0}):
        effect = _effect(64, **config)
        _hear(effect, 1.0)  # only bass
        _draw(effect, 0.5)
        assert effect.wave == pytest.approx(quiet.wave)


def test_each_bird_has_its_color_and_the_last_one_shows() -> None:
    red_to_blue = "linear-gradient(90deg, rgb(255, 0, 0) 0%, rgb(0, 0, 255) 100%)"
    effect = _effect(gradient=red_to_blue, gap_size=0.0)
    pixels = _draw(effect, 1 / 60)
    assert len(_lit(pixels)) == 1  # the whole flock on one LED
    red, _, blue = pixels[_lit(pixels)[0]]
    assert blue > red


def test_one_led_and_a_long_pause_are_no_trouble() -> None:
    assert _lit(_draw(_effect(1), 0.5)) == [0]
    effect = _effect()
    assert _lit(_draw(effect, A_DAY, fps=1 / A_DAY))
