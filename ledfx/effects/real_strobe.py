from typing import Annotated, ClassVar, Literal

import numpy as np
from pydantic import Field

from ledfx.color import LEDFX_GRADIENTS, parse_color
from ledfx.configuration.fields import (
    X_LEGACY,
    CoercedFloat,
    CoercedInt,
    Color,
    Gradient,
    InForms,
)
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import FLASHING_NOTE
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.waiting import WaitingHits

# What can fire a strobe, and the audio accessor that reports it.
Trigger = Literal[
    "volume beat", "tempo beat", "onset", "kick", "kick (filtered)", "snare", "hi-hat"
]
TRIGGER_ACCESSORS: dict[str, str] = {
    "volume beat": "volume_beat_now",
    "tempo beat": "bpm_beat_now",
    "onset": "onset",
    "kick": "kick_now",
    "kick (filtered)": "kick_filtered_now",
    "snare": "snare_now",
    "hi-hat": "hat_now",
}
TRIGGER_HELP = (
    "volume beat: a jump in the loudness of the lowest melbank bands; "
    "tempo beat: the beat tracker's beats, steady on the tempo; "
    "onset: any new note or hit; "
    "kick, snare, hi-hat: that drum's hits (on dense music the bassline "
    "also fires kick); "
    "kick (filtered): kick hits only, ignoring bass notes (about 33 ms later "
    "than kick)"
)
# The same for people, in v2's forms.
_TRIGGER_LABELS = {
    "volume beat": "Jump in the bass",
    "tempo beat": "Each beat",
    "onset": "Any hit",
    "kick": "Kick",
    "kick (filtered)": "Kick, without the bass",
    "snare": "Snare",
    "hi-hat": "Hi-hat",
}
_TRIGGER_LINES = {
    "volume beat": "When the deepest sounds suddenly get louder.",
    "tempo beat": "The steady beat that LedFx counts.",
    "onset": "Every new sound, including notes.",
    "kick": "In dense music the bassline sets it off too.",
    "kick (filtered)": "Ignores bass notes, but comes about 33 ms later.",
}


