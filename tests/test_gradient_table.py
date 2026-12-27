"""Matrix effects look their colors up in a table of whole numbers. The picture is
the one that the gradient itself gives, bit for bit."""

from collections.abc import Callable, Iterator

import numpy as np
import numpy.typing as npt
import pytest

from ledfx.effects.concentric import Concentric
from ledfx.effects.equalizer2d import Equalizer2d
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.noise2d import Noise2d
from ledfx.effects.plasma2d import Plasma2d
from ledfx.effects.plasmawled import Plasmawled
from ledfx.effects.smoke2d import Smoke2d
from ledfx.effects.twod import Twod
from tests.test_utilities.matrix import MatrixEffects, drawn, matrix_effects

TWO_STOPS = "linear-gradient(90deg, #ff0000 0%, #0000ff 100%)"
MANY_STOPS = (
    "linear-gradient(90deg, "
    + ", ".join(
        f"rgb({i * 6}, {255 - i * 5}, {i * 37 % 256}) {i * 2.5}%" for i in range(41)
    )
    + ")"
)


@pytest.fixture
def effects() -> Iterator[MatrixEffects]:
    yield from matrix_effects()


def through_the_gradient(
    effect: GradientEffect, points: npt.NDArray[np.floating]
) -> npt.NDArray[np.uint8]:
    return effect.get_gradient_color_vectorized2d(points).astype(np.uint8)


@pytest.mark.parametrize(
    "gradient", [TWO_STOPS, MANY_STOPS], ids=["2 stops", "41 stops"]
)
@pytest.mark.parametrize(
    ("rows", "columns"), [(1, 1), (2, 1), (3, 7), (16, 16), (45, 80)]
)
@pytest.mark.parametrize(
    ("effect_class", "settings"),
    [
        pytest.param(Plasma2d, {}, id="plasma2d"),
        pytest.param(Plasmawled, {}, id="plasmawled"),
        # Stretched so far that it goes beyond both ends of the gradient.
        pytest.param(Noise2d, {"stretch": 1.5}, id="noise2d"),
        pytest.param(Smoke2d, {}, id="smoke2d"),
        pytest.param(Concentric, {}, id="concentric"),
        pytest.param(
            Equalizer2d,
            {"power_gradient": "Stretch", "gradient_roll": 5},
            id="equalizer2d",
        ),
        pytest.param(
            Equalizer2d,
            {"power_gradient": "Progressive", "ring": True, "gradient_roll": 5},
            id="equalizer2d as a ring",
        ),
    ],
)
def test_an_effect_draws_what_the_gradient_gives(
    effects: MatrixEffects,
    monkeypatch: pytest.MonkeyPatch,
    effect_class: Callable[..., Twod],
    settings: dict[str, object],
    rows: int,
    columns: int,
    gradient: str,
) -> None:
    effect = effects.start(effect_class, rows, columns, gradient=gradient, **settings)
    assert isinstance(effect, GradientEffect)
    if isinstance(effect, Equalizer2d):
        effect.r = np.linspace(0, 1, rows * columns)
    from_the_table = effect.get_gradient_rgb2d
    pictures = 0

    def compared(points: npt.NDArray[np.floating]) -> npt.NDArray[np.uint8]:
        nonlocal pictures
        picture = from_the_table(points)
        np.testing.assert_array_equal(picture, through_the_gradient(effect, points))
        assert picture.dtype == np.uint8
        pictures += 1
        return picture

    monkeypatch.setattr(effect, "get_gradient_rgb2d", compared)
    for _ in range(3):
        drawn(effect)
        if isinstance(effect, Equalizer2d):  # the others keep their gradient still
            whole = np.linspace(0, 1, 256).reshape(1, 256)
            still = through_the_gradient(effect, whole)
            effect.passed = 0.5
            effect.roll_gradient()
            assert not np.array_equal(through_the_gradient(effect, whole), still)

    # Upright bars of one row get brighter instead.
    no_picture = isinstance(effect, Equalizer2d) and rows == 1 and not effect.ring
    assert pictures == (0 if no_picture else 3)


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
@pytest.mark.parametrize("gradient", [TWO_STOPS, MANY_STOPS, "#123456"])
@pytest.mark.parametrize(("rows", "columns"), [(1, 1), (3, 7), (45, 80)])
def test_points_at_and_beyond_the_ends(
    effects: MatrixEffects,
    rows: int,
    columns: int,
    gradient: str,
    dtype: type[np.floating],
) -> None:
    effect = effects.start(Plasma2d, rows, columns, gradient=gradient)
    ends = np.array([0, 1], dtype=dtype)
    points = np.concatenate(
        [
            ends,
            np.nextafter(ends, dtype(np.inf)),
            np.nextafter(ends, dtype(-np.inf)),
            np.array([-np.inf, -5, -0.0, 5, np.inf], dtype=dtype),
            np.linspace(-0.5, 1.5, 989, dtype=dtype),
        ]
    ).reshape(20, 50)

    np.testing.assert_array_equal(
        effect.get_gradient_rgb2d(points), through_the_gradient(effect, points)
    )


def test_the_table_follows_each_change_of_the_gradient(effects: MatrixEffects) -> None:
    effect = effects.start(Plasma2d, 16, 16, gradient=TWO_STOPS, gradient_roll=10)
    points = np.linspace(0, 1, 256).reshape(16, 16)

    def roll() -> None:
        effect.passed = 0.5
        effect.roll_gradient()

    seen = [effect.get_gradient_rgb2d(points)]
    for change in (
        roll,
        lambda: effect.set_gradient_override("#00ff00"),
        effect.clear_gradient_override,
        lambda: effect.update_config({"gradient": MANY_STOPS}),
    ):
        change()
        now = effect.get_gradient_rgb2d(points)
        np.testing.assert_array_equal(now, through_the_gradient(effect, points))
        assert not np.array_equal(now, seen[-1])
        seen.append(now)
