"""How Texter's words are painted: turned, sized and colored."""

import logging
import math

import numpy as np
import pytest
from PIL import Image, ImageFont

from ledfx.effects.utils.words import (
    FONT_MAPPINGS,
    LARGEST_WORD,
    Sentence,
    Textblock,
)

BLUE = (0, 64, 255)
BACKGROUND = (40, 40, 40)


def _word(points: int, angle: float, size: float) -> Textblock:
    font = ImageFont.truetype(FONT_MAPPINGS["Roboto Bold"], points)
    word = Textblock("Word", font, (points, points), color="white")
    word.pose.set_vectors(0, 0, angle, size, life=1)
    return word


@pytest.fixture
def rotated_sizes(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int]]:
    """The size of each mask that is rotated."""
    sizes: list[tuple[int, int]] = []
    rotate = Image.Image.rotate

    def record_and_rotate(
        self: Image.Image, angle: float, resample: Image.Resampling, expand: bool
    ) -> Image.Image:
        sizes.append(self.size)
        return rotate(self, angle, resample=resample, expand=expand)

    monkeypatch.setattr(Image.Image, "rotate", record_and_rotate)
    return sizes


def test_a_tall_word_is_shrunk_before_it_is_rotated(
    rotated_sizes: list[tuple[int, int]],
) -> None:
    word = _word(points=128, angle=0.1, size=0.25)

    word.render(Image.new("RGB", (128, 128)), Image.Resampling.BILINEAR, BLUE)

    ((width, height),) = rotated_sizes
    assert width == pytest.approx(word.image.width / 4, abs=1)
    assert height == pytest.approx(word.image.height / 4, abs=1)


def test_a_short_word_keeps_its_detail_until_it_is_rotated(
    rotated_sizes: list[tuple[int, int]],
) -> None:
    word = _word(points=16, angle=0.1, size=0.25)

    word.render(Image.new("RGB", (16, 16)), Image.Resampling.BILINEAR, BLUE)

    assert rotated_sizes == [word.image.size]


def test_a_tall_word_looks_the_same_shrunk_first() -> None:
    word = _word(points=128, angle=0.1, size=0.5)
    turned = word.image.rotate(36, expand=True, resample=Image.Resampling.BILINEAR)
    half = turned.resize(
        (round(turned.width / 2), round(turned.height / 2)),
        resample=Image.Resampling.BILINEAR,
    )
    expected = Image.new("L", (256, 256))
    expected.paste(half, (round(128 - half.width / 2), round(128 - half.height / 2)))
    target = Image.new("RGB", (256, 256))

    word.render(target, Image.Resampling.BILINEAR, (255, 255, 255))

    difference = np.abs(
        np.asarray(target.getchannel("R"), float) - np.asarray(expected, float)
    )
    assert difference.mean() < 2  # of 255


def test_a_word_is_painted_in_its_color_over_what_is_there() -> None:
    word = _word(points=16, angle=0, size=1)
    word.pose.alpha = 0.5
    target = Image.new("RGB", (64, 32), BACKGROUND)

    word.render(target, Image.Resampling.BILINEAR, BLUE)

    painted = np.asarray(target, dtype=float).reshape(-1, 3)
    halfway = (np.array(BLUE) + np.array(BACKGROUND)) / 2
    fullest = painted[np.argmax(painted[:, 2])]
    np.testing.assert_allclose(fullest, halfway, atol=2)
    np.testing.assert_array_equal(painted[0], BACKGROUND)


@pytest.mark.parametrize("text", ["I", "Your text here", "W" * 60])
def test_words_for_thousands_of_rows_stay_small(text: str) -> None:
    sentence = Sentence(text, "Press Start 2P", points=6000, disp_size=(1, 4000))

    largest = max(word.width * word.height for word in sentence.wordblocks)
    assert LARGEST_WORD * 0.9 < largest <= LARGEST_WORD


def test_a_matrix_of_256_rows_gets_the_letters_it_asks_for() -> None:
    points = 256 * 150 // 100
    address = "discord.gg/of-28-letters-is."
    sentence = Sentence(address, "Press Start 2P", points, disp_size=(256, 256))

    assert sentence.points == points


@pytest.mark.parametrize("angle", [0, 0.1, 0.25])
@pytest.mark.parametrize("size", [0.9, 3, 50])
@pytest.mark.parametrize(
    ("text", "points"), [("I", 1000), ("W" * 28, 500), ("W" * 500, 90)]
)
def test_a_word_grows_with_the_sound_up_to_a_limit(
    text: str,
    points: int,
    size: float,
    angle: float,
    rotated_sizes: list[tuple[int, int]],
) -> None:
    sentence = Sentence(text, "Press Start 2P", points, disp_size=(1, 1000))
    (word,) = sentence.wordblocks
    word.pose.set_vectors(0, 0, angle, size, life=1)

    drawn = word._rotated_and_resized(Image.Resampling.NEAREST)

    assert drawn.width * drawn.height < 34e6
    assert drawn.size == pytest.approx(word.calculate_final_size(), rel=0.02, abs=3)
    ((width, height),) = rotated_sizes
    sine, cosine = math.sin(angle * 2 * math.pi), math.cos(angle * 2 * math.pi)
    pixels = (width * cosine + height * sine) * (width * sine + height * cosine)
    assert pixels < 34e6


def test_the_log_has_no_word_of_the_text(caplog: pytest.LogCaptureFixture) -> None:
    """Somebody typed it, or it is the song that plays."""
    with caplog.at_level(logging.DEBUG, logger="ledfx.effects.utils.words"):
        Sentence("Xylo Quartz", "Roboto Bold", 20, (64, 64))
    assert caplog.messages
    logged = " ".join(caplog.messages)
    assert "Xylo" not in logged
    assert "Quartz" not in logged
