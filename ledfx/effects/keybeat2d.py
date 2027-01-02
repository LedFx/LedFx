import logging
import os
from dataclasses import dataclass
from typing import Annotated

from PIL import Image, ImageEnhance, ImageSequence
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat, CoercedInt, InForms, PictureSrc
from ledfx.configuration.plugin import TypedConfig
from ledfx.consts import LEDFX_ASSETS_PATH
from ledfx.effects.gifbase import GifBase
from ledfx.effects.twod import Twod
from ledfx.effects.utils.image_asset import ImageAsset, LoadedImage
from ledfx.utils import (
    builtin_src,
    clip_at_limit,
    extract_positive_integers,
    get_mono_font,
    on_black,
)

_LOGGER = logging.getLogger(__name__)

# The frames on the beat of LedFx's own animations, all of which are as long
OWN_BEAT_FRAMES = "0 8 16 24"
# Those of older ones that LedFx's presets had until 3.0.0rc1. Another animation shows
# in place of each now, and these numbers don't fit it.
_OLD_BEAT_FRAMES = {
    "builtin://blade.webp": "0 10 20 30 40 54 65 75 83 92 103 110 120 130 140 150 "
    "159 170 178 188 198 213 222 225 228 231",
    "builtin://bruces1.gif": "0 12 20 30 41 57 72 82 96 107 119 127",
    "builtin://bumble.gif": "0 9 19 29 39 49 57",
    "builtin://caddy.gif": "8 18 29 41 50 60 70 80 90 98 106 114 125 135 142 150 160 "
    "170 180 190 197 207",
    "builtin://cat-space.gif": "3 8",
    "builtin://catfixed.gif": "2 7 12 18 23 29 33 38 42 47 51 57 61",
    "builtin://dancing.gif": "4 0",
    "builtin://moonman.gif": "0 7 13",
    "builtin://phoebe.gif": "3  15",
    "builtin://saturday.webp": "0 9 19 27 37 47 57 66 75 85 95 105 113 124 134 145 "
    "155 165 176 186 196 205 214 224 234 246 257 267 276",
    "builtin://snoopy.gif": "7 17 27 36 45",
    "builtin://sponge.gif": "0 4",
    "builtin://zilla1.gif": "2 7 10 15 21",
}


def beat_frames_now(picture: str, beat_frames: str) -> str:
    """The frames on the beat, but for those of an old preset of LedFx: the numbers
    that somebody chose stay."""
    if beat_frames and _OLD_BEAT_FRAMES.get(builtin_src(picture)) == beat_frames:
        return OWN_BEAT_FRAMES
    return beat_frames


@dataclass(frozen=True)
class SizedFrames:
    """Keybeat2d's FrameRecipe: every frame of the GIF on black, at a
    brightness, and stretched or fitted to the matrix. It runs in the
    executor, as part of the load. Recipes with the same values compare
    equal, so a config change that keeps them makes no frames."""

    brightness: float
    matrix_width: int
    matrix_height: int
    stretch_width: float  # of the GIF's own size, 1.0 being the same
    stretch_height: float
    force_fit: bool
    keep_aspect_ratio: bool
    resample: int

    def __call__(self, loaded: LoadedImage) -> list[Image.Image]:
        size = self._size_for(loaded)
        frames: list[Image.Image] = []
        for frame in ImageSequence.Iterator(loaded.image):
            brightened = ImageEnhance.Brightness(on_black(frame)).enhance(
                self.brightness
            )
            frames.append(brightened.resize(size, self.resample))
        return frames

    def _size_for(self, loaded: LoadedImage) -> tuple[int, int]:
        gif = loaded.image
        if not fills_the_matrix(self.force_fit, loaded):
            width = int(self.stretch_width * gif.width)
            height = int(self.stretch_height * gif.height)
        elif self.keep_aspect_ratio:
            scale = min(self.matrix_width / gif.width, self.matrix_height / gif.height)
            width, height = int(scale * gif.width), int(scale * gif.height)
        else:
            width, height = self.matrix_width, self.matrix_height
        return max(1, width), max(1, height)


def fills_the_matrix(force_fit: bool, loaded: LoadedImage) -> bool:
    """Whether the GIF is fitted to the matrix. The default flame always is."""
    return force_fit or loaded.is_fallback


