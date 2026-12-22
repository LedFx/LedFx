"""A matrix effect moves as fast on a light with a low frame rate as on one with a
high one. Each test lets an effect run on its own from a known state."""

import timeit
from collections.abc import Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest
from PIL import Image

from ledfx.configuration.fields import VirtualIdStr
from ledfx.effects import USUAL_FRAME_RATE, Effect
from ledfx.effects.equalizer2d import Equalizer2d
from ledfx.effects.game_of_life import GameOfLifeVisualiser
from ledfx.effects.imagespin import Imagespin
from ledfx.effects.plasmawled import Plasmawled
from ledfx.effects.soap2d import MOST_SMEAR_SECONDS, Soap2D
from ledfx.effects.texter2d import Texter2d
from tests.test_utilities.virtuals_core import cfg, running_core

MATRIX = VirtualIdStr("matrix")
SLOW, USUAL, FAST = 31, 62, 124


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def _effect(ledfx: MagicMock, effect_type: str, **config: object) -> Effect:
    effect = ledfx.virtuals.set_effect(MATRIX, effect_type, cfg(config)).active_effect
    assert effect is not None
    effect.passed = 1 / USUAL_FRAME_RATE
    effect.render()  # the first frame sets the effect up
    return effect


def _draw_a_second(effect: Effect, frame_rate: int) -> None:
    for _ in range(frame_rate):
        effect.passed = 1 / frame_rate
        effect.render()


def test_the_ring_of_the_equalizer_spins_as_fast(ledfx: MagicMock) -> None:
    def spun(frame_rate: int) -> float:
        effect = _effect(ledfx, "equalizer2d", ring=True, spin=True)
        assert isinstance(effect, Equalizer2d)
        effect.spin_value = 0.0
        effect.impulse = 2.0
        _draw_a_second(effect, frame_rate)
        return effect.spin_value

    assert [spun(SLOW), spun(USUAL), spun(FAST)] == pytest.approx([124.0] * 3)


def test_the_peaks_of_the_equalizer_fall_as_fast(ledfx: MagicMock) -> None:
    def peak(frame_rate: int) -> float:
        effect = _effect(ledfx, "equalizer2d", peak_marks=True, peak_decay=0.02)
        assert isinstance(effect, Equalizer2d)
        effect.r = np.ones(effect.pixel_count)
        _draw_a_second(effect, frame_rate)
        effect.r = np.zeros(effect.pixel_count)
        _draw_a_second(effect, frame_rate)
        return float(effect.peaks[0])

    usual = peak(USUAL)
    assert 0.1 < usual < 0.9
    assert [peak(SLOW), peak(FAST)] == pytest.approx([usual, usual])


def test_plasma_wled_flows_as_fast_with_the_music(ledfx: MagicMock) -> None:
    def flowed(frame_rate: int) -> float:
        effect = _effect(ledfx, "plasmawled", speed_multiplication=1.0)
        assert isinstance(effect, Plasmawled)
        effect.time_modifier = 0
        effect.speedb = 0.1
        _draw_a_second(effect, frame_rate)
        return effect.time_modifier

    assert [flowed(SLOW), flowed(USUAL), flowed(FAST)] == pytest.approx([6.2] * 3)


def test_an_image_spins_as_fast(ledfx: MagicMock) -> None:
    def spun(frame_rate: int) -> float:
        effect = _effect(ledfx, "imagespin", spin=True)
        assert isinstance(effect, Imagespin)
        effect.bass_image = Image.new("RGBA", (8, 8), "white")
        effect.spin = 0.0
        effect.bar = 1
        _draw_a_second(effect, frame_rate)
        return effect.spin

    assert [spun(SLOW), spun(USUAL), spun(FAST)] == pytest.approx([62.0] * 3)


def test_the_spokes_of_texter_spin_as_fast(ledfx: MagicMock) -> None:
    def spun(frame_rate: int) -> float:
        effect = _effect(ledfx, "texter2d", text="one two", text_effect="Spokes")
        assert isinstance(effect, Texter2d)
        effect.spoke_spin = 0.0
        effect.lows_impulse = 1.0
        effect.multiplier = 1.0
        _draw_a_second(effect, frame_rate)
        return effect.spoke_spin

    assert [spun(SLOW), spun(USUAL), spun(FAST)] == pytest.approx([0.62] * 3)


def _smears_in_a_second(
    effect: Soap2D,
    frame_rate: int,
    monkeypatch: pytest.MonkeyPatch,
    seconds_each: float = 0.001,
) -> int:
    """How often Soap smears its picture along the rows, on a clock that only the
    smears move."""
    now = 1000.0
    smear = effect._smear_axis_signed_oob
    along_rows = 0

    def counted(*args: np.ndarray, axis: int) -> np.ndarray:
        nonlocal along_rows, now
        if axis == 1:
            along_rows += 1
            now += seconds_each
        return smear(*args, axis=axis)

    monkeypatch.setattr(timeit, "default_timer", lambda: now)
    monkeypatch.setattr(effect, "_smear_axis_signed_oob", counted)
    # Not what the first frame took on this machine.
    effect._smear_seconds = seconds_each
    _draw_a_second(effect, frame_rate)
    return along_rows


