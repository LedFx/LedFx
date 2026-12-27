"""Plasma2d works out its waves in a quicker way. It draws the same picture as the
formula of the waves itself, but for rounding."""

from collections.abc import Iterator

import numpy as np
import numpy.typing as npt
import pytest

from ledfx.effects.plasma2d import Plasma2d
from tests.test_utilities.matrix import MatrixEffects, matrix_effects

NINE_STOPS = (
    "linear-gradient(90deg, #7f00ff 0%, #10e0c0 12%, #ff8000 25%, #2050ff 37%, "
    "#f0f010 50%, #c01060 62%, #00ff40 75%, #301080 87%, #ff2020 100%)"
)


@pytest.fixture
def effects() -> Iterator[MatrixEffects]:
    yield from matrix_effects()


def waves(
    effect: Plasma2d, width: int, height: int, time: float, power: float
) -> npt.NDArray[np.float64]:
    """The formula with every sine of every pixel, in double precision."""
    scale = effect.lower + power * effect.density
    x = np.linspace(0, min(width, width * scale), width)
    y = np.linspace(0, min(height, height * scale), height)[:, None]
    plasma = (
        np.sin(x * 0.1 + time) * np.cos(y * 0.1 - time)
        + np.sin((x * effect.density_vertical + y * effect.twist + time) * 2.5)
        + np.sin(np.sqrt(x**2 + y**2) * effect.radius - time)
    )
    spread = np.ptp(plasma)
    return (plasma - plasma.min()) / spread if spread else np.zeros_like(plasma)


@pytest.mark.parametrize(
    ("rows", "columns"),
    [(1, 1), (1, 3), (1, 300), (8, 8), (16, 64), (63, 65), (64, 64), (360, 640)],
)
def test_it_draws_the_waves_of_the_formula(
    effects: MatrixEffects, rows: int, columns: int
) -> None:
    rng = np.random.default_rng(rows * columns)
    leds = differ = 0
    for number in range(30):
        effect = effects.start(
            Plasma2d,
            rows,
            columns,
            gradient=NINE_STOPS,
            density=float(rng.uniform(0.001, 2)),
            lower=float(rng.uniform(0.01, 1)),
            density_vertical=float(rng.uniform(0.01, 0.3)),
            twist=float(rng.uniform(0.01, 0.3)),
            radius=float(rng.uniform(0.01, 1)),
        )
        assert isinstance(effect, Plasma2d)
        # From just started to a computer that has run for weeks.
        time = float(rng.choice([0, 60, 4e3, 3e6]) + rng.random())
        # In silence the waves are nearly even, and rounding counts most.
        power = float(rng.random()) if number % 2 else 0.0

        plasma = effect.generate_plasma(columns, rows, time, power)
        wanted = waves(effect, columns, rows, time, power)

        np.testing.assert_allclose(plasma, wanted, atol=1e-4)
        off_by = np.abs(
            effect.get_gradient_rgb2d(plasma).astype(int)
            - effect.get_gradient_rgb2d(wanted).astype(int)
        ).max(axis=-1)
        leds += off_by.size
        differ += np.count_nonzero(off_by > 1)

    # Where rounding picks the next color of the gradient: very few LEDs.
    assert differ <= max(1, leds / 100_000), f"{differ} of {leds} LEDs"


def test_nearly_even_waves_keep_their_colors(effects: MatrixEffects) -> None:
    """In single precision the first of these three had the color of the end of the
    gradient, and not one from the middle."""
    effect = effects.start(Plasma2d, 1, 3, gradient=NINE_STOPS)
    assert isinstance(effect, Plasma2d)
    time = 11.657947682647146

    plasma = effect.generate_plasma(3, 1, time, 0.0)

    np.testing.assert_allclose(plasma, waves(effect, 3, 1, time, 0.0), atol=1e-4)