class Strobe(AudioReactiveEffect, GradientEffect):
    NAME = "Strobe"
    CATEGORY = "Classic"
    SUMMARY = (
        "The whole light flashes on the beat, with small flashes on the other hits. "
        f"{FLASHING_NOTE}"
    )
    SEARCH_WORDS = ("club", "disco", "party", "rave", "lightning", "drums")
    HIDDEN_KEYS: ClassVar[list[str]] = ["gradient_roll", "gradient_roll_bass"]

    class Config(GradientEffect.Config):
        gradient: Annotated[
            Gradient,
            InForms(help="The colors of the large flash, one after the other."),
        ] = Field(
            LEDFX_GRADIENTS["Dancefloor"],
            description="Color scheme for bass strobe to cycle through",
            json_schema_extra={X_LEGACY: {"default": "Dancefloor"}},
        )
        color_step: Annotated[
            CoercedFloat,
            InForms(
                title="Color step",
                help="How far along the gradient each new color of the large flash is "
                "from the last one: at 25%, a quarter of the way. At 0 it keeps one "
                "color.",
                percent_of=1,
            ),
        ] = Field(
            0.0625, description="Amount of color change per bass strobe", ge=0, le=0.25
        )
        bass_strobe_decay_rate: Annotated[
            CoercedFloat,
            InForms(
                title="Fade speed of the large flash",
                help="How fast it goes out. At 1 there is none.",
            ),
        ] = Field(
            0.5,
            description="Bass strobe decay rate. Higher -> decays faster.",
            ge=0,
            le=1,
        )
        strobe_color: Annotated[
            Color,
            InForms(
                title="Color of the small flashes",
                help="They show on top of the large flash.",
            ),
        ] = Field("#FFFFFF", description="color for percussive strobes")
        strobe_width: Annotated[
            CoercedInt,
            InForms(
                title="Length of the small flashes (LEDs)",
                help="How many LEDs each of them covers.",
            ),
        ] = Field(10, description="Percussive strobe width, in pixels", ge=0, le=1000)
        strobe_decay_rate: Annotated[
            CoercedFloat,
            InForms(
                title="Fade speed of the small flashes",
                help="How fast they go out. Higher is faster.",
            ),
        ] = Field(
            0.5,
            description="Percussive strobe decay rate. Higher -> decays faster.",
            ge=0,
            le=1,
        )
        color_shift_delay: Annotated[
            CoercedFloat,
            InForms(
                title="Time per color (seconds)",
                help="How long the large flash keeps a color before it switches to the "
                "next one.",
            ),
        ] = Field(
            1,
            description="color shift delay for percussive strobes. Lower -> more shifts",
            ge=0,
            le=1,
        )
        # Effects saved before this setting existed keep "volume beat"
        # (the config migration in migrations/real_strobe.py).
        bass_strobe_trigger: Annotated[
            Trigger,
            InForms(
                title="Trigger of the large flash",
                help="What makes the whole light flash.",
                labels=_TRIGGER_LABELS,
                choice_help=_TRIGGER_LINES,
            ),
        ] = Field(
            "tempo beat",
            description="What fires the bass strobe. " + TRIGGER_HELP,
        )
        strobe_trigger: Annotated[
            Trigger,
            InForms(
                title="Trigger of the small flashes",
                help="What sets off the flashes on a part of the light.",
                labels=_TRIGGER_LABELS,
                choice_help=_TRIGGER_LINES,
            ),
        ] = Field(
            "onset",
            description="What fires the percussive strobe. " + TRIGGER_HELP,
        )

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        self.hits = WaitingHits()

    def on_activate(self, pixel_count):
        self.strobe_overlay = np.zeros(np.shape(self.pixels))
        self.bass_strobe_overlay = np.zeros(np.shape(self.pixels))
        self.hits = WaitingHits()

    def config_updated(self, config):
        super().config_updated(config)
        self.color_shift_step = self.config.color_step

        self.strobe_color = np.array(parse_color(self.config.strobe_color), dtype=float)
        # On the clock of block_time.
        self.last_color_shift_time = float("-inf")
        self.strobe_width = self.config.strobe_width
        self.color_shift_delay_in_seconds = self.config.color_shift_delay
        self.color_idx = 0

        self.last_strobe_time = float("-inf")
        self.strobe_wait_time = 0.0
        self.strobe_decay_rate = 1 - self.config.strobe_decay_rate

        self.last_bass_strobe_time = float("-inf")
        self.bass_strobe_wait_time = 0.2
        self.bass_strobe_decay_rate = 1 - self.config.bass_strobe_decay_rate

        self.bass_strobe_trigger = TRIGGER_ACCESSORS[self.config.bass_strobe_trigger]
        self.strobe_trigger = TRIGGER_ACCESSORS[self.config.strobe_trigger]

    def render(self):
        pixels = np.copy(self.bass_strobe_overlay)

        if self.hits.take(self.now):
            strobe_width = min(self.strobe_width, self.pixel_count)
            length_diff = self.pixel_count - strobe_width
            position = (
                0
                if length_diff == 0
                else np.random.randint(self.pixel_count - strobe_width)
            )
            self.strobe_overlay[position : position + strobe_width] = self.strobe_color

        pixels += self.strobe_overlay

        self.strobe_overlay *= self.still_there(self.strobe_decay_rate)
        self.bass_strobe_overlay *= self.still_there(self.bass_strobe_decay_rate)
        self.pixels = pixels

    def audio_data_updated(self, data):
        now = data.block_time()

        if now - self.last_color_shift_time > self.color_shift_delay_in_seconds:
            self.color_idx += self.color_shift_step
            self.color_idx = self.color_idx % 1
            self.bass_strobe_color = self.get_gradient_color(self.color_idx)
            self.last_color_shift_time = now

        # Read both triggers on every frame: the tempo tracker and the drums
        # detector only follow the music while they are read.
        bass_fired = getattr(data, self.bass_strobe_trigger)()
        strobe_fired = getattr(data, self.strobe_trigger)()

        if (
            bass_fired
            and now - self.last_bass_strobe_time > self.bass_strobe_wait_time
            and self.bass_strobe_decay_rate
        ):
            self.bass_strobe_overlay = np.tile(
                self.bass_strobe_color, (self.pixel_count, 1)
            )
            self.last_bass_strobe_time = now

        if strobe_fired and now - self.last_strobe_time > self.strobe_wait_time:
            self.hits.add(now)
            self.last_strobe_time = now
