from collections.abc import Mapping
from typing import Annotated, ClassVar

import numpy as np
from PIL import Image, ImageOps
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.parts import EffectWithParts

# The parts, and the icon that the page of LedFx 2 gave the light it made for each. It
# called that one "<light>-mask".
HELPER_ICONS = {
    "mask": "mdi:guy-fawkes-mask",
    "foreground": "mdi:star",
    "background": "mdi:wallpaper",
}


class Blender(EffectWithParts):
    NAME = "Blender"
    CATEGORY = "Matrix"
    SUMMARY = (
        "Mixes two effects by the brightness of a third, and follows the music only "
        "as they do."
    )
    SEARCH_WORDS = ("mask", "overlay", "layers", "combine")
    USES_ROWS = True
    PARTS: ClassVar[Mapping[str, InForms]] = {
        "mask": InForms(
            title="Mask",
            help="It decides what you see: the foreground where it is bright, the "
            "background where it is dark. Until you choose something for it, this "
            "light stays dark.",
        ),
        "foreground": InForms(
            title="Foreground",
            help="What you see where the mask is bright. Until you choose something "
            "for it, this light stays dark.",
        ),
        "background": InForms(
            title="Background",
            help="What you see where the mask is dark. Until you choose something for "
            "it, this light stays dark.",
        ),
    }
    # Only its brightness counts.
    PARTS_WITHOUT_COLORS = ("mask",)
    HIDDEN_KEYS: ClassVar[list[str]] = [
        "background_color",
        "background_brightness",
        "blur",
    ]

    class Config(EffectWithParts.Config):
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
                help="At 100% the two mix by how bright the mask is. Below that"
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
        self.invert_mask = self.config.invert_mask
        self.mask_cutoff = self.config.mask_cutoff

    def render(self):
        mask_image, fore_image, back_image = (
            self.picture_of_part(name, self.rows, self.columns) for name in self.PARTS
        )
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
