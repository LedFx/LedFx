"""Counts the beats of the music for a node that does something in time with them."""

import math
from dataclasses import dataclass

_BEATS_IN_BAR = 4
# The tempo is that of about the last so many seconds.
_TEMPO_OVER_S = 3.0
# Where the music is comes with each block of sound, a little early or late. So the
# count runs on by itself at the tempo, and takes so long to come near to what is
# heard. From further away than this it goes there at once.
_COMES_NEAR_IN_S = 0.1
_FAR_BEATS = 0.2


@dataclass
class BeatCount:
    # With the part of the present beat. It never goes back: where LedFx was early and
    # corrects itself, it waits. None: nothing was heard yet.
    beats: float | None = None
    # Where the music was heard to be, on the same count.
    _heard: float = 0.0
    # How far it came lately, and in how many seconds. What is long ago counts less.
    _came: float = 0.0
    _seconds: float = 0.0

    def hear(self, bar: float | None, passed: float) -> None:
        """bar is where the music is in its bar, 0 to 1, passed seconds after the frame
        before. None: nothing is heard."""
        if bar is None:
            return
        in_bar = bar * _BEATS_IN_BAR
        if self.beats is None:
            self._heard = self.beats = in_bar
            return
        # The nearest place with this part of a bar, before or after the last one.
        bars = round((self._heard - in_bar) / _BEATS_IN_BAR)
        heard = bars * _BEATS_IN_BAR + in_bar
        left = math.exp(-passed / _TEMPO_OVER_S)
        self._came = self._came * left + heard - self._heard
        self._seconds = self._seconds * left + passed
        self._heard = heard

        by_itself = self.beats
        if self._seconds > 0:
            by_itself += self._came / self._seconds * passed
        away = heard - by_itself
        if abs(away) <= _FAR_BEATS:
            away *= 1 - math.exp(-passed / _COMES_NEAR_IN_S)
        self.beats = max(self.beats, by_itself + away)
