"""Pictures with see-through parts: what LedFx makes of them is on black, as on
LEDs. A see-through pixel has a colour too, which must not show."""

import io
import os

import numpy as np
import pytest
from PIL import Image

from ledfx.consts import LEDFX_ASSETS_PATH
from ledfx.images import ThumbnailOptions, _make_thumbnail, jpeg_frames
from ledfx.utils import on_black

BLUE, RED = (0, 0, 255), (255, 0, 0)
STILL = ThumbnailOptions(size=64, dimension="max", animated=False)


def saved(image: Image.Image, picture_format: str, **options: object) -> io.BytesIO:
    data = io.BytesIO()
    image.save(data, picture_format, **options)
    return io.BytesIO(data.getvalue())


def in_a_palette() -> Image.Image:
    """Red on the right. The left is index 0, blue."""
    image = Image.new("P", (64, 64), 0)
    image.putpalette([*BLUE, *RED])
    image.paste(1, (32, 0, 64, 64))
    return image


def with_an_alpha_channel(alpha_of_blue: int) -> Image.Image:
    image = Image.new("RGBA", (64, 64), (*BLUE, alpha_of_blue))
    image.paste((*RED, 255), (32, 0, 64, 64))
    return image


def an_animation() -> io.BytesIO:
    other = in_a_palette()
    other.paste(1, (0, 32, 64, 64))
    return saved(
        in_a_palette(),
        "GIF",
        save_all=True,
        append_images=[other],
        transparency=0,
        disposal=2,
    )


PICTURES = [
    pytest.param(saved(with_an_alpha_channel(0), "PNG"), id="alpha channel"),
    pytest.param(
        saved(in_a_palette().convert("RGB"), "PNG", transparency=BLUE),
        id="one transparent colour",
    ),
    pytest.param(saved(in_a_palette(), "PNG", transparency=0), id="palette index"),
    pytest.param(
        saved(in_a_palette(), "PNG", transparency=b"\x00\xff"), id="palette alphas"
    ),
    pytest.param(an_animation(), id="animated gif"),
]


@pytest.mark.parametrize("picture", PICTURES)
def test_a_still_thumbnail_is_on_black(picture: io.BytesIO) -> None:
    thumbnail = _make_thumbnail(picture, STILL)

    with Image.open(io.BytesIO(thumbnail.data)) as image:
        assert not image.has_transparency_data
        assert image.getpixel((0, 0)) == (0, 0, 0)
        assert image.getpixel((63, 0)) == RED


@pytest.mark.parametrize("picture", PICTURES)
def test_a_frame_is_on_black(picture: io.BytesIO) -> None:
    with Image.open(picture) as image:
        first = next(jpeg_frames(image))

    with Image.open(io.BytesIO(first)) as frame:
        assert np.asarray(frame)[8, 8].max() < 10  # a JPEG isn't exact


def test_a_colour_that_shows_is_not_see_through_in_a_still_thumbnail() -> None:
    """A GIF can have the same colour twice: see-through, and to be seen."""
    picture = Image.new("P", (64, 64), 1)
    picture.putpalette([*RED, *RED])

    thumbnail = _make_thumbnail(saved(picture, "GIF", transparency=0), STILL)

    with Image.open(io.BytesIO(thumbnail.data)) as image:
        assert image.convert("RGBA").getpixel((0, 0)) == (*RED, 255)


def test_a_grey_picture_with_a_transparent_grey_has_a_thumbnail_on_black() -> None:
    grey = Image.new("L", (64, 64), 200)
    grey.paste(90, (32, 0, 64, 64))

    thumbnail = _make_thumbnail(saved(grey, "PNG", transparency=200), STILL)

    with Image.open(io.BytesIO(thumbnail.data)) as image:
        assert not image.has_transparency_data
        assert image.getpixel((0, 0)) == (0, 0, 0)
        assert image.getpixel((63, 0)) == (90, 90, 90)


def test_an_animated_thumbnail_stays_see_through() -> None:
    akemi = os.path.join(LEDFX_ASSETS_PATH, "gifs", "pixelart", "akemi_resized.gif")
    with open(akemi, "rb") as file:
        picture = io.BytesIO(file.read())

    thumbnail = _make_thumbnail(picture, STILL._replace(animated=True))

    with Image.open(io.BytesIO(thumbnail.data)) as image:
        assert image.format == "WEBP"
        assert np.asarray(image.convert("RGBA"))[0, 0, 3] == 0


def test_half_see_through_is_half_as_bright() -> None:
    assert on_black(with_an_alpha_channel(128)).getpixel((0, 0)) == (0, 0, 128)


def test_a_colour_profile_stays() -> None:
    """A browser shows other colours without it."""
    picture = with_an_alpha_channel(0)
    picture.info["icc_profile"] = b"a profile"

    assert on_black(picture).info["icc_profile"] == b"a profile"
