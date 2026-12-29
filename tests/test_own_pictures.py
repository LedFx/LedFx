"""The animations and the test pattern that tools/draw_pictures.py draws."""

from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray
from PIL import Image, ImageSequence

from ledfx.assets import BUILTIN_ASSETS_DIRECTORY, BUILTIN_NAMES
from ledfx.effects.keybeat2d import OWN_BEAT_FRAMES
from ledfx.utils import on_black
from tools import draw_pictures

FOLDER = Path(BUILTIN_ASSETS_DIRECTORY)
ANIMATIONS = list(draw_pictures.ANIMATIONS)
# With the fastest music, 180 BPM. The presets of GIF Player show half as many.
FRAMES_PER_SECOND = 180 // 60 * draw_pictures.FRAMES // draw_pictures.BEATS


def frames_in_file(name: str) -> NDArray[np.uint8]:
    with Image.open(FOLDER / name) as picture:
        return np.stack(
            [np.asarray(on_black(frame)) for frame in ImageSequence.Iterator(picture)]
        )


def brightness(frames: NDArray[np.uint8]) -> NDArray[np.float64]:
    """Of each pixel, as eyes see it: 0 to 1."""
    return (frames / 255) ** 2.2 @ [0.2126, 0.7152, 0.0722]


def most_flashes_in_a_second(frames: NDArray[np.uint8]) -> float:
    """How often a quarter of the picture lights up in the worst second of the loop."""
    light = brightness(np.concatenate([frames, frames, frames]))
    lights_up = np.zeros(light.shape)
    lowest = light[0].copy()
    for number, frame in enumerate(light):
        lowest = np.minimum(lowest, frame)
        rises = frame - lowest > 0.1
        lights_up[number] = rises
        lowest[rises] = 1  # counted: only what gets darker first counts again
    seconds = [
        lights_up[start : start + FRAMES_PER_SECOND].sum(axis=0)
        for start in range(len(frames), 2 * len(frames))
    ]
    return max(float(np.quantile(each, 0.75, method="higher")) for each in seconds)


@pytest.mark.parametrize("name", ANIMATIONS)
def test_the_script_draws_the_animation_that_ledfx_has(name: str) -> None:
    drawn = draw_pictures.frames_of(draw_pictures.ANIMATIONS[name])
    # Another processor may round a last digit in another way.
    pixels = np.stack([np.asarray(on_black(frame)) for frame in drawn]).astype(int)
    difference = pixels - frames_in_file(name)
    assert np.abs(difference).max() <= 1


def test_the_script_draws_the_test_pattern_that_ledfx_has() -> None:
    pattern = np.asarray(draw_pictures.test_pattern())
    assert np.array_equal(frames_in_file("test-pattern.png"), pattern[None])


def test_ledfx_has_no_picture_of_unknown_origin() -> None:
    assert BUILTIN_NAMES.keys() == {*ANIMATIONS, "test-pattern.png"}


@pytest.mark.parametrize("name", ANIMATIONS)
def test_an_animation_loops_without_a_jump(name: str) -> None:
    frames = frames_in_file(name).astype(int)
    steps = np.abs(np.roll(frames, -1, axis=0) - frames).mean(axis=(1, 2, 3))
    assert steps[-1] <= 1.1 * steps[:-1].max()
    assert steps.max() > 1  # it moves


@pytest.mark.parametrize("name", ANIMATIONS)
def test_an_animation_does_not_flash(name: str) -> None:
    """Not more than three flashes in a second, as WCAG 2.3.1 counts them: a quarter
    of the picture that gets brighter by a tenth and darker again."""
    assert most_flashes_in_a_second(frames_in_file(name)) <= 3


def test_flashes_that_come_close_together_are_found() -> None:
    frames = np.zeros((draw_pictures.FRAMES, 8, 8, 3), np.uint8)
    # Just a quarter of the picture, also over the end of the loop
    frames[[1, 3, 28, 30], :2] = 255
    assert most_flashes_in_a_second(frames) == 4


@pytest.mark.parametrize("size", [16, 32, 64])
@pytest.mark.parametrize("name", ANIMATIONS)
def test_each_frame_shows_on_a_small_matrix(name: str, size: int) -> None:
    for frame in frames_in_file(name):
        small = Image.fromarray(frame).resize((size, size), Image.Resampling.NEAREST)
        assert (np.asarray(small).max(axis=2) > 60).mean() > 0.05


def test_the_beats_are_spread_over_the_whole_animation() -> None:
    beats = [int(beat) for beat in OWN_BEAT_FRAMES.split()]
    length = draw_pictures.FRAMES // draw_pictures.BEATS
    assert beats == [beat * length for beat in range(draw_pictures.BEATS)]
    for name in ANIMATIONS:
        assert len(frames_in_file(name)) == draw_pictures.FRAMES


def test_the_test_pattern_is_whole_on_a_matrix_of_16_by_16() -> None:
    small = draw_pictures.test_pattern().resize((16, 16), Image.Resampling.NEAREST)
    letters = {color: letter for letter, color in draw_pictures.TEST_COLORS.items()}
    shown = [
        "".join(letters[tuple(np.round(pixel / 255, 2).tolist())] for pixel in row)
        for row in np.asarray(small)
    ]
    assert shown == draw_pictures.TEST_PATTERN.split()
