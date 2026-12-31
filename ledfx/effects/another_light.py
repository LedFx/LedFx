"""What another light shows, as a part of an effect."""

from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, ClassVar

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from pydantic import Field

from ledfx.configuration.fields import InForms, OneOf, VirtualId, VirtualIdSetting
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import Effect
from ledfx.effects.twod import Twod, image_of

if TYPE_CHECKING:
    from ledfx.virtuals import Virtual

ANOTHER_LIGHT = "another_light"  # its type


def picture_of(light: "Virtual") -> Image.Image | None:
    """What light shows now, before the main brightness, which dims only what goes to
    LEDs. None if it has shown nothing yet."""
    # Taken once, as the light can get another effect at any time.
    effect = light.active_effect
    is_plain = light.draft is None and not light.is_recolored
    if is_plain and isinstance(effect, Twod):
        picture = effect.get_matrix()
        if picture is not None:
            return picture
    frame = light.undimmed_frame
    return None if frame is None else _on_leds_of(light, frame)


def _on_leds_of(light: "Virtual", drawn: NDArray[np.floating]) -> Image.Image | None:
    """The picture that light makes of the pixels of its effect, which draws one for
    each group of LEDs. None if they are from before the light got its size."""
    rows = light.config.rows
    columns = light.pixel_count // rows
    pixels = np.repeat(drawn, light.group_size, axis=0)
    if columns == 0 or len(pixels) < rows * columns:
        return None
    return image_of(pixels, rows, columns)


def with_every_led(light: "Virtual", picture: Image.Image) -> Image.Image:
    """A picture of light, also if its effect drew it with one pixel for each group."""
    if light.group_size == 1 or picture.width == light.pixel_count // light.config.rows:
        return picture
    drawn = np.asarray(picture.convert("RGB"), dtype=float).reshape(-1, 3)
    return _on_leds_of(light, drawn) or picture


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
    SUMMARY = (
        "Shows what another light shows, and follows the music as that light does."
    )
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
                help="The light whose picture you see here. Until you choose one, the "
                "whole effect stays dark.",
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
        if light is None or picture is None:
            return None
        if config.fit == "tile" and picture.size != (columns, rows):
            picture = with_every_led(light, picture)
        return fitted(picture, config.fit, rows, columns)
