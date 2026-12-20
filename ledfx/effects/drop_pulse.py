"""Drop Pulse: an effect that follows the song's sections, from aubio-ledfx's
section tracker (AudioAnalysisSource.sections).

- Outside a drop, every beat sends a ripple out from the middle of the strip
  in cool colours.
- In a breakdown or while the riser climbs before a drop, the strip brightens,
  its pulses quicken (up to four per beat) and white fills in from both ends.
- At the drop, one white flash, then hot colours that follow the kick. The
  flash fires on the first big low-end hit after a build (the low melbank
  bands jumping to surge x their recent level, or a filtered kick where
  LedFx reads one), and the section tracker's drop start confirms it; if
  neither a drop start nor a drop section follows within two beats, the drop
  look is cancelled.

Without a section tracker in the installed aubio-ledfx, the effect still
pulses on the beat.
"""

import time
from collections.abc import Callable

import numpy as np
from pydantic import Field
from typing_extensions import override  # typing.override is Python 3.12+

from ledfx.configuration.fields import CoercedFloat
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects.audio import (
    SECTION_BREAKDOWN,
    SECTION_BUILDUP,
    SECTION_DROP,
    SECTION_OTHER,
    AudioAnalysisSource,
    AudioReactiveEffect,
)

COOL = np.array([[30, 80, 255], [0, 200, 255], [140, 60, 255]], dtype=float)
HOT = np.array([[255, 30, 0], [255, 0, 150], [255, 150, 0]], dtype=float)


class DropPulse(AudioReactiveEffect):
    NAME = "Drop Pulse"
    CATEGORY = "Classic"

    class Config(AudioReactiveEffect.Config):
        riser_floor: CoercedFloat = Field(
            0.05,
            description="Riser level from which the build shows",
            ge=0.0,
            le=1.0,
        )
        surge: CoercedFloat = Field(
            2.0,
            description="How far the low end has to jump over its recent level to start a drop",
            ge=1.2,
            le=6.0,
        )

    config = TypedConfig(Config)

    def on_activate(self, pixel_count: int) -> None:
        self.flash = 0.0
        self.kick = 0.0
        self.riser = 0.0
        self.section = SECTION_OTHER
        self.intensity = 0.0
        self.color_i = 0
        self.beat_period = 0.5
        self.last_beat = 0.0
        self.t = 0.0  # seconds since activation, on the audio blocks' clock
        self.t0: float | None = None
        self.low_avg: float | None = None
        self.since_tense = 9.0  # seconds since a breakdown or build was last heard
        self.drop_look = False
        self.drop_pending: float | None = (
            None  # when an early drop must be confirmed by
        )
        self.rng = np.random.default_rng(2)

    @override
    def audio_data_updated(self, data: AudioAnalysisSource) -> None:
        now = time.monotonic()
        self.t0 = now if self.t0 is None else self.t0
        frame_s = now - self.t0 - self.t
        self.t = now - self.t0
        sec = data.sections()
        section = sec.section if sec else SECTION_OTHER
        if data.bpm_beat_now():
            if self.last_beat:
                self.beat_period = float(np.clip(self.t - self.last_beat, 0.25, 1.5))
            self.last_beat = self.t
            self.color_i += 1
        # a filtered kick where this LedFx reads one; else the low end alone
        read_kick: Callable[[], bool] | None = getattr(data, "kick_filtered_now", None)
        kick = bool(read_kick()) if callable(read_kick) else False
        mel = self.melbank(filtered=False, size=32)
        low = float(np.mean(mel[:4])) if len(mel) else 0.0
        self.low_avg = low if self.low_avg is None else 0.97 * self.low_avg + 0.03 * low
        self.section = section
        self.intensity = 0.9 * self.intensity + 0.1 * (sec.intensity if sec else 0.0)
        self.riser = 0.85 * self.riser + 0.15 * (sec.riser if sec else 0.0)
        if (
            section in (SECTION_BREAKDOWN, SECTION_BUILDUP)
            or self.riser > self.config.riser_floor
        ):
            self.since_tense = 0.0
        else:
            self.since_tense += frame_s
        surge = kick or (low > self.config.surge * self.low_avg and low > 0.15)
        if not self.drop_look and self.since_tense < 2.0 and surge and self.t > 1.0:
            self.drop_look, self.flash = True, 1.0
            self.drop_pending = self.t + 2 * self.beat_period
        if (sec and sec.drop_start) or section == SECTION_DROP:
            if not self.drop_look:
                self.flash = 1.0
            self.drop_look, self.drop_pending = True, None
        elif self.drop_pending is not None and self.t > self.drop_pending:
            self.drop_look, self.drop_pending = False, None  # not confirmed
        elif (
            self.drop_look
            and self.drop_pending is None
            and section
            in (
                SECTION_BREAKDOWN,
                SECTION_BUILDUP,
            )
        ):
            self.drop_look = False
        self.flash *= 0.9
        self.kick = 1.0 if (kick and self.drop_look) else self.kick * 0.8

    @override
    def render(self) -> None:
        n = self.pixel_count
        out = np.zeros((n, 3))
        if self.drop_look:
            col = HOT[self.color_i % len(HOT)]
            level = 0.15 + 0.85 * max(self.kick, 0.25) * (
                0.6 + 0.4 * min(1.0, self.intensity * 1.3)
            )
            out[:] = col * level
            half = round((1 - self.kick * 0.5) * n / 2)
            mid = out[n // 2 - half : n // 2 + half]
            out[n // 2 - half : n // 2 + half] = np.maximum(mid, col * self.kick)
        else:
            col = COOL[self.color_i % len(COOL)]
            r = float(np.clip((self.riser - self.config.riser_floor) / 0.35, 0.0, 1.0))
            tension = max(
                r, 0.35 if self.section in (SECTION_BREAKDOWN, SECTION_BUILDUP) else 0.0
            )
            per_beat = 1 if tension < 0.3 else (2 if tension < 0.7 else 4)
            phase = ((self.t - self.last_beat) / (self.beat_period / per_beat)) % 1.0
            pulse = (1 - phase) ** 2
            out[:] = col * (0.06 + 0.25 * tension + (0.2 + 0.5 * tension) * pulse)
            if tension > 0:
                # at most 80 % of the strip, and dimmer than the drop's flash
                k = round(tension * n * 0.4)
                white = np.full(3, 255.0) * (0.25 + 0.3 * tension) * (0.6 + 0.4 * pulse)
                out[:k] = np.maximum(out[:k], white)
                out[n - k :] = np.maximum(out[n - k :], white)
                sparks = self.rng.random(n) < 0.01 + 0.12 * tension
                out[sparks] = 200.0
        if self.flash > 0.02:
            out = np.maximum(out, 255.0 * self.flash)
        self.pixels = out
