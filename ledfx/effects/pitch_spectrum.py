from typing import Annotated

import numpy as np
from pydantic import Field

from ledfx.color import RGB
from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import USUAL_FRAMES_IN_A_STEP, Mirror
from ledfx.effects.audio import MAX_MIDI, MIN_MIDI, AudioReactiveEffect
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.settings import Blur


class PitchSpectrumAudioEffect(AudioReactiveEffect, GradientEffect):
    NAME = "Pitch Spectrum"
    CATEGORY = "Classic"
    SUMMARY = (
        "Lights up where the sound is loud, from bass to treble, in the color of the "
        "note being played."
    )
    SEARCH_WORDS = ("melody", "frequency", "tone", "singing")
    USES_MELBANK_RANGE = True

    class Config(GradientEffect.Config):
        blur: Blur = Field(1.0, description="Amount to blur the effect", ge=0.0, le=10)
        mirror: Mirror = Field(True, description="Mirror the effect")
        fade_rate: Annotated[
            CoercedFloat,
            InForms(
                title="Fade speed", help="How fast the notes go out. Higher is faster."
            ),
        ] = Field(0.15, description="Rate at which notes fade", ge=0.0, le=1.0)
        responsiveness: Annotated[
            CoercedFloat,
            InForms(
                title="Response speed",
                help="How fast the color follows the note being played. Higher is "
                "livelier, lower is calmer.",
            ),
        ] = Field(0.15, description="Responsiveness to note changes", ge=0.0, le=1.0)

    config = TypedConfig(Config)

    def on_activate(self, pixel_count):
        # protect from changes to the pixel count during segment edits
        self.avg_midi = None
        self.filtered_melbank = None

    def config_updated(self, config):
        super().config_updated(config)
        self.avg_midi = None
        self.filtered_melbank = None

    def audio_data_updated(self, data):
        # Grab the filtered melbank
        self.filtered_melbank = self.melbank(filtered=False, size=self.pixel_count)
        midi_value = data.pitch() or 0

        if not self.avg_midi:
            self.avg_midi = midi_value

        # Average out the midi values to be a little more stable. 0 (no
        # pitch: silence, or a frame pyinfft judges unvoiced) is below
        # MIN_MIDI, so the average holds its last note instead of jumping.
        if midi_value >= MIN_MIDI:
            self.avg_midi = (
                self.avg_midi * (1.0 - self.config.responsiveness)
                + midi_value * self.config.responsiveness
            )

    def render(self):
        # If the melbanks are empty, then we can't render anything yet
        # This also catches avg_midi being None
        if self.filtered_melbank is None:
            return

        # Calculate the note color based on where it falls in the midi range
        if self.avg_midi >= MIN_MIDI:
            midi_scaled = (self.avg_midi - MIN_MIDI) / (MAX_MIDI - MIN_MIDI)
            midi_scaled = max(0, min(midi_scaled, 1))
            note_color = self.get_gradient_color(midi_scaled)
        else:
            note_color = RGB(0, 0, 0)

        # Mix in the new color based on the filterbank information, and fade out
        # the old colors
        amount = self.filtered_melbank[:, np.newaxis]
        left = (1 - self.config.fade_rate) ** USUAL_FRAMES_IN_A_STEP
        for _ in range(self.whole_steps()):
            mixed = self.pixels * (1 - amount) + np.multiply(note_color, amount)
            self.pixels = mixed * left
        self.roll_gradient()
