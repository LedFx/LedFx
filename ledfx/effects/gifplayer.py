import logging
import os

from PIL import Image, ImageSequence
from pydantic import Field

from ledfx.configuration.fields import CoercedInt, PictureSrc
from ledfx.configuration.plugin import TypedConfig
from ledfx.consts import LEDFX_ASSETS_PATH
from ledfx.effects.gifbase import GifBase
from ledfx.effects.twod import Twod
from ledfx.effects.utils.image_asset import ImageAsset, LoadedImage

_LOGGER = logging.getLogger(__name__)


def frame_after(steps: int, frame_count: int, bounce: bool) -> int:
    """The index of the frame a GIF shows so many steps after its first one.
    Bouncing, it plays forwards, then backwards."""
    if not bounce or frame_count == 1:
        return steps % frame_count
    there_and_back = 2 * (frame_count - 1)
    step = steps % there_and_back
    return min(step, there_and_back - step)


class GifPlayer(Twod, GifBase):
    NAME = "GIF Player"
    CATEGORY = "Matrix"
    # background color makes no sense with gifs, just hide it
    HIDDEN_KEYS = Twod.HIDDEN_KEYS + [
        "gradient",
        "background_color",
        "background_brightness",
        "background_mode",
    ]
    ADVANCED_KEYS = Twod.ADVANCED_KEYS + ["blur", "resize_method"]
    DEFAULT_GIF_PATH = os.path.join(LEDFX_ASSETS_PATH, "animated.gif")

    class Config(Twod.Config, GifBase.Config):
        image_location: PictureSrc = Field(
            "", description="Load GIF from URL/local file"
        )
        bounce: bool = Field(False, description="Bounce the GIF instead of looping")
        gif_fps: CoercedInt = Field(
            10, description="How fast to play the gif", ge=1, le=60
        )

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        # Before super().__init__, whose first config_updated uses it.
        self.image = ImageAsset(ledfx, self, self.DEFAULT_GIF_PATH)
        self.loaded: LoadedImage | None = None
        self.frames: list[Image.Image] = []  # none until the GIF arrives
        super().__init__(ledfx, config)

    def config_updated(self, config):
        super().config_updated(config)
        self.gif_fps = self.config.gif_fps
        self.bounce = self.config.bounce
        self.init = True
        self.image.try_a_failed_location_again()

    def image_loaded(self, loaded: LoadedImage) -> None:
        """Loop, holding self.lock: play the new GIF from the next frame."""
        if self.loaded is not None:
            self.loaded.close()
        self.loaded = loaded
        self.init = True

    def audio_data_updated(self, data):
        # Non-reactive by design - do nothing
        return

    def do_once(self):
        super().do_once()
        # Blank or empty: the animated LedFx logo.
        self.image.request(self.config.image_location)
        if self.loaded is not None:  # until the GIF arrives, draw nothing
            self.process_gif(self.loaded.image)
            # Seed the frame data with the first frame
            self.frame_data = self.frames[0]
        self.gif_frame_duration = 1 / self.gif_fps
        self.last_frame_time = self.now

    def draw(self):
        if not self.frames:
            return  # the GIF has not arrived yet: a blank frame
        self.step_gif_if_time_elapsed()
        self.matrix.paste(self.frame_data)

    def step_gif_if_time_elapsed(self):
        """
        Steps the GIF on by as many of its frames as the time that has
        elapsed, which may be none or several. What is left of a frame's time
        counts for the next step, so the GIF keeps its pace at any frame rate.
        """
        elapsed = self.now - self.last_frame_time
        steps = int(elapsed / self.gif_frame_duration)
        self.last_frame_time += steps * self.gif_frame_duration
        self.steps_played += steps
        self.frame_data = self.frames[
            frame_after(self.steps_played, len(self.frames), self.bounce)
        ]

    def process_gif(self, gif: Image.Image) -> None:
        """
        Process the GIF frames and store them in the frames object.

        This method iterates over each frame of the GIF, applies necessary transformations,
        and stores the processed frames. The GIF stays open: do_once re-runs
        on matrix/rotation changes and processes it again.

        Returns:
            None
        """
        # do_once re-runs on matrix/rotation changes; start from an empty frame list.
        self.frames = []
        self.steps_played = 0
        black_background = Image.new("RGBA", gif.size, (0, 0, 0))
        # For every frame
        for frame in ImageSequence.Iterator(gif):
            raw_frame_data = frame.convert("RGBA")
            # We need to alpha composite to change the white to black for transparent pixels
            composite_frame_data = Image.alpha_composite(
                black_background, raw_frame_data
            )
            # Resize the gif to the matrix size

            final_frame_data = composite_frame_data.resize(
                (self.r_width, self.r_height), resample=self.resize_method
            )
            # Add the frame to our frames object
            self.frames.append(final_frame_data)
