"""What a color override (a venue pad) makes a virtual show.

A gradient effect draws with the override in place of its own gradient. The
frames of any other effect are recolored after they are drawn."""

from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.effects.gradient import GradientEffect
from ledfx.virtuals import Virtual
from tests.test_utilities.virtuals_core import cfg, running_core

GREEN_TO_MAGENTA = "linear-gradient(90deg, #00ff00 0%, #ff00ff 100%)"
GRADIENT_EFFECT = "bands"
OTHER_EFFECT = "single_color"

RED = [255.0, 0.0, 0.0]
HALF_RED = [127.5, 0.0, 0.0]
CYAN = [0.0, 255.0, 255.0]
BLACK = [0.0, 0.0, 0.0]

# running_core() replaces it on the class, so that no render thread runs.
render_loop = Virtual.draw_frame


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def virtual_running(ledfx: MagicMock, effect_type: str) -> Virtual:
    return ledfx.virtuals.set_effect(VirtualId("dj bird"), effect_type, cfg({}))


def shown(virtual: Virtual, *drawn: list[float]) -> np.ndarray:
    """Render one frame in which the effect drew these pixels, and return what
    the virtual shows for them."""
    virtual.end_transition()
    frame = np.zeros((virtual.effective_pixel_count, 3))
    frame[: len(drawn)] = drawn

    def draw_the_last_frame() -> np.ndarray:
        virtual._active = False
        return frame

    with patch.object(virtual, "_draw_effect", draw_the_last_frame):
        virtual._active = True
        render_loop(virtual)
    assert virtual.assembled_frame is not None
    return virtual.assembled_frame[: len(drawn)]


def gradient_drawn_with(virtual: Virtual) -> np.ndarray:
    """The colors a gradient effect draws with, one row each, start to end."""
    effect = virtual.active_effect
    assert isinstance(effect, GradientEffect)
    return effect.get_gradient_color_vectorized1d(np.linspace(0, 1, 50))


def test_a_gradient_override_picks_each_color_by_the_pixels_hue(
    ledfx: MagicMock,
) -> None:
    virtual = virtual_running(ledfx, OTHER_EFFECT)
    virtual.set_color_override(GREEN_TO_MAGENTA)

    # Red is at the start of the hue circle, cyan halfway round it.
    np.testing.assert_allclose(
        shown(virtual, RED, CYAN), [[0, 255, 0], [127.5, 127.5, 127.5]], atol=1
    )


def test_a_gradient_override_keeps_each_pixels_brightness(ledfx: MagicMock) -> None:
    virtual = virtual_running(ledfx, OTHER_EFFECT)
    virtual.set_color_override(GREEN_TO_MAGENTA)

    np.testing.assert_allclose(
        shown(virtual, RED, HALF_RED, BLACK), [[0, 255, 0], [0, 127.5, 0], BLACK]
    )


def test_a_solid_override_keeps_each_pixels_brightness(ledfx: MagicMock) -> None:
    virtual = virtual_running(ledfx, OTHER_EFFECT)
    virtual.set_color_override("#ff8000")

    np.testing.assert_allclose(
        shown(virtual, CYAN, HALF_RED, BLACK), [[255, 128, 0], [127.5, 64, 0], BLACK]
    )


def test_a_gradient_effect_draws_with_the_override(ledfx: MagicMock) -> None:
    virtual = virtual_running(ledfx, GRADIENT_EFFECT)

    virtual.set_color_override(GREEN_TO_MAGENTA)
    drawn = gradient_drawn_with(virtual)
    np.testing.assert_allclose(drawn[[0, -1]], [[0, 255, 0], [255, 0, 255]])

    virtual.set_color_override("#ff8000")
    np.testing.assert_array_equal(
        np.unique(gradient_drawn_with(virtual), axis=0), [[255, 128, 0]]
    )


def test_the_override_carries_over_to_a_new_gradient_effect(ledfx: MagicMock) -> None:
    virtual_running(ledfx, OTHER_EFFECT).set_color_override("#ff8000")

    virtual = virtual_running(ledfx, GRADIENT_EFFECT)

    np.testing.assert_array_equal(
        np.unique(gradient_drawn_with(virtual), axis=0), [[255, 128, 0]]
    )


def test_the_override_carries_over_to_a_new_effect_without_a_gradient(
    ledfx: MagicMock,
) -> None:
    virtual_running(ledfx, GRADIENT_EFFECT).set_color_override("#ff8000")

    virtual = virtual_running(ledfx, OTHER_EFFECT)

    np.testing.assert_allclose(shown(virtual, CYAN), [[255, 128, 0]])


def test_clearing_gives_a_gradient_effect_its_own_gradient_back(
    ledfx: MagicMock,
) -> None:
    virtual = virtual_running(ledfx, GRADIENT_EFFECT)
    own_gradient = gradient_drawn_with(virtual).copy()
    virtual.set_color_override(GREEN_TO_MAGENTA)
    assert not np.array_equal(gradient_drawn_with(virtual), own_gradient)

    virtual.clear_color_override()

    np.testing.assert_array_equal(gradient_drawn_with(virtual), own_gradient)


@pytest.mark.parametrize("override", ["#ff8000", GREEN_TO_MAGENTA])
def test_clearing_shows_the_other_effects_own_colors_again(
    ledfx: MagicMock, override: str
) -> None:
    virtual = virtual_running(ledfx, OTHER_EFFECT)
    virtual.set_color_override(override)

    virtual.clear_color_override()

    np.testing.assert_array_equal(shown(virtual, RED, CYAN), [RED, CYAN])


def test_an_override_fits_the_light_after_its_segments_change(
    ledfx: MagicMock,
) -> None:
    virtual = virtual_running(ledfx, OTHER_EFFECT)
    virtual.set_color_override("#ff8000")

    virtual.update_segments([["strip", 0, 19, False]])

    assert virtual.effective_pixel_count == 20
    np.testing.assert_allclose(shown(virtual, RED), [[255, 128, 0]])


def test_a_live_dmx_color_shows_from_the_next_frame(ledfx: MagicMock) -> None:
    virtual = virtual_running(ledfx, OTHER_EFFECT)
    virtual.follow_color("#ff8000")
    np.testing.assert_allclose(
        shown(virtual, CYAN, HALF_RED), [[255, 128, 0], [127.5, 64, 0]]
    )
    virtual.follow_color("#0000ff")
    np.testing.assert_allclose(shown(virtual, CYAN), [[0, 0, 255]])


def test_a_dmx_wash_covers_the_effect_and_the_override(ledfx: MagicMock) -> None:
    virtual = virtual_running(ledfx, OTHER_EFFECT)
    virtual.set_color_override("#ff8000")
    virtual.set_dmx_wash((0, 0, 200), 0.5)
    np.testing.assert_array_equal(shown(virtual, RED, BLACK), [[0, 0, 100]] * 2)
    virtual.clear_dmx_wash()
    np.testing.assert_allclose(shown(virtual, RED), [[255, 128, 0]])
