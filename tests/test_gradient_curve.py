"""The curve a gradient effect draws from a gradient's CSS."""

import numpy as np
import pytest

from ledfx.effects.gradient import GradientEffect


def drawn(css: str, length: int = 5) -> list[list[int]]:
    effect = GradientEffect.__new__(GradientEffect)
    effect._generate_gradient_curve(css, length)
    curve = effect._gradient_curve
    assert curve is not None
    return np.round(curve.T).astype(int).tolist()


@pytest.mark.parametrize(
    ("outside", "inside"),
    [
        (
            "linear-gradient(90deg, #ff0000 -100%, #0000ff 0%, #00ff00 100%)",
            "linear-gradient(90deg, #0000ff 0%, #00ff00 100%)",
        ),
        (
            "linear-gradient(90deg, #0000ff -100%, #00ff00 100%)",
            "linear-gradient(90deg, #008080 0%, #00ff00 100%)",
        ),
        (
            "linear-gradient(90deg, #0000ff 0%, #00ff00 50%, #ff0000 150%)",
            "linear-gradient(90deg, #0000ff 0%, #00ff00 50%, #808000 100%)",
        ),
        (
            "linear-gradient(90deg, #ff0000 -50%, #0000ff 0%, #00ff00 0%, #ffff00 100%)",
            "linear-gradient(90deg, #00ff00 0%, #ffff00 100%)",
        ),
        (
            "linear-gradient(90deg, #00ff00 0%, #ffff00 100%, #0000ff 100%, #ff0000 150%)",
            "linear-gradient(90deg, #00ff00 0%, #ffff00 100%)",
        ),
    ],
    ids=[
        "a stop before 0",
        "the first stop before 0",
        "the last stop after 100",
        "a hard stop at 0",
        "a hard stop at 100",
    ],
)
def test_a_stop_outside_shapes_what_shows(outside: str, inside: str) -> None:
    """As in CSS: the part between 0 and 100% is drawn."""
    assert drawn(outside) == drawn(inside)


@pytest.mark.parametrize(
    ("two_at_an_end", "what_shows"),
    [
        (
            "linear-gradient(90deg, #0000ff 0%, #00ff00 0%, #ffff00 100%)",
            "linear-gradient(90deg, #00ff00 0%, #ffff00 100%)",
        ),
        (
            "linear-gradient(90deg, #00ff00 0%, #ffff00 100%, #0000ff 100%)",
            "linear-gradient(90deg, #00ff00 0%, #ffff00 100%)",
        ),
    ],
    ids=["at 0", "at 100"],
)
def test_of_two_stops_at_an_end_the_inner_one_shows(
    two_at_an_end: str, what_shows: str
) -> None:
    """The curve ran from the first to the second, and left out the rest."""
    assert drawn(two_at_an_end) == drawn(what_shows)


def test_stops_between_0_and_100_are_drawn_as_before() -> None:
    assert drawn("linear-gradient(90deg, #0000ff 0%, #00ff00 100%)", 3) == [
        [0, 0, 255],
        [0, 128, 128],
        [0, 255, 0],
    ]


@pytest.mark.parametrize(
    "css",
    [
        "linear-gradient(90deg, #0000ff -1e309%, #00ff00 100%)",
        "linear-gradient(90deg, #0000ff 0%, #00ff00 nan%)",
    ],
    ids=["infinity", "nan"],
)
def test_a_stop_at_no_position_is_drawn_as_before(css: str) -> None:
    """v1 and stored configs can hold one: the effect still draws."""
    assert len(drawn(css)) == 5
