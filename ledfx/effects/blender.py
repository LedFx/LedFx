from typing import Annotated, ClassVar

import numpy as np
from PIL import Image, ImageOps
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import (
    CoercedFloat,
    InForms,
    OneOf,
    VirtualId,
    VirtualIdSetting,
)
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.another_light import fitted, picture_of
from ledfx.effects.parts import EffectWithParts

# The settings that name another virtual, and the icon that the page of LedFx 2 gives the
# helper it makes for each. It calls that one "<light>-mask".
HELPER_ICONS = {
    "mask": "mdi:guy-fawkes-mask",
    "foreground": "mdi:star",
    "background": "mdi:wallpaper",
}


# The fit of a setting, as another_light.FITS calls it.
FIT_OF = {"2d full": "stretch", "2d tile": "tile"}


class Blender(EffectWithParts):
    NAME = "Blender"
    CATEGORY = "Matrix"
    SUMMARY = (
        "Mixes what two other lights show, by the brightness of a third, and "
        "follows the music only as they do."
    )
    SEARCH_WORDS = ("mask", "overlay", "layers", "combine")
    USES_ROWS = True
    PARTS = ("mask", "foreground", "background")
    # Only its brightness counts.
    PARTS_WITHOUT_COLORS = ("mask",)
    HIDDEN_KEYS: ClassVar[list[str]] = [
        "background_color",
        "background_brightness",
        "blur",
    ]

    class Config(EffectWithParts.Config):
        mask_stretch: Annotated[
            str,
            OneOf(list(FIT_OF)),
            InForms(
                title="Fit of the mask",
                help="What to do when the light it comes from has more or fewer LEDs or "
                "rows than this one.",
                advanced=True,
            ),
        ] = Field(
            "2d full",
            description="How to stretch the mask source pixles to the effect pixels",
        )
        background_stretch: Annotated[
            str,
            OneOf(list(FIT_OF)),
            InForms(
                title="Fit of the background",
                help="What to do when the light it comes from has more or fewer LEDs or "
                "rows than this one.",
                advanced=True,
            ),
        ] = Field(
            "2d full",
            description="How to stretch the background source pixles to the effect pixels",
        )
        foreground_stretch: Annotated[
            str,
            OneOf(list(FIT_OF)),
            InForms(
                title="Fit of the foreground",
                help="What to do when the light it comes from has more or fewer LEDs or "
                "rows than this one.",
                advanced=True,
            ),
        ] = Field(
            "2d full",
            description="How to stretch the foreground source pixles to the effect pixels",
        )
        mask: Annotated[
            VirtualIdSetting,
            InForms(
                help="The light that decides what you see: the foreground where it is "
                "bright, the background where it is dark. Until you choose one, "
                "this light stays dark.",
                made_for_it_icon=HELPER_ICONS["mask"],
            ),
        ] = Field(
            VirtualId(""),
            description="The virtual from which to source the mask",
        )
        foreground: Annotated[
            VirtualIdSetting,
            InForms(
                help="The light that you see where the mask is bright. Until you "
                "choose one, this light stays dark.",
                made_for_it_icon=HELPER_ICONS["foreground"],
            ),
        ] = Field(
            VirtualId(""),
            description="The virtual from which to source the foreground",
        )
        background: Annotated[
            VirtualIdSetting,
            InForms(
                help="The light that you see where the mask is dark. Until you "
                "choose one, this light stays dark.",
                made_for_it_icon=HELPER_ICONS["background"],
            ),
        ] = Field(
            VirtualId(""),
            description="The virtual from which to source the background",
        )
        invert_mask: Annotated[
            bool,
            InForms(
                title="Invert the mask",
                help="You see the foreground where the mask is dark, and the "
                "background where it is bright.",
            ),
        ] = Field(False, description="Switch Foreground and Background")
        mask_cutoff: Annotated[
            CoercedFloat,
            InForms(
                title="Cut-off of the mask",
                help="At 100% the two lights mix by how bright the mask is. Below that"
                " each place shows one of them, and the lower it is, the brighter"
                " the mask has to be for the foreground.",
                percent_of=1,
            ),
        ] = Field(
            1.0,
            description="1 default = luminance as alpha, anything below 1 is mask cutoff",
            ge=0.01,
            le=1.0,
        )

    config = TypedConfig(Config)

    @override
    def on_activate(self, pixel_count: int) -> None:
        self._take_shape()

    @override
    def set_init(self) -> None:
        super().set_init()
        if self._virtual is not None:
            self._take_shape()

    def _take_shape(self) -> None:
        # TODO: refactor to shape tuples instead of rows and columns
        self.rows = self._virtual.config.rows
        self.columns = int(self.pixel_count / self.rows)

    def config_updated(self, config):
        super().config_updated(config)
        # TODO: Ensure virtual names are mangled the same as during virtual creation,
        # for now rely on exactness from user or front end
        self.mask = self.config.mask
        self.foreground = self.config.foreground
        self.background = self.config.background
        self.invert_mask = self.config.invert_mask
        self.mask_cutoff = self.config.mask_cutoff

    def _picture(self, name: str, fit: str) -> Image.Image | None:
        """What is to be seen for one of PARTS: what the chosen light shows, else the
        part. None when there is neither."""
        light_id = self.light_for(name)
        if not light_id:
            return self.picture_of_part(name, self.rows, self.columns)
        light = self._ledfx.virtuals.get(light_id)
        picture = None if light is None else picture_of(light)
        if picture is None:
            return None
        return fitted(picture, FIT_OF[fit], self.rows, self.columns)

    def render(self):
        mask_image = self._picture("mask", self.config.mask_stretch)
        fore_image = self._picture("foreground", self.config.foreground_stretch)
        back_image = self._picture("background", self.config.background_stretch)
        if mask_image is None or fore_image is None or back_image is None:
            self.pixels[:] = 0  # there is nothing to mix
            return
        mask_image = mask_image.convert("L")

        if self.mask_cutoff < 1.0:
            cutoff = int(255 * (1 - self.mask_cutoff))
            mask_image = mask_image.point(lambda p: 255 if p > cutoff else 0)

        if self.invert_mask:
            mask_image = ImageOps.invert(mask_image)

        blend_image = Image.composite(fore_image, back_image, mask_image)

        rgb_array = np.frombuffer(blend_image.tobytes(), dtype=np.uint8)
        rgb_array = rgb_array.astype(np.float32)
        rgb_array = rgb_array.reshape(int(rgb_array.shape[0] / 3), 3)

        copy_length = min(self.pixels.shape[0], rgb_array.shape[0])
        self.pixels[:copy_length, :] = rgb_array[:copy_length, :]
