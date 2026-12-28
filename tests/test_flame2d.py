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
from tests.test_utilities.matrix import MatrixEffects, frame_after, matrix_effects

COLORS = ["#ff0000", "#00ff00", "#0000ff", "#ffffff", "#ff8000", "#102030", "#000000"]


@pytest.fixture
def effects() -> Iterator[MatrixEffects]:
    yield from matrix_effects()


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


# Of the next flame, for each color. Not 0: then flames would come due at whole numbers,
# and a mere rounding would move them to the next frame.
DUE_AT_FIRST = 0.31
# A flame that is this close to its end, in seconds or as a share of the height, may be
# gone a frame sooner or later: that is up to the rounding, which can differ between
# kinds of processors. With this many flames there is always one.
CLOSE_TO_ITS_END = 1e-4


class ParticlesOneByOne:
    """The particles of Flame, each moved and born by itself. The numbers are written
    out, so that changing one of them in Flame shows here too."""

    def __init__(self, rows: int, columns: int, seed: int) -> None:
        self.rows = rows
        self.columns = columns
        self.chances = np.random.default_rng(seed)
        self.particles: list[list[float]] = []
        self.close_to_their_end: list[list[float]] = []
        self.due = [DUE_AT_FIRST] * 3

    def next(self, seconds: float, spawn_rate: float, velocity: float) -> None:
        still_there = []
        self.close_to_their_end = []
        for x, y, age, lifespan, velocity_y, size, phase, group in self.particles:
            age += seconds
            y -= self.rows / velocity_y * seconds
            particle = [x, y, age, lifespan, velocity_y, size, phase, group]
            # They end in different rows, up to 40% below the top
            left = min(lifespan - age, y / self.rows - 0.4 * phase / (2 * np.pi))
            if left > -CLOSE_TO_ITS_END:
                still_there.append(particle)
            if abs(left) <= CLOSE_TO_ITS_END:
                self.close_to_their_end.append(particle)
        self.particles = still_there

        for group in range(3):
            self.due[group] += (
                4 * self.columns * spawn_rate * seconds * (self.rows / 64) ** 0.5
            )
            count = int(self.due[group])
            self.due[group] -= count
            if count == 0:
                continue
            places = self.chances.integers(0, self.columns, size=count, dtype=np.int32)
            lifespans = self.chances.uniform(2, 4, size=count)
            speeds = velocity * self.chances.uniform(0.5, 1.2, size=count)
            sizes = self.chances.integers(1, 4, size=count)
            phases = self.chances.uniform(0, 2 * np.pi, size=count)
            self.particles += [
                [x, self.rows - 1, 0, lifespan, 1 / speed, size, phase, group]
                for x, lifespan, speed, size, phase in zip(
                    places, lifespans, speeds, sizes, phases
                )
            ]


@pytest.mark.parametrize(("rows", "columns"), [(1, 60), (60, 1), (16, 16), (33, 64)])
@pytest.mark.parametrize("velocity", [0.1, 0.3, 1.0])
def test_flames_are_born_rise_and_end_as_if_moved_one_by_one(
    effects: MatrixEffects, rows: int, columns: int, velocity: float
) -> None:
    effect = effects.start(Flame2d, rows, columns, velocity=velocity, spawn_rate=1.0)
    frame_after(effect, 0.0)  # the first frame sets the effect up
    effect.particles = effect.particles[:, :0]
    effect.spawn_accumulator[:] = DUE_AT_FIRST
    effect._rng = np.random.default_rng(1)
    expected = ParticlesOneByOne(rows, columns, seed=1)
    ended = 0
    for frame in range(240):
        seconds = 1 / 60 if frame % 7 else 0.1
        spawn_rate = 1.0 if frame < 120 else 0.25
        effect.spawn_rate = spawn_rate
        effect.passed = seconds
        before = len(expected.particles)

        effect.render()

        expected.next(seconds, spawn_rate, velocity)
        ended += len(expected.particles) < before
        close = np.array(expected.close_to_their_end, np.float32).reshape(-1, 8).T
        wanted = np.array(expected.particles, np.float32).reshape(-1, 8).T
        # No two flames have the same phase
        wanted = wanted[:, ~np.isin(wanted[WOBBLE_PHASE], close[WOBBLE_PHASE])]
        shown = effect.particles
        shown = shown[:, ~np.isin(shown[WOBBLE_PHASE], close[WOBBLE_PHASE])]
        assert shown.shape == wanted.shape
        np.testing.assert_allclose(shown, wanted, rtol=1e-4, atol=1e-3)
    assert ended


def test_flames_whose_color_is_black_wait_for_their_color(
    effects: MatrixEffects,
) -> None:
    effect = effects.start(Flame2d, 16, 16, spawn_rate=1.0)
    effect._rng = np.random.default_rng(16)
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
    effect._rng = np.random.default_rng(64)
    for _ in range(12):
        frame_after(effect, 0.1)

    assert np.bincount(effect.particles[GROUP].astype(int)).tolist() == [
        MOST_PARTICLES,
        MOST_PARTICLES,
    ]
