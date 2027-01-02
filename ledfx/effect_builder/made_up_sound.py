"""A made-up song, so that an effect which follows the sound moves while no music
plays. This is what there is to hear in it; made_up_audio.py has its sound."""

import math
from collections.abc import Mapping

import numpy as np

from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.frame import Floats
from ledfx.effect_builder.sources import SourceName

BEATS_PER_SECOND = 2.0
BEATS_PER_BAR = 4
# One tone for each beat of a bar, as shares of the highest.
MELODY = (0.4, 0.55, 0.48, 0.65)
# Where each tone of the spectrum is, from low to high.
_TONES = np.linspace(0, 1, 48, dtype=np.float32)


def made_up_sound(now: float) -> Signals:
    """What it sounds like at now, in seconds of any clock. So everything that
    hears it at one moment hears the same."""
    beats = now * BEATS_PER_SECOND
    kick = _loudness(beats, fades_in_s=0.15)
    snare = _loudness(beats - 1, every=2, fades_in_s=0.1)
    hat = _loudness(beats - 0.5, fades_in_s=0.05)
    pitch = MELODY[math.floor(beats) % BEATS_PER_BAR]
    tone = 0.3 + 0.3 * _loudness(beats, fades_in_s=0.4)
    levels: Mapping[SourceName, float] = {
        "bass": kick,
        "lows": 0.9 * kick,
        "mids": max(tone, 0.8 * snare),
        "highs": max(0.7 * hat, 0.6 * snare),
        "volume": max(0.9 * kick, 0.8 * snare, tone),
        "pitch": pitch,
        "beat": beats % 1,
        "bar": beats % BEATS_PER_BAR / BEATS_PER_BAR,
    }
    hits: Mapping[SourceName, int] = {
        "onset": math.floor(beats * 2),
        "kick": math.floor(beats),
        "snare": math.floor((beats - 1) / 2),
        "hat": math.floor(beats - 0.5),
    }
    spectrum = _hump(0.06, 0.06, kick) + _hump(pitch, 0.05, tone)
    spectrum += _hump(0.6, 0.15, 0.5 * snare) + _hump(0.9, 0.08, 0.7 * hat)
    return Signals(levels, hits, np.clip(spectrum, np.float32(0), np.float32(1)))


def _loudness(beats: float, *, every: int = 1, fades_in_s: float) -> float:
    """Of a drum that is hit at beat 0 and every so many beats: 1, and then less."""
    since_hit_s = beats % every / BEATS_PER_SECOND
    return math.exp(-since_hit_s / fades_in_s)


def _hump(middle: float, width: float, height: float) -> Floats:
    away = (_TONES - np.float32(middle)) / np.float32(width)
    return np.float32(height) * np.exp(-away * away)
