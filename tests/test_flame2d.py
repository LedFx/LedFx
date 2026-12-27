"""Flame moves, colors and adds up all its particles in a few calls. It shows the same
picture as adding them one by one does, but for rounding."""

import random
from collections.abc import Iterator

import numpy as np
import pytest

from ledfx.color import hsv_to_rgb_vect, parse_color, rgb_to_hsv_vect
from ledfx.effects.flame2d import (
    AGE,
    GROUP,
    LIFESPAN,
    MOST_PARTICLES,
    SIZE,
    WOBBLE_PHASE,
    Flame2d,
    X,
    Y,
)
from tests.test_utilities.matrix import MatrixEffects, drawn, matrix_effects

COLORS = ["#ff0000", "#00ff00", "#0000ff", "#ffffff", "#ff8000", "#102030", "#000000"]


@pytest.fixture
def effects() -> Iterator[MatrixEffects]:
    yield from matrix_effects()


def frame_after(effect: Flame2d, seconds: float) -> np.ndarray:
    """The frame that LedFx draws this long after the one before."""
    effect._last_frame_time -= seconds
    return drawn(effect)


def particles_one_by_one(effect: Flame2d, rows: int, columns: int) -> np.ndarray:
    """The picture of the effect's last frame, with each particle added by itself."""
    config = effect.config
    colors = [
        rgb_to_hsv_vect(np.array(parse_color(color), dtype=float))
        for color in (config.low_band, config.mid_band, config.high_band)
    ]
    picture = np.zeros((rows, columns, 3))
    for particle in effect.particles.T:
        group = int(particle[GROUP])
        hue, saturation, value = colors[group]
        power = (effect.audio_pow[group] - 0.3) * config.intensity * 2.0
        life = particle[AGE] / particle[LIFESPAN]
        wobble = max(1.0, 0.05 * columns) * (1.0 + power * 2.0)
        x = round(
            float(particle[X] + wobble * np.sin(life * 10.0 + particle[WOBBLE_PHASE]))
        )
        y = round(float(rows - (rows - particle[Y]) * (1.0 + power)))
        if not (0 <= x < columns and 0 <= y < rows):
            continue
        [color] = hsv_to_rgb_vect(
            [(hue * (1.0 - life)) % 1.0],
            [saturation * (1.0 - 0.5 * life)],
            [value * (1.0 - life * life)],
        )
        size = int(particle[SIZE])
        picture[y, max(0, x - size) : x + size + 1] += color

    radius = config.blur_amount
    if radius > 0:
        wide = np.pad(picture, ((radius, radius), (radius, radius), (0, 0)), "edge")
        around = range(1, 2 * radius + 1)
        across = np.mean([wide[:, i : i + columns] for i in around], axis=0)
        picture = np.mean([across[i : i + rows] for i in around], axis=0)
    return np.minimum(picture, 255)


def random_settings() -> dict[str, object]:
    return {
        "spawn_rate": random.choice([0.0, 0.5, 1.0]),
        "velocity": random.uniform(0.1, 1.0),
        "intensity": random.random(),
        "blur_amount": random.randint(0, 5),
        "low_band": random.choice(COLORS),
        "mid_band": random.choice(COLORS),
        "high_band": random.choice(COLORS),
    }


@pytest.mark.parametrize(
    ("rows", "columns"), [(1, 1), (1, 60), (60, 1), (7, 13), (16, 16), (33, 64)]
)
def test_the_flames_look_as_if_added_one_by_one(
    effects: MatrixEffects, rows: int, columns: int
) -> None:
    random.seed(rows * columns)
    for _ in range(4):
        effect = effects.start(Flame2d, rows, columns, **random_settings())
        effect._rng = np.random.default_rng(rows * columns)
        for frame in range(60):
            if frame == 40:
                effect.update_config(random_settings())
            effect.audio_pow = np.array(
                [random.random() for _ in range(3)], dtype=np.float32
            )

            shown = frame_after(effect, random.uniform(0.01, 0.1))

            if frame % 4 == 0:
                wanted = particles_one_by_one(effect, rows, columns)
                assert np.abs(shown - wanted).max() < 2  # whole numbers are cut


def test_flames_whose_color_is_black_wait_for_their_color(
    effects: MatrixEffects,
) -> None:
    effect = effects.start(Flame2d, 16, 16, spawn_rate=1.0)
    for _ in range(20):
        frame_after(effect, 0.05)
    lows = effect.particles[:, effect.particles[GROUP] == 0]
    assert lows.shape[1] > 0

    effect.update_config({"low_band": "#000000"})
    for _ in range(5):
        frame_after(effect, 0.05)
    assert not (effect.particles[GROUP] == 0).any()
    assert (effect.particles[GROUP] == 1).any()

    effect.update_config({"low_band": "#ff0000", "spawn_rate": 0.0})
    frame_after(effect, 0.0)
    back = effect.particles[:, effect.particles[GROUP] == 0]
    np.testing.assert_allclose(back[AGE], lows[AGE], atol=0.01)


def test_a_color_has_no_more_particles_than_allowed(effects: MatrixEffects) -> None:
    effect = effects.start(Flame2d, 64, 2048, spawn_rate=1.0, high_band="#000000")
    for _ in range(12):
        frame_after(effect, 0.1)

    assert np.bincount(effect.particles[GROUP].astype(int)).tolist() == [
        MOST_PARTICLES,
        MOST_PARTICLES,
    ]
