import logging
import os
from typing import Annotated, ClassVar

from PIL import Image
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, OneOf, PictureSrc
from ledfx.configuration.plugin import TypedConfig
from ledfx.consts import LEDFX_ASSETS_PATH
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.twod import Twod
from ledfx.effects.utils.image_asset import ImageAsset, LoadedImage
from ledfx.utils import get_icon_path

_LOGGER = logging.getLogger(__name__)


class Imagespin(Twod):
    NAME = "Image"
    CATEGORY = "Matrix"
    # image spin supports alpha so allow background color
    HIDDEN_KEYS: ClassVar[list[str]] = ["speed", "mirror", "flip", "blur", "album_art"]
    ADVANCED_KEYS = Twod.ADVANCED_KEYS + ["pattern", "bilinear"]

    class Config(Twod.Config):
        pattern: bool = Field(False, description="use a test pattern")
        frequency_range: Annotated[
            str, OneOf(list(AudioReactiveEffect.POWER_FUNCS_MAPPING.keys()))
        ] = Field(
            "Lows (beat+bass)", description="Frequency range for the beat detection"
        )
        multiplier: CoercedFloat = Field(
            0.5,
            description="Applied to the audio input to amplify effect",
            ge=0.0,
            le=1.0,
        )
        min_size: CoercedFloat = Field(
            0.3, description="The minimum size multiplier for the image", ge=0.0, le=1.0
        )
        bilinear: bool = Field(
            False,
            description="default NEAREST, use BILINEAR for smoother scaling, expensive on runtime takes a few ms",
        )
        spin: bool = Field(False, description="spin image according to filter impulse")
        clip: bool = Field(
            False,
            description="When spinning the image, force fit to frame, or allow clipping",
        )
        image_source: PictureSrc = Field("", description="Load image from")
        album_art: bool = Field(
            False, description="Configuration for Album art display"
        )

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        # Before super().__init__, whose first config_updated uses it.
        self.image = ImageAsset(ledfx, self, get_icon_path("tray.png"))
        self.loaded: LoadedImage | None = None
        self.bass_image: Image.Image | None = None
        super().__init__(ledfx, config)
        self.spin = 0.0

    def config_updated(self, config):
        super().config_updated(config)

        self.clip = self.config.clip
        self.min_size = self.config.min_size
        self.power_func = self.POWER_FUNCS_MAPPING[self.config.frequency_range]
        self.do_spin = self.config.spin
        self.resize = (
            Image.Resampling.BILINEAR
            if self.config.bilinear
            else Image.Resampling.NEAREST
        )
        self.album_art = self.config.album_art
        self.init = True
        self.image.try_a_failed_location_again()

    def image_loaded(self, loaded: LoadedImage) -> None:
        """Loop, holding self.lock: draw the new image from the next frame."""
        if self.loaded is not None:
            self.loaded.close()
        self.loaded = loaded
        self.init = True

    def audio_data_updated(self, data):
        # Get filtered bar power
        self.bar = getattr(data, self.power_func)() * self.config.multiplier * 2

    def do_once(self):
        super().do_once()
        if self.config.pattern:
            self.image.request(
                os.path.join(LEDFX_ASSETS_PATH, "test_images", "TVTestPattern.png")
            )
        else:
            # Blank or empty: the LedFx tray icon.
            self.image.request(self.config.image_source)
        if self.loaded is None:  # until the image arrives, draw nothing
            self.bass_image = None
            return
        # A copy: the loaded image stays as it is for the next do_once.
        self.bass_image = self.loaded.image.copy()
        if not self.loaded.is_fallback:
            _LOGGER.info("pre scaled %s", self.bass_image.size)

            if self.bass_image.mode != "RGBA":
                # If it doesn't have an alpha channel, create a new image with an alpha channel
                image_with_alpha = Image.new(
                    "RGBA", self.bass_image.size, (255, 255, 255, 255)
                )  # Create a white image with an alpha channel
                image_with_alpha.paste(
                    self.bass_image, (0, 0)
                )  # Paste the original image onto the new one
                self.bass_image = image_with_alpha

        # preserve image resolution for manipulation, but don't expand it
        self.bass_image.thumbnail(
            (
                min(self.r_width * 4, self.bass_image.width),
                min(self.r_height * 4, self.bass_image.height),
            )
        )

        self.init = False

    def draw(self):
        if self.init:
            self.do_once()
        if self.bass_image is None:
            return  # the image has not arrived yet: a blank frame

        if self.album_art:
            size = 1.0
            spin = 1.0
        elif self.test:
            size = 1.0
            spin = 1.0
            self.draw_test(self.m_draw)
        else:
            size = self.bar + self.min_size
            spin = self.bar

        image_w = int(self.r_width * size)
        image_h = int(self.r_height * size)

        if image_w > 0 and image_h > 0:
            # A copy to manipulate: thumbnail() below resizes in place, and
            # bass_image keeps its size for the next frame.
            if self.do_spin:
                self.spin = (self.spin + spin) % 360.0
                spin_img = self.bass_image.rotate(self.spin, expand=self.clip)
            else:
                spin_img = self.bass_image.copy()

            # resize bass_image to fit in the target
            spin_img.thumbnail(
                (image_w, image_h),
                self.resize,
            )

            # render bass_sized_img into self.matrix centered with alpha
            self.matrix.paste(
                spin_img,
                (
                    int((self.r_width - spin_img.width) / 2),
                    int((self.r_height - spin_img.height) / 2),
                ),
                spin_img,
            )
