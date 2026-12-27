"""What another light shows, as a part of an effect."""

from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, ClassVar

import numpy as np
from PIL import Image
from pydantic import Field

from ledfx.configuration.fields import InForms, OneOf, VirtualId, VirtualIdSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import Effect
from ledfx.effects.twod import image_of

if TYPE_CHECKING:
    from ledfx.virtuals import Virtual

ANOTHER_LIGHT = "another_light"  # its type


def picture_of(light: "Virtual") -> Image.Image | None:
    """What light shows now, before the main brightness, which dims only what goes to
    LEDs. None if it has shown nothing yet."""
    # Taken once, as the light can get another effect at any time.
    effect = light.active_effect
    if light.draft is None and effect is not None and hasattr(effect, "matrix"):
        return effect.get_matrix()
    frame = light.undimmed_frame
    if frame is None:
        return None
    rows = light.config.rows
    columns = light.pixel_count // rows
    # An effect draws one pixel for each group of the light's.
    pixels = np.repeat(frame, light.group_size, axis=0)
    if columns == 0 or len(pixels) < rows * columns:
        return None  # the frame is from before the light got its size
    return image_of(pixels, rows, columns)


def stretched(picture: Image.Image, size: tuple[int, int]) -> Image.Image:
    return picture.resize(size)


def tiled(picture: Image.Image, size: tuple[int, int]) -> Image.Image:
    tiles = Image.new("RGB", size)
    for x in range(0, size[0], picture.width):
        for y in range(0, size[1], picture.height):
            tiles.paste(picture, (x, y))
    return tiles


# What becomes of a picture of another size.
Fit = Callable[[Image.Image, tuple[int, int]], Image.Image]
FITS: dict[str, Fit] = {"stretch": stretched, "tile": tiled}


def fitted(picture: Image.Image, fit: str, rows: int, columns: int) -> Image.Image:
    """picture in this size. fit: one of FITS."""
    size = (columns, rows)
    return picture if picture.size == size else FITS[fit](picture, size)


class AnotherLight(Effect):
    """The one part that draws nothing itself. The effect that has it takes picture(),
    not its pixels, as there may be none."""

    NAME = "Another light"
    CATEGORY = "Matrix"
    SUMMARY = "Shows what another light shows, and follows the music as that does."
    SEARCH_WORDS = ("copy", "mirror", "strip", "virtual")
    USES_ROWS = True
    ONLY_AS_PART = True
    # That light has them all itself.
    HIDDEN_KEYS: ClassVar[list[str]] = [
        "background_brightness",
        "background_color",
        "blur",
        "brightness",
        "diag",
        "flip",
        "mirror",
    ]

    class Config(Effect.Config):
        virtual_id: Annotated[
            VirtualIdSetting,
            InForms(
                title="Light",
                help="The light whose picture you see here. Until you choose one, all "
                "of the effect stays dark.",
            ),
        ] = Field(VirtualId(""), description="The virtual to show")
        fit: Annotated[
            str,
            OneOf(list(FITS)),
            InForms(
                help="What to do when that light has more or fewer LEDs or rows than "
                "this one.",
                labels={"stretch": "Stretch", "tile": "Repeat"},
                advanced=True,
            ),
        ] = Field("stretch", description="How to fit its picture to this virtual")

    config = TypedConfig(Config)

    def picture(self, rows: int, columns: int) -> Image.Image | None:
        """What that light shows now, in this size. None if no light is chosen, or it
        is gone or has shown nothing yet."""
        config = self.config
        light = self._ledfx.virtuals.get(config.virtual_id)
        picture = None if light is None else picture_of(light)
        if picture is None:
            return None
        return fitted(picture, config.fit, rows, columns)