@pytest.mark.parametrize("frame_rate", [10, SLOW, USUAL, FAST])
def test_soap_smears_as_often(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, frame_rate: int
) -> None:
    effect = _effect(ledfx, "soap2d")
    assert isinstance(effect, Soap2D)
    assert _smears_in_a_second(effect, frame_rate, monkeypatch) == pytest.approx(
        62, abs=1
    )


@pytest.mark.parametrize(
    ("seconds_each", "a_frame"),
    [(MOST_SMEAR_SECONDS / 3.5, 3), (MOST_SMEAR_SECONDS / 1.5, 1), (0.1, 1)],
)
def test_soap_catches_up_only_as_far_as_it_has_time(
    ledfx: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    seconds_each: float,
    a_frame: int,
) -> None:
    """On a busy machine, more smears made each frame later still."""
    effect = _effect(ledfx, "soap2d")
    assert isinstance(effect, Soap2D)
    smears = _smears_in_a_second(effect, 5, monkeypatch, seconds_each)
    assert smears == 5 * a_frame


def test_a_late_first_frame_of_soap_smears_once(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """How long a smear takes is not known yet."""
    effect = ledfx.virtuals.set_effect(MATRIX, "soap2d", cfg({})).active_effect
    assert isinstance(effect, Soap2D)
    smear = MagicMock(side_effect=effect._smear_axis_signed_oob)
    monkeypatch.setattr(effect, "_smear_axis_signed_oob", smear)
    effect.passed = 0.2
    effect.render()
    assert smear.call_count == 2  # along the rows, then the columns


def test_soap_measures_how_long_a_smear_takes(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    effect = _effect(ledfx, "soap2d")
    assert isinstance(effect, Soap2D)
    # Each reading of the clock is 0.3 seconds after the one before.
    monkeypatch.setattr(timeit, "default_timer", MagicMock(side_effect=[1.0, 1.3]))
    monkeypatch.setattr(effect, "whole_steps", lambda: 3)
    effect._smear_seconds = 0.0
    effect.render()
    assert effect._smear_seconds == pytest.approx(0.1)

    # A frame without a smear measures nothing.
    monkeypatch.setattr(timeit, "default_timer", lambda: 2.0)
    monkeypatch.setattr(effect, "whole_steps", lambda: 0)
    effect.render()
    assert effect._smear_seconds == pytest.approx(0.1)


def test_the_noise_of_soap_follows_as_fast(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    effect = _effect(ledfx, "soap2d")
    assert isinstance(effect, Soap2D)
    effect._smear_seconds = 0.0
    shape = (effect.r_height, effect.r_width)
    monkeypatch.setattr(
        effect, "_gen_noise_field01", MagicMock(return_value=np.ones(shape))
    )
    effect._noise = np.zeros(shape)
    effect.passed = 2 / USUAL_FRAME_RATE
    effect.render()
    np.testing.assert_allclose(effect._noise, 0.75)


@pytest.mark.parametrize("impulse", [0.2, 1.0])
def test_the_game_of_life_lives_as_fast(ledfx: MagicMock, impulse: float) -> None:
    def steps_in_ten_seconds(frame_rate: int) -> int:
        effect = _effect(ledfx, "game_of_life", base_game_speed=20)
        assert isinstance(effect, GameOfLifeVisualiser)
        effect.game = MagicMock()
        effect.impulse = impulse
        effect.last_game_step = 0.0
        effect.passed = 1 / frame_rate
        for frame in range(1, 10 * frame_rate + 1):
            effect.step_board_if_time_elapsed(frame / frame_rate)
        return effect.game.step_board.call_count

    steps = [steps_in_ten_seconds(SLOW), steps_in_ten_seconds(FAST)]
    assert steps == pytest.approx([200 * impulse] * 2, abs=1)


def test_the_game_of_life_stands_still_without_bass(ledfx: MagicMock) -> None:
    effect = _effect(ledfx, "game_of_life")
    assert isinstance(effect, GameOfLifeVisualiser)
    effect.game = MagicMock()
    effect.impulse = 0.0
    effect.last_game_step = 0.0
    effect.step_board_if_time_elapsed(60.0)
    effect.game.step_board.assert_not_called()


def test_the_game_of_life_makes_up_for_no_silence(ledfx: MagicMock) -> None:
    effect = _effect(ledfx, "game_of_life", base_game_speed=20)
    assert isinstance(effect, GameOfLifeVisualiser)
    effect.game = MagicMock()
    effect.passed = 1 / FAST
    effect.last_game_step = 0.0
    effect.impulse = 1.0
    for frame in range(10):
        effect.step_board_if_time_elapsed(60.0 + frame / FAST)
    # In 0.07 seconds, at 20 a second: one, and the one that was due.
    assert effect.game.step_board.call_count == 2
