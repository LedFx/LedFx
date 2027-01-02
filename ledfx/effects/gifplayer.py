import logging
import os
from dataclasses import dataclass
from typing import Annotated

from PIL import Image, ImageSequence
from pydantic import Field

from ledfx.configuration.fields import CoercedInt, InForms, PictureSrc
from ledfx.configuration.plugin import TypedConfig
from ledfx.consts import LEDFX_ASSETS_PATH
from ledfx.effects.gifbase import GifBase
from ledfx.effects.twod import Twod
from ledfx.effects.utils.image_asset import ImageAsset, LoadedImage
from ledfx.utils import on_black

_LOGGER = logging.getLogger(__name__)


def frame_after(steps: int, frame_count: int, bounce: bool) -> int:
    """The index of the frame a GIF shows so many steps after its first one.
    Bouncing, it plays forwards, then backwards."""
    if not bounce or frame_count == 1:
        return steps % frame_count
    there_and_back = 2 * (frame_count - 1)
    step = steps % there_and_back
    return min(step, there_and_back - step)


@dataclass(frozen=True)
class FramesOfMatrixSize:
    """GifPlayer's FrameRecipe: every frame of the GIF on black, resized to
    the matrix. It runs in the executor, as part of the load."""

    width: int
    height: int
    resample: int

    def __call__(self, loaded: LoadedImage) -> list[Image.Image]:
        return [
            on_black(frame).resize((self.width, self.height), self.resample)
            for frame in ImageSequence.Iterator(loaded.image)
        ]


class GifPlayer(Twod, GifBase):
    NAME = "GIF Player"
    CATEGORY = "Matrix"
    SUMMARY = "Plays an animated picture at its own speed, whatever the music does."
    SEARCH_WORDS = ("animation", "video", "film", "image", "photo", "clip")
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
        image_location: Annotated[
            PictureSrc, InForms(title="Picture", help="What the light shows.")
        ] = Field("", description="Load GIF from URL/local file")
        bounce: Annotated[
            bool,
            InForms(
                help="At the end it plays backwards to the start. Off: it starts "
                "again at the beginning."
            ),
        ] = Field(False, description="Bounce the GIF instead of looping")
        gif_fps: Annotated[
            CoercedInt,
            InForms(help="How many frames of the GIF play per second."),
        ] = Field(10, description="How fast to play the gif", ge=1, le=60)

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        # Before super().__init__, whose first config_updated uses it.
        self.image = ImageAsset(ledfx, self.DEFAULT_GIF_PATH)
        self.loaded: LoadedImage | None = None
        self.frames: list[Image.Image] = []  # none until the GIF arrives
        self.steps_played = 0
        self.last_frame_time = 0.0
        super().__init__(ledfx, config)

    def config_updated(self, config):
        super().config_updated(config)
        self.gif_frame_duration = 1 / self.config.gif_fps
        self.bounce = self.config.bounce
        self.image.try_a_failed_location_again()

    def image_loaded(self, loaded: LoadedImage) -> None:
        """Loop, holding self.lock: play the new GIF from the next frame. The same
        one goes on, at its new size."""
        previous = self.loaded
        self.loaded = loaded
        self.frames = loaded.frames
        if not loaded.shows_the_same_as(previous):
            self.steps_played = 0
            self.last_frame_time = self.now
        if previous is not None:
            previous.close()

    def audio_data_updated(self, data):
        # Non-reactive by design - do nothing
        return

    def do_once(self):
        super().do_once()
        # Blank or empty: the animated LedFx logo.
        self.image.request(
            self,
            self.config.image_location,
            FramesOfMatrixSize(self.r_width, self.r_height, self.resize_method),
        )

    def draw(self):
        if self.frames:  # none until the GIF arrives: a blank frame
            self.step_gif_if_time_elapsed()
            self.matrix.paste(self.frame_data)
        if self.test:
            self.draw_test(self.m_draw)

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
