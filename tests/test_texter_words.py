"""How Texter's words are painted: turned, sized and coloured."""

import numpy as np
import pytest
from PIL import Image, ImageFont

from ledfx.effects.utils.words import FONT_MAPPINGS, Textblock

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
