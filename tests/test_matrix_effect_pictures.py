"""What matrix effects draw: dark where nothing sounds, the same on any
processor, and in the shape the settings ask for."""

import random
from collections.abc import Iterator
from types import SimpleNamespace

import numpy as np
import pytest

from ledfx.effects.concentric import Concentric
from ledfx.effects.equalizer2d import Equalizer2d
from ledfx.effects.game_of_life import GameOfLifeVisualiser
from ledfx.effects.noise2d import Noise2d
from ledfx.effects.plasmawled import Plasmawled
from ledfx.effects.smoke2d import Smoke2d
from ledfx.effects.waterfall2d import Waterfall
from tests.test_utilities.matrix import (
    MatrixEffects,
    drawn,
    matrix_effects,
    matrix_of,
)


@pytest.fixture
def effects() -> Iterator[MatrixEffects]:
    yield from matrix_effects()


# Equalizer2d

POWER_GRADIENTS = ["Off", "Solid", "Progressive", "Stretch"]


@pytest.mark.parametrize("center", [False, True])
@pytest.mark.parametrize("power_gradient", POWER_GRADIENTS)
def test_a_silent_equalizer_is_dark(
    effects: MatrixEffects, power_gradient: str, center: bool
) -> None:
    effect = effects.start(
        Equalizer2d, 8, 32, power_gradient=power_gradient, center=center
    )
    effect.r = np.zeros(8 * 32)

    assert not drawn(effect).any()


@pytest.mark.parametrize("power_gradient", POWER_GRADIENTS)
@pytest.mark.parametrize(("volume", "lit_rows"), [(0.5, 4), (1.0, 8)])
def test_an_equalizer_bar_is_as_tall_as_its_volume(
    effects: MatrixEffects, power_gradient: str, volume: float, lit_rows: int
) -> None:
    effect = effects.start(
        Equalizer2d,
        8,
        32,
        power_gradient=power_gradient,
        gradient="#ffffff",
    )
    effect.r = np.full(8 * 32, volume)

    lit = drawn(effect).any(axis=2).all(axis=1)

    assert lit.tolist() == [False] * (8 - lit_rows) + [True] * lit_rows


@pytest.mark.parametrize("center", [False, True])
@pytest.mark.parametrize("power_gradient", POWER_GRADIENTS)
def test_an_equalizer_bar_on_a_strip_is_as_bright_as_its_volume(
    effects: MatrixEffects, power_gradient: str, center: bool
) -> None:
    effect = effects.start(
        Equalizer2d,
        1,
        32,
        power_gradient=power_gradient,
        center=center,
        gradient="#ffffff",
        bands=4,
    )
    effect.r = np.repeat([0.0, 0.2, 0.6, 1.0], 8)

    (row,) = drawn(effect)

    np.testing.assert_allclose(row[:, 0], np.repeat([0, 51, 153, 255], 8), atol=1)


def test_an_equalizer_bar_on_a_strip_grows_out_of_the_background(
    effects: MatrixEffects,
) -> None:
    effect = effects.start(
        Equalizer2d,
        1,
        32,
        gradient="#ff0000",
        background_color="#0000ff",
        background_mode="overwrite",
        bands=4,
    )
    effect.r = np.repeat([0.0, 0.2, 0.6, 1.0], 8)

    (row,) = drawn(effect)

    np.testing.assert_allclose(
        row[::8], [[0, 0, 255], [51, 0, 204], [153, 0, 102], [255, 0, 0]], atol=1
    )


def test_a_silent_equalizer_on_a_strip_leaves_the_test_pattern(
    effects: MatrixEffects,
) -> None:
    effect = effects.start(Equalizer2d, 1, 32, test=True)
    effect.r = np.zeros(32)

    (row,) = drawn(effect)

    assert len(np.unique(row, axis=0)) > 1


@pytest.mark.parametrize(("volume", "bar"), [(0.25, 2), (0.5, 4), (1.0, 8)])
def test_stretch_puts_the_whole_gradient_on_each_equalizer_bar(
    effects: MatrixEffects, volume: float, bar: int
) -> None:
    effect = effects.start(
        Equalizer2d, 8, 32, power_gradient="Stretch", gradient=GREY_RAMP
    )
    effect.r = np.full(8 * 32, volume)

    from_the_bottom = drawn(effect)[::-1, 0]

    whole_gradient = effect.get_gradient_color_vectorized1d(np.linspace(0, 1, bar))
    np.testing.assert_allclose(from_the_bottom[:bar], whole_gradient, atol=1)


