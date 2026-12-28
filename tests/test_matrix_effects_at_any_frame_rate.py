"""A matrix effect moves as fast on a light with a low frame rate as on one with a
high one. Each test lets an effect run on its own from a known state."""

import timeit
from collections.abc import Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest
from PIL import Image

from ledfx.beat import FRAME_RATES
from ledfx.configuration.fields import VirtualId
from ledfx.effects import STEPS_A_SECOND, USUAL_FRAME_RATE, Effect
from ledfx.effects.equalizer2d import Equalizer2d
from ledfx.effects.game_of_life import GameOfLifeVisualiser
from ledfx.effects.imagespin import Imagespin
from ledfx.effects.plasmawled import Plasmawled
from ledfx.effects.soap2d import MOST_SMEAR_SECONDS, Soap2D
from ledfx.effects.texter2d import Texter2d
from tests.test_utilities.matrix import MatrixEffects, matrix_effects, matrix_of
from tests.test_utilities.virtuals_core import cfg, running_core

MATRIX = VirtualId("matrix")
SLOW, USUAL, FAST = 31, 62, 124


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


@pytest.fixture
def matrix() -> Iterator[MatrixEffects]:
    yield from matrix_effects()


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
    monkeypatch.setattr(effect._virtual, "refresh_rate", frame_rate)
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
        STEPS_A_SECOND, abs=1
    )


@pytest.mark.parametrize("frame_rate", FRAME_RATES)
def test_soap_takes_each_step_that_is_due(
    matrix: MatrixEffects, monkeypatch: pytest.MonkeyPatch, frame_rate: int
) -> None:
    """At 40 frames a second they are one and two in turns, at 24 two and three."""
    monkeypatch.setattr(timeit, "default_timer", lambda: 1000.0)
    effect = matrix.start(Soap2D, 8, 8)
    light = matrix_of(effect)
    light.refresh_rate = frame_rate
    light.frame_at = 1000.0
    effect.whole_steps()
    smear = MagicMock(side_effect=effect._smear_axis_signed_oob)
    monkeypatch.setattr(effect, "_smear_axis_signed_oob", smear)
    effect._smear_seconds = 0.001
    for _ in range(2 * frame_rate):
        light.frame_at += 1 / frame_rate
        effect.passed = 1 / frame_rate
        effect.render()
    assert smear.call_count // 2 == 2 * STEPS_A_SECOND  # rows, then columns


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


def _soaps_on_one_thread(
    matrix: MatrixEffects,
    monkeypatch: pytest.MonkeyPatch,
    lights: int,
    refresh_rate: int,
    *,
    smear: float,
    rest: float,
) -> tuple[float, float]:
    """Frames and smears a second of each of the lights, which one thread draws in
    turn. A frame takes rest seconds, and smear for each of its smears, on a clock
    that only the drawing and its pauses move."""
    now, smears = 1000.0, 0
    monkeypatch.setattr(timeit, "default_timer", lambda: now)

    def start() -> Soap2D:
        effect = matrix.start(Soap2D, 8, 8)
        matrix_of(effect).refresh_rate = refresh_rate
        noise, smeared = effect._gen_noise_field01, effect._smear_axis_signed_oob

        def slow_noise(freq: float) -> np.ndarray:
            nonlocal now
            now += rest
            return noise(freq)

        def slow_smear(*args: np.ndarray, axis: int) -> np.ndarray:
            nonlocal now, smears
            if axis == 1:
                now += smear
                smears += 1
            return smeared(*args, axis=axis)

        monkeypatch.setattr(effect, "_gen_noise_field01", slow_noise)
        monkeypatch.setattr(effect, "_smear_axis_signed_oob", slow_smear)
        return effect

    effects = [start() for _ in range(lights)]
    now += 0.2  # all begin late
    began, rounds = now, 0
    while now < began + 5:
        next_round = now + 1 / refresh_rate
        for effect in effects:
            effect._render()
        now = max(now + 0.001, next_round)
        rounds += 1
    return rounds / (now - began), smears / lights / (now - began)


@pytest.mark.parametrize("refresh_rate", [USUAL, 125])
def test_many_lights_with_soap_do_not_slow_each_other_down(
    matrix: MatrixEffects, monkeypatch: pytest.MonkeyPatch, refresh_rate: int
) -> None:
    """Each made up for the time that the others took, which made all of them later
    still: 20 lights of 128x128 got 3 frames a second."""
    frames, _ = _soaps_on_one_thread(
        matrix, monkeypatch, 20, refresh_rate, smear=0.0014, rest=0.0005
    )
    one_smear_a_frame = 1 / (20 * (0.0014 + 0.0005))
    assert frames > 0.9 * one_smear_a_frame


@pytest.mark.parametrize(
    ("smear", "rest", "smears_a_second"),
    [
        # 77 frames a second at most, of the 125 it is to have.
        pytest.param(0.008, 0.004, STEPS_A_SECOND, id="fast enough to flow"),
        # A frame, and the pause of 1 ms after it.
        pytest.param(0.015, 0.005, 1 / 0.021, id="too slow"),
    ],
)
def test_one_slow_light_with_soap_flows_as_fast_as_it_can(
    matrix: MatrixEffects,
    monkeypatch: pytest.MonkeyPatch,
    smear: float,
    rest: float,
    smears_a_second: float,
) -> None:
    _, smears = _soaps_on_one_thread(
        matrix, monkeypatch, 1, 125, smear=smear, rest=rest
    )
    assert smears == pytest.approx(smears_a_second, rel=0.02)


@pytest.mark.parametrize("refresh_rate", [10, SLOW, USUAL, 125])
def test_soap_on_time_counts_all_the_time_that_passed(
    matrix: MatrixEffects, monkeypatch: pytest.MonkeyPatch, refresh_rate: int
) -> None:
    """Frames that come a little early or late look as if nothing limited them."""
    monkeypatch.setattr(timeit, "default_timer", lambda: 1000.0)  # no smear is slow
    on_time, not_limited = (matrix.start(Soap2D, 8, 8) for _ in range(2))
    matrix_of(on_time).refresh_rate = refresh_rate
    matrix_of(not_limited).refresh_rate = 1
    early_or_late = np.random.default_rng(1).uniform(0.92, 1.08, 2 * refresh_rate)
    for effect in (on_time, not_limited):
        effect.do_once()
        effect._phase = np.zeros(2, dtype=np.float32)
        effect.impulse = 1.0
    for part in early_or_late:
        for effect in (on_time, not_limited):
            effect.passed = part / refresh_rate
            effect.render()
        np.testing.assert_array_equal(on_time._pixels_prev, not_limited._pixels_prev)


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
    monkeypatch.setattr(effect, "whole_steps", MagicMock(return_value=3))
    effect._smear_seconds = 0.0
    effect.render()
    assert effect._smear_seconds == pytest.approx(0.1)

    # A frame without a smear measures nothing.
    monkeypatch.setattr(timeit, "default_timer", lambda: 2.0)
    monkeypatch.setattr(effect, "whole_steps", MagicMock(return_value=0))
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
    monkeypatch.setattr(effect._virtual, "refresh_rate", 30)
    effect.passed = 1 / 30
    effect.render()
    # Half of the way in each usual frame.
    left = 0.5 ** (USUAL_FRAME_RATE / 30)
    np.testing.assert_allclose(effect._noise, 1 - left)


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
