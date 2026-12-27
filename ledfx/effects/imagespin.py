import os
from dataclasses import dataclass
from typing import Annotated, ClassVar

from PIL import Image
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, InForms, PictureSrc
from ledfx.configuration.plugin import TypedConfig
from ledfx.consts import LEDFX_ASSETS_PATH
from ledfx.effects.audio import FrequencyRange
from ledfx.effects.twod import Twod
from ledfx.effects.utils.image_asset import ImageAsset, LoadedImage
from ledfx.utils import get_icon_path


@dataclass(frozen=True)
class ShrunkToFit:
    """Image's FrameRecipe: the picture in RGBA, shrunk to fit a box when it
    is larger. It runs in the executor, as part of the load."""

    width: int
    height: int

    def __call__(self, loaded: LoadedImage) -> list[Image.Image]:
        picture = loaded.image.copy()
        if picture.mode != "RGBA":
            # Without an alpha channel: a white image that has one, with the
            # picture pasted onto it
            image_with_alpha = Image.new("RGBA", picture.size, (255, 255, 255, 255))
            image_with_alpha.paste(picture, (0, 0))
            picture = image_with_alpha
        picture.thumbnail((self.width, self.height))
        return [picture]


class Imagespin(Twod):
    NAME = "Image"
    CATEGORY = "Matrix"
    SUMMARY = (
        "Shows a picture or photo of yours that grows with the bass, and can spin."
    )
    SEARCH_WORDS = ("photograph", "logo", "cover", "png", "jpg")
    # image spin supports alpha so allow background color
    HIDDEN_KEYS: ClassVar[list[str]] = ["speed", "mirror", "flip", "blur", "album_art"]
    ADVANCED_KEYS = Twod.ADVANCED_KEYS + ["pattern", "bilinear"]

    class Config(Twod.Config):
        pattern: Annotated[
            bool,
            InForms(
                title="Show a test card",
                help="A picture for checking colors, in place of yours.",
            ),
        ] = Field(False, description="use a test pattern")
        frequency_range: FrequencyRange = Field(
            "Lows (beat+bass)", description="Frequency range for the beat detection"
        )
        multiplier: Annotated[
            CoercedFloat,
            InForms(
                title="Reactivity",
                help="How much the picture grows with the sound, and turns while Spin "
                "is on. At 0 the sound changes nothing.",
                percent_of=1,
            ),
        ] = Field(
            0.5,
            description="Applied to the audio input to amplify effect",
            ge=0.0,
            le=1.0,
        )
        min_size: Annotated[
            CoercedFloat,
            InForms(
                title="Smallest size",
                help="How much of the matrix's width and height the picture may fill "
                "in silence. A picture with fewer pixels than that is not "
                "enlarged.",
                percent_of=1,
            ),
        ] = Field(
            0.3, description="The minimum size multiplier for the image", ge=0.0, le=1.0
        )
        bilinear: Annotated[
            bool,
            InForms(
                title="Smooth picture",
                help="Looks better when the picture grows or turns, and takes LedFx a "
                "little longer.",
            ),
        ] = Field(
            False,
            description="default NEAREST, use BILINEAR for smoother scaling, expensive on runtime takes a few ms",
        )
        spin: Annotated[bool, InForms(help="The picture turns with the sound.")] = (
            Field(False, description="spin image according to filter impulse")
        )
        clip: Annotated[
            bool,
            InForms(
                title="Keep the corners",
                help="Makes the picture smaller while it turns, so that all of it "
                "stays in sight. Off: its corners are cut off.",
            ),
        ] = Field(
            False,
            description="When spinning the image, force fit to frame, or allow clipping",
        )
        image_source: Annotated[
            PictureSrc, InForms(title="Picture", help="What the light shows.")
        ] = Field("", description="Load image from")
        album_art: bool = Field(
            False, description="Configuration for Album art display"
        )

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        # Before super().__init__, whose first config_updated uses it.
        self.image = ImageAsset(ledfx, get_icon_path("tray.png"))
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
        previous = self.loaded
        self.loaded = loaded
        self.bass_image = loaded.frames[0]
        if previous is not None:
            previous.close()

    def audio_data_updated(self, data):
        # Get filtered bar power
        self.bar = getattr(data, self.power_func)() * self.config.multiplier * 2

    def do_once(self):
        super().do_once()
        if self.config.pattern:
            location = os.path.join(
                LEDFX_ASSETS_PATH, "test_images", "TVTestPattern.png"
            )
        else:
            # Blank or empty: the LedFx tray icon.
            location = self.config.image_source
        # preserve image resolution for manipulation, but don't expand it
        self.image.request(
            self, location, ShrunkToFit(self.r_width * 4, self.r_height * 4)
        )

    def draw(self):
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
                self.spin = (self.spin + spin * self.steps_passed) % 360.0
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