# PlasmaWled2d


def test_plasma_looks_the_same_on_any_processor(effects: MatrixEffects) -> None:
    """A float above 255 has no defined uint8: x86 wraps it, ARM takes 255.
    From 2**31 up x86 gives 0, which shows here."""
    effect = effects.start(Plasmawled, 8, 8)
    angles = np.arange(256, dtype=float)
    far_on = 256.0 * 2**30  # after a whole number of turns

    np.testing.assert_array_equal(effect.sin8(angles + far_on), effect.sin8(angles))
    np.testing.assert_array_equal(effect.cos8(angles + far_on), effect.cos8(angles))


def test_plasma_keeps_its_pattern_far_into_the_clock(effects: MatrixEffects) -> None:
    effect = effects.start(Plasmawled, 8, 8, speed_multiplication=0, speed=0)
    drawn(effect)  # lays the matrix out
    # Whole turns of every angle (a, a / 3 and a / 4), after 107 days.
    whole_turns = 256 * 12 * 3_000_000 / 1000

    pictures = []
    for now in (0.0, whole_turns):
        effect.now = now
        effect.draw()
        pictures.append(np.array(effect.matrix))

    np.testing.assert_array_equal(pictures[0], pictures[1])


# Concentric


def test_a_small_gradient_scale_repeats_the_rings(effects: MatrixEffects) -> None:
    effect = effects.start(Concentric, 32, 32, gradient_scale=0.1, idle_speed=0)

    picture = drawn(effect)

    _, pixels_of_a_color = np.unique(picture.reshape(-1, 3), axis=0, return_counts=True)
    assert pixels_of_a_color.max() < 32 * 32 / 10


# Game of Life


def _board_of(effect: GameOfLifeVisualiser, alive: bool) -> None:
    """The game's board, unchanged for as long as it remembers."""
    assert effect.game is not None
    effect.game.board = np.full((8, 8), alive)
    effect.game.board_history.clear()
    for _ in range(effect.history):
        effect.game.board_history.append(effect.game.board.copy())


def test_cells_long_dead_go_dark(effects: MatrixEffects) -> None:
    effect = effects.start(GameOfLifeVisualiser, 8, 8, health_checks="None")
    drawn(effect)
    _board_of(effect, alive=True)
    assert drawn(effect).all()

    _board_of(effect, alive=False)

    assert not drawn(effect).any()


def test_game_of_life_shows_the_background_behind_dead_cells(
    effects: MatrixEffects,
) -> None:
    effect = effects.start(
        GameOfLifeVisualiser,
        8,
        8,
        health_checks="None",
        background_mode="overwrite",
        background_color="#102030",
    )
    drawn(effect)
    _board_of(effect, alive=False)

    assert np.all(drawn(effect) == (0x10, 0x20, 0x30))


# Noise and Smoke

NoiseClass = type[Noise2d] | type[Smoke2d]
GREY_RAMP = "linear-gradient(90deg, #000000 0%, #ffffff 100%)"


def _steps_between_neighbours(
    effects: MatrixEffects, noise: NoiseClass, rows: int, columns: int
) -> tuple[float, float]:
    """The mean change from a pixel to the next one, down and across, over
    pictures from all over the noise."""
    random.seed(1)
    down: list[float] = []
    across: list[float] = []
    for _ in range(20):
        effect = effects.start(noise, rows, columns, gradient=GREY_RAMP)
        picture = drawn(effect)[:, :, 0]
        down.append(np.abs(np.diff(picture, axis=0)).mean() if rows > 1 else 0.0)
        across.append(np.abs(np.diff(picture, axis=1)).mean())
    return float(np.mean(down)), float(np.mean(across))


@pytest.mark.parametrize("noise", [Noise2d, Smoke2d])
def test_noise_keeps_its_shape_on_a_wide_matrix(
    effects: MatrixEffects, noise: NoiseClass
) -> None:
    down, across = _steps_between_neighbours(effects, noise, rows=16, columns=64)

    assert 0.5 < across / down < 2


