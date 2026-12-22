import queue
import time
from typing import ClassVar, Literal

import numpy as np
from pydantic import Field

from ledfx.color import LEDFX_GRADIENTS, parse_color
from ledfx.configuration.fields import (
    X_LEGACY,
    CoercedFloat,
    CoercedInt,
    Color,
    Gradient,
)
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect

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


class Strobe(AudioReactiveEffect, GradientEffect):
    NAME = "Strobe"
    CATEGORY = "Classic"
    HIDDEN_KEYS: ClassVar[list[str]] = ["gradient_roll", "gradient_roll_bass"]

    class Config(GradientEffect.Config):
        gradient: Gradient = Field(
            LEDFX_GRADIENTS["Dancefloor"],
            description="Color scheme for bass strobe to cycle through",
            json_schema_extra={X_LEGACY: {"default": "Dancefloor"}},
        )
        color_step: CoercedFloat = Field(
            0.0625, description="Amount of color change per bass strobe", ge=0, le=0.25
        )
        bass_strobe_decay_rate: CoercedFloat = Field(
            0.5,
            description="Bass strobe decay rate. Higher -> decays faster.",
            ge=0,
            le=1,
        )
        strobe_color: Color = Field(
            "#FFFFFF", description="color for percussive strobes"
        )
        strobe_width: CoercedInt = Field(
            10, description="Percussive strobe width, in pixels", ge=0, le=1000
        )
        strobe_decay_rate: CoercedFloat = Field(
            0.5,
            description="Percussive strobe decay rate. Higher -> decays faster.",
            ge=0,
            le=1,
        )
        color_shift_delay: CoercedFloat = Field(
            1,
            description="color shift delay for percussive strobes. Lower -> more shifts",
            ge=0,
            le=1,
        )
        # Effects saved before this setting existed keep "volume beat"
        # (the config migration in migrations/real_strobe.py).
        bass_strobe_trigger: Trigger = Field(
            "tempo beat",
            description="What fires the bass strobe. " + TRIGGER_HELP,
        )
        strobe_trigger: Trigger = Field(
            "onset",
            description="What fires the percussive strobe. " + TRIGGER_HELP,
        )

    config = TypedConfig(Config)

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        self.onsets_queue = queue.Queue()

    def on_activate(self, pixel_count):
        self.strobe_overlay = np.zeros(np.shape(self.pixels))
        self.bass_strobe_overlay = np.zeros(np.shape(self.pixels))
        self.onsets_queue = queue.Queue()

    def config_updated(self, config):
        self.color_shift_step = self.config.color_step

        self.strobe_color = np.array(parse_color(self.config.strobe_color), dtype=float)
        self.last_color_shift_time = 0
        self.strobe_width = self.config.strobe_width
        self.color_shift_delay_in_seconds = self.config.color_shift_delay
        self.color_idx = 0

        self.last_strobe_time = 0
        self.strobe_wait_time = 0
        self.strobe_decay_rate = 1 - self.config.strobe_decay_rate

        self.last_bass_strobe_time = 0
        self.bass_strobe_wait_time = 0.2
        self.bass_strobe_decay_rate = 1 - self.config.bass_strobe_decay_rate

        self.bass_strobe_trigger = TRIGGER_ACCESSORS[self.config.bass_strobe_trigger]
        self.strobe_trigger = TRIGGER_ACCESSORS[self.config.strobe_trigger]

    def render(self):
        pixels = np.copy(self.bass_strobe_overlay)

        # Sometimes we lose the queue? No idea why. This should ensure it doesn't happen
        if self.onsets_queue is None:
            self.onsets_queue = queue.Queue()

        if not self.onsets_queue.empty():
            self.onsets_queue.get()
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
        currentTime = time.time()

        if currentTime - self.last_color_shift_time > self.color_shift_delay_in_seconds:
            self.color_idx += self.color_shift_step
            self.color_idx = self.color_idx % 1
            self.bass_strobe_color = self.get_gradient_color(self.color_idx)
            self.last_color_shift_time = currentTime

        # Read both triggers on every frame: the tempo tracker and the drums
        # detector only follow the music while they are read.
        bass_fired = getattr(data, self.bass_strobe_trigger)()
        strobe_fired = getattr(data, self.strobe_trigger)()

        if (
            bass_fired
            and currentTime - self.last_bass_strobe_time > self.bass_strobe_wait_time
            and self.bass_strobe_decay_rate
        ):
            self.bass_strobe_overlay = np.tile(
                self.bass_strobe_color, (self.pixel_count, 1)
            )
            self.last_bass_strobe_time = currentTime

        if strobe_fired and currentTime - self.last_strobe_time > self.strobe_wait_time:
            self.onsets_queue.put(True)
            self.last_strobe_time = currentTime
