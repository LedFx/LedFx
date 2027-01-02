"""Digital Rain draws all its lines in a few calls. It shows the same picture as Pillow
does with a call for each step of each tail, but for a few LEDs with a few settings
(test_a_step_that_begins_on_a_row_may_round_to_the_one_beside_it)."""

import random
from collections.abc import Iterator

import numpy as np
import pytest
from PIL import Image, ImageDraw

from ledfx.effects.digitalrain2d import (
    ACROSS,
    COLOR,
    DOWN,
    OFFSET,
    SPEED,
    DigitalRain2d,
)
from tests.test_utilities.matrix import MatrixEffects, frame_after, matrix_effects

SOME_COLORS = {
    "gradient": "linear-gradient(90deg, #ff0000 0%, #20ff80 50%, #4000ff 100%)"
}


@pytest.fixture
def effects() -> Iterator[MatrixEffects]:
    yield from matrix_effects()


def lines_one_by_one(effect: DigitalRain2d, picture: Image.Image) -> np.ndarray:
    """picture with the lines of the effect's last frame on it, drawn by Pillow."""
    pen = ImageDraw.Draw(picture)
    above_head = effect.line_width - 1
    for line in effect.lines:
        x = int(line[ACROSS] * picture.width)
        y = int(line[DOWN] * picture.height)
        if effect.segment > 0:
            for i, fade in enumerate(effect.fade_multipliers):
                start = int(y - above_head - effect.segment * i)
                end = int(start - effect.segment)
                color = tuple((line[COLOR] * fade).astype(np.uint8).tolist())
                pen.line((x, start, x, end), width=effect.line_width, fill=color)
        beat = effect.beat_osc + line[OFFSET]
        white = int(255 * (0.5 + (beat - np.floor(beat)) * 0.5))
        pen.line((x, y, x, y - above_head), width=effect.line_width, fill=(white,) * 3)
    return np.asarray(picture)


def may_round(effect: DigitalRain2d) -> bool:
    """Whether a step begins exactly on a row, but not for the computer, which has it
    the smallest bit beside that."""
    steps = effect.segment * np.arange(len(effect.fade_multipliers) + 1)
    beside = np.abs(steps - np.round(steps))
    return bool(np.any((beside > 0) & (beside < 1e-9)))


def one_step(effect: DigitalRain2d) -> float:
    """From one step of the tail to the next. Each is cut to a whole number."""
    return 255 / (len(effect.fade_multipliers) - 1) + 1


def random_settings() -> dict[str, object]:
    return {
        "count": random.choice([0.01, 1.9, 4.0]),
        "add_speed": 30.0,
        "width": random.choice([1, 1, 5, random.randint(1, 30)]),
        "tail": random.randint(1, 100),
        "tail_segments": random.randint(2, 30),
        "run_seconds": random.uniform(1, 3),
        **SOME_COLORS,
    }


@pytest.mark.parametrize(
    ("rows", "columns"),
    [
        (1, 1),
        (1, 60),
        (60, 1),
        (4000, 1),
        (7, 13),
        (16, 16),
        (33, 64),
        (128, 128),
    ],
)
def test_the_lines_look_as_if_drawn_one_by_one(
    effects: MatrixEffects, rows: int, columns: int
) -> None:
    random.seed(rows * columns)
    for _ in range(6):
        effect = effects.start(DigitalRain2d, rows, columns, **random_settings())
        for frame in range(60):
            if frame == 40:  # the lines on their way take the new settings
                effect.update_config(random_settings())
            effect.beat_osc = random.random()
            effect.impulse = [random.random() * 2 for _ in range(3)]

            shown = frame_after(effect, random.uniform(0.01, 0.1))

            wanted = lines_one_by_one(effect, Image.new("RGB", (columns, rows)))
            # Which settings come by chance depends on how many lines there were.
            # test_a_step_that_begins_on_a_row_may_round_to_the_one_beside_it
            allowed = one_step(effect) if may_round(effect) else 0
            np.testing.assert_allclose(
                shown, wanted.astype(float), rtol=0, atol=allowed
            )


