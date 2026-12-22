"""Bar's invert: the animation's two beats swapped."""

from types import SimpleNamespace

import numpy as np
import pytest

from ledfx.effects.bar import BarAudioEffect
from tests.test_utilities.fake_ledfx import fake_ledfx

PIXELS = 100


def _beats(count: int, **config: object) -> list[np.ndarray]:
    """The pixels a quarter into each beat, from the start of the effect."""
    effect = BarAudioEffect(
        fake_ledfx(), {"ease_method": "linear", "color_step": 0.5, **config}
    )
    effect.pixels = np.zeros((PIXELS, 3))
    effect.on_activate(PIXELS)
    frames = []
    for beat in range(count):
        for position in (0.0, 0.25, 0.9):
            effect.audio_data_updated(
                SimpleNamespace(
                    beat_oscillator=lambda at=position: at, beat_counter=beat
                )
            )
            effect.render()
            if position == 0.25:
                frames.append(effect.pixels.copy())
    return frames


def _lit(pixels: np.ndarray) -> list[bool]:
    return pixels.any(axis=1).tolist()


@pytest.mark.parametrize("mode", ["wipe", "bounce", "in-out"])
def test_invert_shows_the_other_beat_first(mode: str) -> None:
    first, second = _beats(2, mode=mode)
    inverted_first, inverted_second = _beats(2, mode=mode, invert=True)
    assert _lit(inverted_first) == _lit(second)
    assert _lit(inverted_second) == _lit(first)


def test_an_inverted_wipe_fills_what_the_other_leaves_dark() -> None:
    for plain, inverted in zip(
        _beats(4, mode="wipe"), _beats(4, mode="wipe", invert=True)
    ):
        assert _lit(inverted) == [not lit for lit in _lit(plain)]


@pytest.mark.parametrize("invert", [False, True])
def test_the_color_changes_as_the_strip_starts_to_fill(invert: bool) -> None:
    """Not while it is full, where the whole strip would jump to a new color."""
    frames = _beats(5, mode="wipe", invert=invert)
    colors = [tuple(frame.max(axis=0)) for frame in frames]
    filling = [i for i in range(1, 5) if (i % 2 == 0) is not invert]
    changes = [i for i in range(1, 5) if colors[i] != colors[i - 1]]
    assert changes == filling
