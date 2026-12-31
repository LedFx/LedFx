"""Color Chord: every note being played, as a color, after cnlohr's
ColorChord (its linear output), from aubio-ledfx's note finder
(AudioAnalysisSource.held_notes).

Each held note owns one contiguous segment of the strip. Its color is its
pitch class on a color wheel (C red, then round the hue circle), its length
follows its slow strength, and its brightness its fast strength against the
loudest note lately, with a floor. How much of the strip lights follows the
notes' total strength against the music's recent loudest, so a strum fills it
and a fading chord shrinks back, leaving the rest dark. Segments keep their
order while their notes last (the note finder's ids), so a held chord reads
as steady blocks of color.
"""

import colorsys
from typing import Annotated

import numpy as np
from pydantic import Field
from typing_extensions import override  # typing.override is Python 3.12+

from ledfx.configuration.fields import CoercedFloat, InForms
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import USUAL_FRAME_RATE
from ledfx.effects.audio import AudioAnalysisSource, AudioReactiveEffect, HeldNotes


def wheel(position: float) -> np.ndarray:
    """RGB 0-255 for a position on the circle of pitch classes (0 = C .. 12)."""
    return np.array(colorsys.hsv_to_rgb((position / 12.0) % 1.0, 1.0, 1.0)) * 255.0


class ColorChord(AudioReactiveEffect):
    NAME = "Color Chord"
    CATEGORY = "Classic"
    SUMMARY = (
        "Shows each note being played as a stretch in its own color, wider and "
        "brighter as it gets stronger."
    )
    SEARCH_WORDS = ("pitch", "harmony", "melody", "key", "tone")

    class Config(AudioReactiveEffect.Config):
        floor: Annotated[
            CoercedFloat,
            InForms(
                title="Threshold",
                help="A note weaker than this only glows faintly. The light is dark "
                "when all notes together are weaker.",
                percent_of=1,
            ),
        ] = Field(
            0.04,
            description="Note strength shown as dark: below it a note lights nothing",
            ge=0.0,
            le=0.5,
        )
        level_decay_s: Annotated[
            CoercedFloat,
            InForms(
                title="Time to follow quieter music (seconds)",
                help="How long the notes take to get bright again after the music "
                "gets quieter.",
            ),
        ] = Field(
            4.0,
            description="Seconds for the levels the notes are measured against to fall by half",
            ge=0.1,
            le=30.0,
        )
        smoothing: Annotated[
            CoercedFloat,
            InForms(
                help="Higher is softer and calmer: more of the last picture stays in "
                "the next.",
                percent_of=1,
            ),
        ] = Field(0.3, description="How much of the last frame stays", ge=0.0, le=0.95)
        gap: Annotated[bool, InForms(help="A dark LED between the notes.")] = Field(
            True, description="A dark LED between segments"
        )

    config = TypedConfig(Config)

    def on_activate(self, pixel_count: int) -> None:
        self.order: list[int] = []
        self.level = 0.0
        self.total_level = 0.0
        self.notes: HeldNotes | None = None

    @override
    def config_updated(self, config: object) -> None:
        super().config_updated(config)
        self.order = []
        self.level = 0.0
        self.total_level = 0.0

    @override
    def audio_data_updated(self, data: AudioAnalysisSource) -> None:
        self.notes = data.held_notes()

    @override
    def render(self) -> None:
        n = self.pixel_count
        out = np.zeros((n, 3))
        notes = self.notes
        if notes is not None:
            held = {
                int(notes.ids[i]): i
                for i in range(len(notes.positions))
                if notes.positions[i] >= 0
                and notes.ids[i] > 0
                and notes.slow_strengths[i] > 0
            }
            # notes keep their place while they last; new ones join at the end
            self.order = [k for k in self.order if k in held] + [
                k for k in sorted(held) if k not in self.order
            ]
            # what is left of the levels after this frame: half after level_decay_s
            per_frame = self.still_there(
                0.5 ** (1.0 / (USUAL_FRAME_RATE * self.config.level_decay_s))
            )
            floor = self.config.floor
            loudest = max((float(notes.strengths[held[k]]) for k in held), default=0.0)
            total = sum(float(notes.strengths[held[k]]) for k in self.order)
            # the levels fall slowly and never below a floor of their own, so a
            # quiet passage stays quiet
            self.level = max(self.level * per_frame, loudest, 0.15)
            self.total_level = max(self.total_level * per_frame, total, 0.3)
            lit = (
                float(
                    np.clip(
                        (total - floor) / max(self.total_level - floor, 1e-6), 0.0, 1.0
                    )
                )
                ** 0.7
            )
            slow_total = sum(float(notes.slow_strengths[held[k]]) for k in self.order)
            start = 0.0
            for k in self.order:
                i = held[k]
                width = (
                    float(notes.slow_strengths[i]) / slow_total * n * lit
                    if slow_total > 0
                    else 0.0
                )
                lo, hi = round(start), round(start + width)
                start += width
                if self.config.gap and hi - lo > 2:
                    hi -= 1
                b = np.clip(
                    (float(notes.strengths[i]) - floor) / max(self.level - floor, 1e-6),
                    0.0,
                    1.0,
                )
                out[lo:hi] = wheel(float(notes.positions[i])) * (0.15 + 0.85 * b)
        a = self.still_there(self.config.smoothing)  # smoothing is per usual frame
        prev = self.pixels if self.pixels is not None else np.zeros((n, 3))
        self.pixels = prev * a + out * (1 - a)
