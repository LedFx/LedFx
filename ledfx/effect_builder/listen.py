"""Reads from the audio what a built effect hears."""

import math
from collections.abc import Callable, Collection, Mapping

import numpy as np

from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.frame import Floats
from ledfx.effect_builder.sources import SourceName
from ledfx.effects.audio import AudioAnalysisSource

_HIGHEST_MIDI_NOTE = 127


def _loudness(audio: AudioAnalysisSource) -> float:
    """The volume above what counts as silence, so that a quiet room is 0."""
    silence = audio.min_volume
    volume = audio.volume(filtered=False)
    if volume is None or silence >= 1:
        return 0.0
    return (volume - silence) / (1 - silence)


def _bass(audio: AudioAnalysisSource) -> float:
    """The louder of what is below 100 Hz and what is from there to 250 Hz, so
    that a line of bass notes counts from end to end."""
    return max(audio.beat_power(filtered=False), audio.bass_power(filtered=False))


# Not smoothed: a setting that follows has its own times.
_LEVELS: Mapping[SourceName, Callable[[AudioAnalysisSource], float]] = {
    "bass": _bass,
    "lows": lambda audio: audio.lows_power(filtered=False),
    "mids": lambda audio: audio.mids_power(filtered=False),
    "highs": lambda audio: audio.high_power(filtered=False),
    "volume": _loudness,
    "pitch": lambda audio: audio.pitch() / _HIGHEST_MIDI_NOTE,
    "beat": lambda audio: audio.beat_oscillator(),
    "bar": lambda audio: audio.bar_oscillator() / 4,
}
_HITS: Mapping[SourceName, Callable[[AudioAnalysisSource], bool]] = {
    "onset": lambda audio: bool(audio.onset()),
    "kick": lambda audio: audio.kick_now(),
    "snare": lambda audio: audio.snare_now(),
    "hat": lambda audio: audio.hat_now(),
}


class Listener:
    """Listens for one running effect, and counts the hits."""

    def __init__(self) -> None:
        self._counts: dict[SourceName, int] = dict.fromkeys(_HITS, 0)

    def copy(self) -> "Listener":
        """One that counts on from here."""
        copied = Listener()
        copied._counts = dict(self._counts)
        return copied

    def hear(
        self,
        audio: AudioAnalysisSource,
        sources: Collection[SourceName],
        spectrum: Floats,
    ) -> Signals:
        """What there is to hear in this block of audio: to be called once for
        each. Only sources are read, since the analysis works out pitch, bands and
        drums only while something reads them. spectrum is copied."""
        for name, came in _HITS.items():
            if name in sources and came(audio):
                self._counts[name] += 1
        return Signals(
            levels={
                name: _from_0_to_1(level(audio))
                for name, level in _LEVELS.items()
                if name in sources
            },
            hits=dict(self._counts),
            spectrum=np.nan_to_num(spectrum, nan=0, posinf=1, neginf=0).astype(
                np.float32
            ),
            has_beat=audio.has_beat(),
        )


def _from_0_to_1(level: float) -> float:
    return min(max(float(level), 0.0), 1.0) if math.isfinite(level) else 0.0
