"""The sound of the made-up song, for the effects of LedFx that a draft shows: each of
them reads what it wants from LedFx's analysis, and not only what a setting can follow."""

import math
from functools import cache
from typing import TYPE_CHECKING, Self

import numpy as np
from typing_extensions import override

from ledfx.effect_builder.made_up_sound import BEATS_PER_BAR, BEATS_PER_SECOND, MELODY
from ledfx.effects.audio import (
    AudioAnalysisSource,
    SilenceObserver,
    once_a_block,
)
from ledfx.effects.melbank import MIC_RATE

if TYPE_CHECKING:
    from collections.abc import Callable

    from ledfx.core import LedFxCore
    from ledfx.effect_builder.frame import Floats

_HIGHEST_MIDI_NOTE = 127
# The song is louder than this all the time.
_COUNTS_AS_SILENCE = 0.2
_LOUDEST = 0.8


class _NobodyListens(SilenceObserver):
    """The made-up sound isn't LedFx's input: no scene and no page is to go by it."""

    @override
    def report_volume(self, volume: float | None) -> None: ...

    @override
    def report_source_silence(self, reason: str) -> None: ...

    @override
    def report_source_unknown(self, reason: str) -> None: ...


@cache
def _bar() -> "Floats":
    """One bar of the song. The next one follows it without a click."""
    count = round(MIC_RATE * BEATS_PER_BAR / BEATS_PER_SECOND)
    beats = np.arange(count) * BEATS_PER_SECOND / MIC_RATE
    hiss = np.random.default_rng(1).standard_normal(count)

    def since(beat: float, *, every: int = 1) -> np.ndarray:
        """Seconds since a drum was hit, which is at that beat and every so many."""
        return (beats - beat) % every / BEATS_PER_SECOND

    kick = since(0)
    # Its tone falls from 150 Hz to 50 Hz.
    turns = 50 * kick + 100 * 0.03 * (1 - np.exp(-kick / 0.03))
    sound = np.sin(2 * np.pi * turns) * np.exp(-kick / 0.12)
    snare = since(1, every=2)
    sound += 0.4 * hiss * np.exp(-snare / 0.07)
    hat = since(0.5)
    sound += 0.15 * np.diff(hiss, prepend=0) * np.exp(-hat / 0.03)

    notes = np.array(MELODY)[beats.astype(int)] * _HIGHEST_MIDI_NOTE
    tone = 2 * np.pi * 440 * 2 ** ((np.round(notes) - 69) / 12) * kick
    fades = np.minimum(kick / 0.005, 1) * np.exp(-kick / 0.4)
    sound += 0.25 * fades * (np.sin(tone) + 0.4 * np.sin(2 * tone))
    return (sound * _LOUDEST / np.abs(sound).max()).astype(np.float32)


class MadeUpAudio(AudioAnalysisSource):
    """An analysis of its own, which whoever draws plays the song to.

    It has no stream, and nobody but its subscribers hears it. It knows the beat, so it
    doesn't have to find that first."""

    # That of LedFx's source says whether an input is open.
    _audio_stream_active = False

    def __init__(self, ledfx: "LedFxCore") -> None:
        # Not that of the base class, which looks for an input.
        self._ledfx = ledfx
        self._set_up_telling(_NobodyListens())
        self._config = ledfx.config.audio.model_copy(
            update={
                "tempo_method": "default",
                "min_volume": min(ledfx.config.audio.min_volume, _COUNTS_AS_SILENCE),
            }
        )
        self._volume_filter = type(self._volume_filter)(
            0.0, alpha_decay=0.99, alpha_rise=0.99
        )
        self._last_block_with = {}
        # The number of the next block. They are counted from 0 on the clock.
        self._next = 0
        self._beats = 0.0  # at the end of the present block
        self._is_on_beat = False
        self._prepare_for_blocks()
        self.initialise_analysis()
        # The song is never silent, and a tracker that has to find its beat hears it.
        self._tempo_waiting = False
        self._add_own_callbacks(*self._steps())

    @override
    def subscribe(self, callback: "Callable[[], object]") -> Self:
        self._add_callback(callback)
        return self

    @override
    def unsubscribe(self, callback: "Callable[[], object]") -> None:
        self._remove_callback(callback)

    def play_until(self, now: float) -> None:
        """Play what has come since the last time, up to now on the clock of Effect.now.
        After a break it's only the end of that, as much as the analysis looks back on.
        """
        due = math.floor(now * self._config.sample_rate)
        looks_back = self._config.fft_size * self._config.sample_rate // MIC_RATE + 1
        for number in range(max(self._next, due - looks_back), due + 1):
            self._play(number)
        self._next = due + 1

    def _play(self, number: int) -> None:
        """The block that ends at this number."""
        size = MIC_RATE // self._config.sample_rate
        at = np.arange((number - 1) * size, number * size)
        before = self._beats
        with self.block_lock:
            self._beats = number * size / MIC_RATE * BEATS_PER_SECOND
            self._is_on_beat = math.floor(self._beats) > math.floor(before)
            # Effects read this one too, and only the method that finds the beat sets it.
            self.beat_counter = math.floor(self._beats) % BEATS_PER_BAR
            self._raw_audio_sample = np.take(_bar(), at, mode="wrap")
            self._analyse()

    # ---- what it knows of the song

    @override
    def has_beat(self) -> bool:
        return True

    @once_a_block
    @override
    def bpm_beat_now(self) -> bool:
        return self._is_on_beat

    @once_a_block
    @override
    def bar_oscillator(self) -> float:
        return self._beats % BEATS_PER_BAR

    @override
    def _tempo_suits_sections(self) -> bool:
        return False  # it hears nothing here, so they need one of their own

    @override
    def tempo_bpm(self) -> float:
        return 60 * BEATS_PER_SECOND

    @override
    def tempo_confidence(self) -> float:
        return 1.0