class Keybeat2d(Twod, GifBase):
    NAME = "Keybeat2d"
    CATEGORY = "Matrix"
    SUMMARY = "Plays an animated picture in time with the beat."
    SEARCH_WORDS = ("gif", "animation", "image", "video", "dancing", "loop")
    # background colors make no sense with gifs, just hide them
    HIDDEN_KEYS = Twod.HIDDEN_KEYS + [
        "background_color",
        "background_brightness",
        "background_mode",
    ]
    ADVANCED_KEYS = Twod.ADVANCED_KEYS + [
        "deep_diag",
        "fake_beat",
        "pp_skip",
        "resize_method",
        "image_brightness",
    ]

    class Config(Twod.Config, GifBase.Config):
        stretch_horizontal: Annotated[
            CoercedInt,
            InForms(
                title="Width of the picture",
                help="Compared to its own width. It has no effect while Fill the "
                "matrix is on.",
                percent_of=100,
            ),
        ] = Field(
            100, description="Percentage of original to matrix width", ge=1, le=200
        )
        stretch_vertical: Annotated[
            CoercedInt,
            InForms(
                title="Height of the picture",
                help="Compared to its own height. It has no effect while Fill the "
                "matrix is on.",
                percent_of=100,
            ),
        ] = Field(
            100, description="Percentage of original to matrix height", ge=1, le=200
        )
        center_horizontal: Annotated[
            CoercedInt,
            InForms(
                help="How far to the right the picture moves, as a share of the "
                "matrix. Below 0, it moves left.",
                percent_of=100,
            ),
        ] = Field(
            0,
            description="Center offset in horizontal direction percent of matrix width",
            ge=-95,
            le=95,
        )
        center_vertical: Annotated[
            CoercedInt,
            InForms(
                help="How far down the picture moves, as a share of the matrix. Below "
                "0, it moves up.",
                percent_of=100,
            ),
        ] = Field(
            0,
            description="Center offset in vertical direction percent of matrix height",
            ge=-95,
            le=95,
        )
        image_location: Annotated[
            PictureSrc, InForms(title="Picture", help="What the light shows.")
        ] = Field("", description="Load gif from url or path")
        beat_frames: Annotated[
            str,
            InForms(
                title="Frames on the beat",
                help="The numbers of the frames to show on the beat, such as 0 8 16. "
                "The first frame is 0. If it's empty, each beat shows the next frame.",
            ),
        ] = Field("", description="Frame index to interpolate beats between")
        skip_frames: Annotated[
            str,
            InForms(
                title="Frames to leave out",
                help="Their numbers, such as 3 4 5. The first frame is 0.",
            ),
        ] = Field("", description="Frames to remove from gif animation")
        deep_diag: Annotated[
            bool,
            InForms(
                help="Draws the beats and the frames as a graph over the picture, to "
                "help find out what's going wrong."
            ),
        ] = Field(False, description="Diagnostic overlayed on matrix")
        fake_beat: Annotated[
            bool,
            InForms(
                title="Test beat",
                help="A steady beat instead of the one in the music. The picture still "
                "stops when it's silent.",
            ),
        ] = Field(False, description="Trigger test code with 0.05 beat per frame")
        keep_aspect_ratio: Annotated[
            bool,
            InForms(
                title="Keep the proportions",
                help="The picture isn't squeezed. Only works with Fill the matrix.",
            ),
        ] = Field(False, description="Preserve aspect ratio if force fit")
        force_fit: Annotated[
            bool,
            InForms(
                title="Fill the matrix",
                help="Makes the picture as large as the matrix.",
            ),
        ] = Field(False, description="Force fit to matrix")
        ping_pong_skip: Annotated[
            bool,
            InForms(
                title="Fewer beats at the turn",
                help="Leaves out a beat at each end, for frames on the beat that are "
                "close to the ends. Only with Bounce.",
            ),
        ] = Field(
            False,
            description="When ping pong, skip the first beat key frame on both ends, use when key beat frames are very close to start and ends only",
        )
        ping_pong: Annotated[
            bool,
            InForms(
                title="Bounce",
                help="At the end it plays backwards to the start. Off: it starts "
                "again at the beginning.",
            ),
        ] = Field(False, description="Play gif forward and reverse, not just loop")
        half_beat: Annotated[
            bool,
            InForms(
                title="Half speed",
                help="Beat frames come only on every second beat, so the picture moves "
                "half as fast.",
            ),
        ] = Field(False, description="half the beat input impulse, slow things down")
        image_brightness: Annotated[
            CoercedFloat,
            InForms(
                title="Brightness of the picture",
                help="At 100% it is as bright as in its file.",
                percent_of=1,
            ),
        ] = Field(1.0, description="Image brightness", ge=0.1, le=3.0)

    config = TypedConfig(Config)

    DEFAULT_GIF_PATH = os.path.join(LEDFX_ASSETS_PATH, "gifs", "flame.webp")

    beat = 0.0  # beat oscillator
    f_beat = 0.0  # fake beat oscillator
    last_beat = 0.0
    last_beat_t = float("-inf")
    frame_c = 0  # current frame index to render
    frame_s = 0  # seq frame index for when wrapping around
    beat_idx = 0  # which of the beat frames the beat is at
    suppress_beat = False
    min_vol_found_in_last_beat = False
    above_min_vol = False

    def __init__(self, ledfx, config):
        # Before super().__init__, whose first config_updated uses them.
        self.image = ImageAsset(ledfx, self.DEFAULT_GIF_PATH)
        self.loaded: LoadedImage | None = None  # none until the GIF arrives
        # The loaded frames to play, in order: references, not copies.
        self.frames: list[Image.Image] = []
        super().__init__(ledfx, config)

    def config_updated(self, config):
        super().config_updated(config)
        self.image_location = self.config.image_location

        self.ping_pong = self.config.ping_pong
        self.ping_pong_skip = self.config.ping_pong_skip
        self.fake_beat = self.config.fake_beat
        self.deep_diag = self.config.deep_diag
        self.half_beat = self.config.half_beat

        self.image.try_a_failed_location_again()
        self._prepare_frames()

    def image_loaded(self, loaded: LoadedImage) -> None:
        """Loop, holding self.lock: animate the new GIF from the next frame. The same
        one goes on, at its new size."""
        previous = self.loaded
        self.loaded = loaded
        if not loaded.shows_the_same_as(previous):
            self.frame_c = self.frame_s = self.beat_idx = 0
        self._prepare_frames()  # stops referring to the previous frames
        if previous is not None:
            previous.close()
        self.init = True

    def _prepare_frames(self) -> None:
        """Work out the frames to play, and the beat frames among them, from
        the loaded frames (none until the GIF arrives) and the config. It goes on
        at the frame where it is."""
        loaded_frames: list[Image.Image] = (
            self.loaded.frames if self.loaded is not None else []
        )
        self.framecount = len(loaded_frames)
        self.beat_frames = clip_at_limit(
            sorted(
                extract_positive_integers(
                    beat_frames_now(self.config.image_location, self.config.beat_frames)
                )
            ),
            len(loaded_frames),
        )
        self.skip_frames = clip_at_limit(
            sorted(extract_positive_integers(self.config.skip_frames)),
            len(loaded_frames),
        )

        if self.logsec.diag:
            _LOGGER.info(
                "framecount %s beat frames %s",
                self.framecount,
                self.beat_frames,
            )
            _LOGGER.info(
                "framecount %s skip frames %s",
                self.framecount,
                self.skip_frames,
            )

        # Working list from the loaded frames (just references, already
        # brightened and resized in the load), without the skip_frames
        self.frames = [
            frame
            for frame_index, frame in enumerate(loaded_frames)
            if frame_index not in self.skip_frames
        ]

        if self.logsec.diag:
            _LOGGER.info(
                "************************* start beat frame debug *************************"
            )
        # adjust beat frames for removed frames
        sl = len(self.skip_frames)
        for s, skip_index in enumerate(reversed(self.skip_frames)):
            si = sl - 1 - s
            if self.logsec.diag:
                _LOGGER.info(
                    "si: %s skip_index: %s resolves %s from %s",
                    si,
                    skip_index,
                    self.skip_frames[si],
                    self.skip_frames,
                )
            bl = len(self.beat_frames)
            for b, beat_index in enumerate(reversed(self.beat_frames)):
                bi = bl - 1 - b
                if self.logsec.diag:
                    _LOGGER.info(
                        "bi: %s beat_index: %s resolves %s from %s",
                        bi,
                        beat_index,
                        self.beat_frames[bi],
                        self.beat_frames,
                    )
                if beat_index > skip_index:
                    self.beat_frames[bi] -= 1
                    if self.logsec.diag:
                        _LOGGER.info("reduce by 1 %s", self.beat_frames[bi])
                if beat_index == skip_index:
                    del self.beat_frames[bi]
                    if self.logsec.diag:
                        _LOGGER.info("delete %s from %s", beat_index, self.beat_frames)

        self.framecount = len(self.frames)

        if self.logsec.diag:
            _LOGGER.info(
                "framecount %s beat frames %s",
                self.framecount,
                self.beat_frames,
            )

        # for ping pong, first lets copy all the frames in reverse order, without repeating the end frames
        # then we need to add the beat frame indexs in reverse order, while accounting that they are now reversed and offset
        if self.ping_pong:
            # remove first and last frames from the copy, so we don't repeat them
            self.frames.extend(reversed(self.frames[1:-1]))
            # ensure we don't have beat indexes into the removed frames
            self.mirror_beats = [
                x
                for x in reversed(self.beat_frames)
                if x != 0 and x != self.framecount - 1
            ]
            beat_frames_ext = [
                self.framecount + self.framecount - b - 2 for b in self.mirror_beats
            ]

            # its hard to decide if this makes sense as a feature
            if self.ping_pong_skip and len(beat_frames_ext) >= 2:
                beat_frames_ext = beat_frames_ext[:-1]
                self.beat_frames = self.beat_frames[:-1]

            self.beat_frames.extend(beat_frames_ext)
            self.framecount = len(self.frames)

            if self.logsec.diag:
                _LOGGER.info(
                    "************************* Ping Pong impacts *************************"
                )
                _LOGGER.info(
                    "framecount %s beat frames %s",
                    self.framecount,
                    self.beat_frames,
                )

        # we have beat frames, that are now correctly indexed against image frames
        # next we have to calculate for each beat end point, how much a frame represents in a beat continuum of 1
        # then we can interpolate between frames based on beat progress
        # we should always start animation from the first frame with a beat, never from frame 0

        self.beat_incs = []
        if len(self.beat_frames) == 0:
            self.beat_incs = [1.0]
        else:
            for b, beat_index in enumerate(self.beat_frames):
                if b == len(self.beat_frames) - 1:
                    # last beat frame so loop to first for calculation
                    frames = self.framecount - beat_index + self.beat_frames[0]
                    self.beat_incs.append(1.0 / frames)
                else:
                    self.beat_incs.append(1.0 / (self.beat_frames[b + 1] - beat_index))

        if self.logsec.diag:
            _LOGGER.info(
                "************************* end beat frame debug *************************"
            )
            _LOGGER.info("beat_frames: %s", self.beat_frames)
            _LOGGER.info("beat_incs  %s", self.beat_incs)
            _LOGGER.info(
                "************************* end beat frame debug *************************"
            )

        self.num_beat_frames = len(self.beat_frames)
        # There may be fewer now.
        self.beat_idx %= max(1, self.num_beat_frames)
        self.frame_c %= max(1, self.framecount)

    def do_once(self):
        super().do_once()
        stretch_h = self.config.stretch_horizontal / 100.0
        stretch_v = self.config.stretch_vertical / 100.0
        center_h = self.config.center_horizontal / 100.0
        center_v = self.config.center_vertical / 100.0
        if self.rotate == 1 or self.rotate == 3:
            stretch_v, stretch_h = stretch_h, stretch_v
            center_v, center_h = center_h, center_v

        # Blank or empty, or if it cannot be opened: the flame.
        self.image.request(
            self,
            self.config.image_location,
            SizedFrames(
                brightness=self.config.image_brightness,
                matrix_width=self.r_width,
                matrix_height=self.r_height,
                stretch_width=stretch_h,
                stretch_height=stretch_v,
                force_fit=self.config.force_fit,
                keep_aspect_ratio=self.config.keep_aspect_ratio,
                resample=self.resize_method,
            ),
        )
        if self.loaded is None:
            return  # the GIF has not arrived yet: draw leaves the matrix blank

        if fills_the_matrix(self.config.force_fit, self.loaded):
            center_h = 0
            center_v = 0
        width, height = self.loaded.frames[0].size
        self.offset_x = int((self.r_width - width) / 2 + center_h * self.r_width)
        self.offset_y = int((self.r_height - height) / 2 + center_v * self.r_height)

        if self.deep_diag:
            self.font = get_mono_font(10)

            self.beat_times = []  # rolling window of beat timestamps
            self.beat_f_times = []  # rolling windows of frame info
            self.begin_time = self.now

    def audio_data_updated(self, data):
        if self.half_beat:
            self.beat = (data.bar_oscillator() % 2) / 2
        else:
            self.beat = data.beat_oscillator()
        vol = max(0, min(1, self.audio.volume(filtered=False)))
        self.above_min_vol = vol >= self._ledfx.audio_service.min_volume

        # Teleplot.send(f"beat:{self.beat}")
        # Teleplot.send(f"vol:{vol}")
        # Teleplot.send(f"beatnow:{1 if data.bpm_beat_now() else 0}")
        # Teleplot.send(f"suppress:{1 if self.suppress_beat else 0}")
        # Teleplot.send(f"above_min_vol:{1 if self.above_min_vol else 0}")
        # Teleplot.send(f"min_found:{1 if self.min_vol_found_in_last_beat else 0}")

    def overlay(self, beat_kick, skip_beat):
        # add beat timestamps to the rolling window beat_times
        # use len of beat_times as bpm
        if beat_kick:
            self.beat_times.append(self.now)
            color = (255, 255, 255)
        elif skip_beat:
            color = (255, 0, 0)
        else:
            color = (255, 0, 255)

        self.beat_f_times.append((self.now, self.beat, self.frame_c, color))
        # cull any beats older than 60 seconds
        self.beat_times = [beat for beat in self.beat_times if self.now - beat < 60.0]
        self.beat_f_times = [
            f_beat for f_beat in self.beat_f_times if self.now - f_beat[0] < 60.0
        ]

        # lets graph directly into the draw space
        # loop through beat_f_times and draw a dot for each beat
        # start at the last entry and work backwards
        graph_s = 9
        graph_h = min(self.r_height - 9, 32)
        pixels = self.matrix.load()
        for x, (_, beat, f_frame, color) in enumerate(reversed(self.beat_f_times)):
            y_beat = graph_s + graph_h - beat * graph_h
            if y_beat < self.matrix.height:
                pixels[x, y_beat] = (255, 255, 0)
            y_frame = graph_s + graph_h - (f_frame / self.framecount) * graph_h
            if y_frame < self.matrix.height:
                pixels[x, y_frame] = color
            if x + 1 >= self.matrix.width:
                break

        # if we have not reached a 60 second window yet, then gestimate bpm
        passed = self.now - self.begin_time
        self.bpm = len(self.beat_times)

        if passed > 0 and passed < 60.0:
            self.bpm *= 60 / passed
            color = (255, 0, 255)
        else:
            color = (255, 255, 0)

        if beat_kick:
            diag_string = "\u25cf\u25cf\u25cf\u25cf"  # filled circle char
            color = (255, 255, 255)
        else:
            diag_string = "\u25cb" * int(self.beat * 4) + " " * (4 - int(self.beat * 4))

        diag_string += f"{self.frame_c:03} {self.bpm:3.0f} {passed:.0f}"
        self.m_draw.text((0, 0), diag_string, fill=color, font=self.font)

    def draw(self):
        if not self.frames:  # the GIF has not arrived yet: a blank frame
            if self.test:
                self.draw_test(self.m_draw)
            return
        beat_kick = False
        skip_beat = False

        # fake beat for testing at 200 usual frames per beat
        if self.fake_beat:
            self.f_beat = (self.f_beat + 0.005 * self.steps_passed) % 1.0
            self.beat = self.f_beat

        # if we see beat go from a larger number to a smaller one, we hit a beat
        if self.beat < self.last_beat:
            # protect against false beats with less than 100ms ~= 600 bpm!
            if self.now - self.last_beat_t < 0.1:
                skip_beat = True
                if self.deep_diag:
                    _LOGGER.info(
                        "skip beat threshold triggered: %s",
                        self.now - self.last_beat_t,
                    )
            else:
                beat_kick = True
                # if there was no minimum volume for the duration since the last beat
                # then suppress beat progression
                if not self.min_vol_found_in_last_beat:
                    self.suppress_beat = True
                else:
                    self.suppress_beat = False
                    if self.num_beat_frames == 0:
                        # let's just advance one frame per beat when there are no key frames
                        self.frame_s = self.frame_c = (
                            self.frame_c + 1
                        ) % self.framecount
                    else:
                        self.beat_idx = (self.beat_idx + 1) % self.num_beat_frames
                self.min_vol_found_in_last_beat = False

            self.last_beat_t = self.now

        self.last_beat = self.beat

        # latch if we find a min vol in the beat window
        if self.above_min_vol:
            self.min_vol_found_in_last_beat = True

        frame_progress = 0.0
        if self.num_beat_frames > 0 and not self.suppress_beat:
            # Using the self.beat progress, we can interpolate between frames
            frame_progress = self.beat / self.beat_incs[self.beat_idx]
            self.frame_c = int(frame_progress) + self.beat_frames[self.beat_idx]
            self.frame_s = self.frame_c
            self.frame_c %= self.framecount

        if self.deep_diag:
            _LOGGER.info(
                "self.beat %s beat_inc: %s beat_idx: %s frame_progress: %s kick: %s seq: %s frame: %s",
                self.beat,
                self.beat_incs[self.beat_idx],
                self.beat_idx,
                frame_progress,
                beat_kick,
                self.frame_s,
                self.frame_c,
            )

        current_frame = self.frames[self.frame_c]
        self.matrix.paste(current_frame, (self.offset_x, self.offset_y))

        if self.deep_diag:
            self.overlay(beat_kick, skip_beat)

        if self.test:
            self.draw_test(self.m_draw)