def test_a_step_that_begins_on_a_row_may_round_to_the_one_beside_it(
    effects: MatrixEffects,
) -> None:
    """All lines share one shape. A step of 124 / 30 LEDs begins exactly on a row now
    and then, and from another row of the head that rounds to the row beside it."""
    rows, steps = 128, 30
    effect = effects.start(DigitalRain2d, rows, 1, tail=98, tail_segments=steps)
    apart = []
    for head in range(int(rows * 1.98)):
        effect.lines = np.array([[0, (head + 0.5) / rows, 1, 0, 255, 255, 255]])
        shown = frame_after(effect, 0.0)
        wanted = lines_one_by_one(effect, Image.new("RGB", (1, rows)))
        apart.append(np.abs(shown - wanted).max(axis=2))

    assert may_round(effect)
    assert np.max(apart) <= one_step(effect)
    assert np.count_nonzero(apart) <= 64  # of 32,384 LEDs


@pytest.mark.parametrize("width", [1, 20])
def test_the_lines_fall_in_front_of_what_is_there(
    effects: MatrixEffects, width: int
) -> None:
    random.seed(32)
    effect = effects.start(
        DigitalRain2d,
        32,
        32,
        width=width,
        test=True,
        background_mode="overwrite",
        background_color="#203040",
    )
    for _ in range(40):
        shown = frame_after(effect, 0.05)

    behind = Image.new("RGB", (32, 32), "#203040")
    effect.draw_test(ImageDraw.Draw(behind))
    np.testing.assert_array_equal(shown, lines_one_by_one(effect, behind))


def test_the_lines_come_fall_and_leave_one_by_one(effects: MatrixEffects) -> None:
    # Not 2 seconds, the default, and not 1, which would show as no division at all.
    effect = effects.start(DigitalRain2d, 16, 8, **SOME_COLORS, tail=30, run_seconds=3)
    random.seed(8)
    chance = random.Random(8)  # the same numbers as the effect gets
    lines: list[list[float]] = []
    since_last = 0.0
    left = 0
    for _ in range(300):
        effect.impulse = [chance.uniform(0, 1), chance.uniform(2, 3), 6.0]
        random.setstate(chance.getstate())

        frame_after(effect, 0.02)

        since_last += effect.passed
        while since_last >= 1 / 30:
            since_last -= 1 / 30
            if len(lines) < int(1.9 * 8):
                offset = chance.random()
                color = effect.get_gradient_color(offset)
                lines.append([chance.random(), 0, 0.1 + offset * 0.9, offset, *color])
        for line in lines:
            pushed = 1 + effect.impulse[int(line[OFFSET] * 3)]
            line[DOWN] += effect.passed / 3 * pushed * line[SPEED]
        still_there = [line for line in lines if line[DOWN] <= 1 + 0.3]
        left += len(lines) - len(still_there)
        lines = still_there
        np.testing.assert_allclose(effect.lines, np.reshape(lines, (-1, 7)))
    assert left > 20


def test_a_line_leaves_when_its_tail_is_off_the_matrix(effects: MatrixEffects) -> None:
    effect = effects.start(
        DigitalRain2d, 32, 1, count=1.0, run_seconds=1.0, tail=50, multiplier=0
    )
    frame_after(effect, 0.05)
    assert len(effect.lines) == 1
    effect.add_speed = 1e-6  # no other line comes
    effect.last_added = 0.0

    effect.lines[0, DOWN] = 1.3
    assert frame_after(effect, 0.01).any()  # its head is gone, but not its tail

    effect.lines[0, DOWN] = 1.5
    assert not frame_after(effect, 0.01).any()
    assert len(effect.lines) == 0


@pytest.mark.parametrize("rotate", [0, 1])
@pytest.mark.parametrize("width", [1, 30])
def test_a_long_strip_keeps_no_more_than_a_few_numbers_for_each_led(
    effects: MatrixEffects, rotate: int, width: int
) -> None:
    """What the effect prepares when a setting changes once grew with the square of
    the strip: 128 MB, and a second in which no light moved."""
    effect = effects.start(
        DigitalRain2d, 1, 4000, rotate=rotate, width=width, tail=100, tail_segments=30
    )
    frame_after(effect, 0.05)

    kept = [value for value in vars(effect).values() if isinstance(value, np.ndarray)]

    assert sum(array.size for array in kept) < 12 * 4000
