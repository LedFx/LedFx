"""GIF Player's pace, and the order of its frames."""

from unittest.mock import MagicMock

import pytest
from PIL import Image

from ledfx.effects.gifplayer import GifPlayer

FRAMES = 100


def _playing(frame_count: int, **settings: object) -> GifPlayer:
    """GIF Player at the first of frame_count frames. A frame's width is its
    number, counted from 1."""
    effect = GifPlayer(MagicMock(), settings)
    effect.frames = [Image.new("RGB", (n + 1, 1)) for n in range(frame_count)]
    effect.steps_played = 0
    effect.frame_data = effect.frames[0]
    effect.gif_frame_duration = 1 / effect.gif_fps
    effect.now = effect.last_frame_time = 1000.0
    return effect


def _shown(effect: GifPlayer, seconds: float) -> int:
    """The number of the frame shown once that much more time has passed."""
    effect.now += seconds
    effect.step_gif_if_time_elapsed()
    return effect.frame_data.width - 1


@pytest.mark.parametrize("light_fps", [30, 60])
@pytest.mark.parametrize("gif_fps", [10, 25, 40, 60])
def test_a_gif_plays_at_the_pace_set(gif_fps: int, light_fps: int) -> None:
    effect = _playing(FRAMES, gif_fps=gif_fps)

    shown = [_shown(effect, 1 / light_fps) for _ in range(light_fps)]

    assert shown[-1] == pytest.approx(gif_fps, abs=1)


def test_bounce_plays_forwards_then_backwards() -> None:
    effect = _playing(4, bounce=True, gif_fps=10)

    order = [_shown(effect, 0.1001) for _ in range(9)]

    assert order == [1, 2, 3, 2, 1, 0, 1, 2, 3]


def test_a_still_gif_can_bounce() -> None:
    effect = _playing(1, bounce=True)

    assert [_shown(effect, 0.11) for _ in range(5)] == [0] * 5
