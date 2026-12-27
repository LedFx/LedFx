import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, ClassVar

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
from ledfx.effects.parts import EffectWithParts, image_of
from ledfx.errors import NotFound, Unavailable
from ledfx.messages import Message

if TYPE_CHECKING:
    from ledfx.virtuals import VirtualManager

_LOGGER = logging.getLogger(__name__)

# The settings that name another virtual, and the icon that the page of LedFx 2 gives the
# helper it makes for each. It calls that one "<light>-mask".
HELPER_ICONS = {
    "mask": "mdi:guy-fawkes-mask",
    "foreground": "mdi:star",
    "background": "mdi:wallpaper",
}


class BlendVirtual:
    def __init__(
        self,
        virtual_id: VirtualId,
        virtuals: "VirtualManager",
        fallback_shape: tuple[int, int],
    ):
        self.target_rows = fallback_shape[0]
        self.target_columns = fallback_shape[1]
        # A missing source virtual raises NotFound: render skips the frame.
        virtual = virtuals.get(virtual_id)
        if virtual is None:
            raise NotFound("Virtual", virtual_id)
        self.rows = virtual.config.rows
        self.columns = int(virtual.pixel_count / self.rows)
        self.matching = (
            self.rows == fallback_shape[0] and self.columns == fallback_shape[1]
        )
        # Store reference to active_effect to avoid race condition where effect
        # is deactivated between hasattr check and get_matrix() call
        active_effect = virtual.active_effect
        shows_it = virtual.draft is None
        if shows_it and active_effect and hasattr(active_effect, "matrix"):
            self.matrix = active_effect.get_matrix()
        else:
            # A virtual has no such attribute before its first frame.
            frame = getattr(virtual, "assembled_frame", None)
            if frame is None:
                raise Unavailable(
                    f"A frame of virtual '{virtual_id}'",
                    told=Message(
                        "light_shown_nothing_yet",
                        "Light '{id}' has shown nothing yet.",
                        id=virtual_id,
                    ),
                )
            # An effect draws one pixel for each group of the light's.
            pixels = np.repeat(frame, virtual.group_size, axis=0)
            self.matrix = image_of(pixels, self.rows, self.columns)


def stretch_2d_full(blend_virtual):
    if blend_virtual.matching:
        return blend_virtual.matrix

    # use pillow to strect blend_virtual.matrix to blend_virtual.target_rows, blend_virtual.target_columns
    resized = blend_virtual.matrix.resize(
        (blend_virtual.target_columns, blend_virtual.target_rows)
    )
    return resized


def stretch_2d_tile(blend_virtual):
    if blend_virtual.matching:
        return blend_virtual.matrix

    # Get the source image dimensions
    src_width, src_height = blend_virtual.matrix.size

    # Create a new image with the target dimensions
    target_image = Image.new(
        "RGB", (blend_virtual.target_columns, blend_virtual.target_rows)
    )

    # Tile the source image to fill the new image
    for i in range(0, blend_virtual.target_columns, src_width):
        for j in range(0, blend_virtual.target_rows, src_height):
            # Paste the source image at the current position
            target_image.paste(blend_virtual.matrix, (i, j))

    return target_image


Stretch = Callable[[BlendVirtual], Image.Image]
STRETCH_FUNCS_MAPPING: dict[str, Stretch] = {
    "2d full": stretch_2d_full,
    "2d tile": stretch_2d_tile,
}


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
            OneOf(list(STRETCH_FUNCS_MAPPING.keys())),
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
            OneOf(list(STRETCH_FUNCS_MAPPING.keys())),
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
            OneOf(list(STRETCH_FUNCS_MAPPING.keys())),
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

    # Why the last frame was skipped, to log each reason once
    not_ready_reason: str | None = None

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

        self.mask_stretch_func = STRETCH_FUNCS_MAPPING[self.config.mask_stretch]
        self.foreground_stretch_func = STRETCH_FUNCS_MAPPING[
            self.config.foreground_stretch
        ]
        self.background_stretch_func = STRETCH_FUNCS_MAPPING[
            self.config.background_stretch
        ]

    def _picture(
        self, name: str, light_id: VirtualId, stretch: Stretch
    ) -> Image.Image | None:
        """What is to be seen for one of PARTS: what the chosen light shows, else the
        part. None when neither is chosen. Raises when the light has shown nothing
        yet."""
        shape = (self.rows, self.columns)
        if not light_id:
            return self.picture_of_part(name, *shape)
        return stretch(BlendVirtual(light_id, self._ledfx.virtuals, shape))

    def render(self):
        pictures: list[Image.Image | None] = []
        problems: list[str] = []
        for name, light_id, stretch in (
            ("mask", self.mask, self.mask_stretch_func),
            ("foreground", self.foreground, self.foreground_stretch_func),
            ("background", self.background, self.background_stretch_func),
        ):
            try:
                pictures.append(self._picture(name, light_id, stretch))
            except Exception as e:  # noqa: BLE001
                # if we are in race condition start up scenarios, all sorts of odd things can happen
                # don't try to fake it, just skip this render frame until things settle down
                problems.append(str(e))
        if problems:
            if problems[0] != self.not_ready_reason:
                _LOGGER.warning(
                    "Virtual %s Blender virtuals not ready: %s",
                    self._virtual.name,
                    problems[0],
                )
            self.not_ready_reason = problems[0]
            return
        self.not_ready_reason = None

        mask_image, fore_image, back_image = pictures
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