@pytest.mark.parametrize("noise", [Noise2d, Smoke2d])
def test_noise_on_a_strip_flows_from_pixel_to_pixel(
    effects: MatrixEffects, noise: NoiseClass
) -> None:
    _, across = _steps_between_neighbours(effects, noise, rows=1, columns=100)

    assert across < 10  # of 255


def _some_lows(filtered: bool) -> float:
    return 0.5


@pytest.mark.parametrize("noise", [Noise2d, Smoke2d])
def test_bass_zooms_the_noise_on_a_strip(
    effects: MatrixEffects, noise: NoiseClass
) -> None:
    at_once = {"intensity": 0} if noise is Noise2d else {}
    effect = effects.start(noise, 1, 100, gradient=GREY_RAMP, speed=0, **at_once)
    quiet = drawn(effect)

    effect.audio_data_updated(SimpleNamespace(lows_power=_some_lows))

    assert np.abs(drawn(effect) - quiet).max() > 10


def _somewhere_else(
    effects: MatrixEffects, intensity: int, frame_times: list[float]
) -> np.ndarray:
    """What Noise shows once its place in the noise has jumped, and frames
    that take these times, in seconds, were drawn there."""
    random.seed(1)
    effect = effects.start(
        Noise2d, 16, 16, gradient=GREY_RAMP, speed=0, intensity=intensity
    )
    drawn(effect)
    effect.noise_x += 10
    for seconds in frame_times:
        effect.passed = seconds
        effect.draw()
    return np.array(effect.matrix, dtype=float)


def _difference(picture: np.ndarray, other: np.ndarray) -> float:
    return float(np.abs(picture - other).mean())


def test_noise_keeps_more_of_its_last_picture_at_a_higher_intensity(
    effects: MatrixEffects,
) -> None:
    before = _somewhere_else(effects, 0, [])
    after = _somewhere_else(effects, 0, [1.0])
    moved = _difference(before, after)
    left_to_go = [
        _difference(_somewhere_else(effects, intensity, [1 / 60]), after) / moved
        for intensity in (0, 128, 255)
    ]

    assert left_to_go == pytest.approx([0, 128 / 255, 250 / 255], abs=0.02)


def test_noise_still_moves_at_the_highest_intensity(effects: MatrixEffects) -> None:
    there = _somewhere_else(effects, 0, [1.0])
    after_ten_seconds = _somewhere_else(effects, 255, [1 / 60] * 600)

    np.testing.assert_allclose(after_ten_seconds, there, atol=1)


def test_noise_trails_as_long_at_any_frame_rate(effects: MatrixEffects) -> None:
    at_30_fps = _somewhere_else(effects, 200, [1 / 30] * 3)
    at_60_fps = _somewhere_else(effects, 200, [1 / 60] * 6)

    np.testing.assert_allclose(at_30_fps, at_60_fps, atol=1)


def test_noise_starts_afresh_on_a_matrix_of_another_size(
    effects: MatrixEffects,
) -> None:
    effect = effects.start(Noise2d, 8, 32, intensity=255)
    drawn(effect)
    matrix = matrix_of(effect)
    matrix.config = matrix.config.model_copy(update={"rows": 16})
    effect.set_init()

    assert drawn(effect).shape == (16, 16, 3)


# Waterfall


@pytest.mark.parametrize("center", [False, True])
def test_waterfall_scrolls_no_further_than_its_rows_after_a_pause(
    effects: MatrixEffects, monkeypatch: pytest.MonkeyPatch, center: bool
) -> None:
    effect = effects.start(Waterfall, 8, 8, center=center)
    drawn(effect)
    scrolls = 0
    scroll_name = (
        "scroll_center_history_one_row" if center else "scroll_history_one_row"
    )
    scroll = getattr(effect, scroll_name)

    def count_and_scroll() -> None:
        nonlocal scrolls
        scrolls += 1
        scroll()

    monkeypatch.setattr(effect, scroll_name, count_and_scroll)
    # A picture with something to scroll away
    assert effect.history is not None
    effect.history.paste((255, 0, 0), (0, 0, 8, 8))
    effect.history.paste((0, 0, 255), (0, 3 if center else 0, 8, 5 if center else 1))
    effect.passed = 3600.0

    effect.process_history()

    assert np.all(np.array(effect.history) == (0, 0, 255))
    assert scrolls <= 8
