"""Drop Pulse: an effect that follows the song's shape, from aubio-ledfx's
section tracker (AudioAnalysisSource.sections).

- Calm parts and breakdowns are dark and slow: the strip breathes in cool
  colours, with a small pulse on each beat.
- In a breakdown or a build (the section tracker's, or the bass down to under
  half its usual level), or while the riser climbs, light fills in from both
  ends and brightens towards the drop.
- The drop hits with a white shockwave from the middle that lasts drop_hit_s.
  It fires when the bass jumps back (the low melbank bands, from under half
  their usual level to surge x their level over the last second or two) or
  on the section tracker's drop start, whichever comes first. If the bass
  does not stay for two beats and the tracker does not call a drop, the drop
  look is cancelled; when the bass has been gone for two seconds, it ends.
- In the drop, the strip is dark between kicks; each kick sends a hot-coloured
  ring out from the middle (on the filtered kick where LedFx reads one, else on
  a low-end jump), as bright as the music's energy, and snares and hi-hats
  (or onsets, where LedFx reads no drums) sparkle in white.

Without a section tracker in the installed aubio-ledfx, the effect still
breathes and pulses on the beat.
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
WHITE = np.array([255.0, 255.0, 255.0])
RING_S = 0.45  # how long a kick's ring takes to reach the ends
KICK_S = 0.3  # how long a kick's flash takes to fade
KICK_GAP_S = 0.18  # no two low-end kicks closer than this
SPARK_S = 0.08  # how long a sparkle lasts
BASS_S = 1.5  # the bass level is smoothed over this long
MIN_BASS = 0.02  # a low end under this is no bass at all
REDUCED = (
    0.5  # the bass is down (a breakdown or build) below this share of its usual level
)
STARVED = 0.35  # and gone below this share
STARVED_S = 2.0  # gone for this long ends a drop
BUILD_BEATS = 32  # how many beats of a breakdown or build fill the strip
BUILD_MIN_S = 8.0  # and in no less than this


def _reads(data: AudioAnalysisSource, name: str) -> bool:
    """data.<name>() where this LedFx has it (the drums triggers), else False."""
    read: Callable[[], bool] | None = getattr(data, name, None)
    return bool(read()) if callable(read) else False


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
            3.0,
            description="How far the bass has to jump over its level of the last second or two to start a drop",
            ge=1.2,
            le=6.0,
        )
        drop_hit_s: CoercedFloat = Field(
            0.3,
            description="How long the drop's white shockwave lasts, in seconds",
            ge=0.1,
            le=1.5,
        )

    config = TypedConfig(Config)

    def on_activate(self, pixel_count: int) -> None:
        self.song_s = 0.0  # seconds, on the audio blocks' clock
        self.t0: float | None = None
        self.riser = 0.0
        self.section = SECTION_OTHER
        self.energy = 0.0  # the music's energy against its loudest lately, 0 to 1
        self.energy_peak = 0.05
        self.low_fast = 0.0  # the low melbank bands, smoothed over a few frames
        self.low_slow = 0.0  # and over BASS_S
        self.low_peak = 0.0  # the song's usual bass level: the loudest low_slow lately
        self.starved_s = 0.0  # how long the bass has been gone
        self.tense_s = 0.0  # how long a breakdown or build has lasted
        self.bass = 0.0  # the bass over its running level, 0 to 1
        self.build = 0.0  # how far a build has come, 0 to 1
        self.playing_s = 0.0  # how long the music has been playing
        self.color_i = 0
        self.beat_period = 0.5
        self.last_beat = 0.0
        self.last_kick = -9.0
        self.drop_look = False
        # when a drop the tracker did not call must be confirmed by
        self.drop_pending: float | None = None
        self.hit_t = -9.0  # when the drop's shockwave started
        self.cancelled_t = -9.0  # when an early drop look was last cancelled
        self.rings: list[tuple[float, int]] = []  # (start, colour) of each kick's ring
        self.spark_t = np.full(pixel_count, -9.0)  # when each LED last sparkled
        self.rng = np.random.default_rng(2)

    @override
    def audio_data_updated(self, data: AudioAnalysisSource) -> None:
        clock = time.monotonic()
        self.t0 = clock if self.t0 is None else self.t0
        now = clock - self.t0
        dt = min(max(now - self.song_s, 0.0), 0.1)
        self.song_s = now
        sec = data.sections()
        self.section = sec.section if sec else SECTION_OTHER
        self.riser = 0.85 * self.riser + 0.15 * (sec.riser if sec else 0.0)
        if data.bpm_beat_now():
            if self.last_beat:
                self.beat_period = float(np.clip(now - self.last_beat, 0.25, 1.5))
            self.last_beat = now
            self.color_i += 1
        mel = self.melbank(filtered=False, size=32)
        low = float(np.mean(mel[:4])) if len(mel) else 0.0
        energy = float(np.mean(mel)) if len(mel) else 0.0
        self.energy_peak = max(self.energy_peak * 0.5 ** (dt / 4.0), energy, 0.05)
        self.energy = 0.7 * self.energy + 0.3 * min(1.0, energy / self.energy_peak)

        # the bass: now, over the last second or two, and the song's usual level
        kick_ref = self.low_fast
        self.low_fast += 0.3 * (low - self.low_fast)
        self.low_slow += min(1.0, dt / BASS_S) * (low - self.low_slow)
        self.low_peak = max(self.low_peak * 0.5 ** (dt / 30.0), self.low_slow)
        # the bass over its running level: about 1 on a drop's kick, 0 between them
        over = (self.low_fast - self.low_slow) / max(2 * self.low_peak, MIN_BASS)
        self.bass = float(np.clip(over, 0.0, 1.0))
        self.playing_s = self.playing_s + dt if energy > MIN_BASS else 0.0
        heard = self.low_peak > MIN_BASS
        # music for a while without bass yet (a song or set heard from its
        # breakdown) counts as a breakdown too
        reduced = (
            self.low_slow < REDUCED * self.low_peak
            if heard
            else self.playing_s > 2 * STARVED_S
        )
        starved = heard and self.low_slow < STARVED * self.low_peak
        self.starved_s = self.starved_s + dt if starved else 0.0
        tense = reduced or self.section in (SECTION_BREAKDOWN, SECTION_BUILDUP)
        self.tense_s = self.tense_s + dt if tense and not self.drop_look else 0.0
        # how far the build has come: aubio's riser, or how long the breakdown or
        # build has lasted; it climbs no faster than over BUILD_MIN_S, so the fill
        # always grows visibly, and drops at once
        rise = (self.riser - self.config.riser_floor) / 0.35
        built = (self.tense_s - 1.0) / (BUILD_BEATS * self.beat_period)
        target = float(np.clip(max(rise, built), 0.0, 1.0))
        self.build = min(target, self.build + dt / BUILD_MIN_S)

        # a kick: the filtered kick where LedFx reads one, else a jump in the low end
        if hasattr(data, "kick_filtered_now"):
            kick = _reads(data, "kick_filtered_now")
        else:
            kick = (
                low > 1.4 * kick_ref
                and low > MIN_BASS
                and now - self.last_kick > KICK_GAP_S
            )

        drop_start = bool(sec and sec.drop_start)
        back = (
            self.low_fast > self.config.surge * self.low_slow
            and self.low_fast > MIN_BASS
        )
        if not self.drop_look and (drop_start or (reduced and back)):
            # the bass comes back after a breakdown or build: the drop, now
            self.drop_look, self.hit_t = True, now
            self.drop_pending = None if drop_start else now + 2 * self.beat_period
        elif self.drop_pending is not None and now > self.drop_pending:
            if reduced and not (drop_start or self.section == SECTION_DROP):
                self.drop_look = False  # the bass did not stay: no drop
                self.hit_t = -9.0
            self.drop_pending = None
        elif (
            self.drop_look and self.drop_pending is None and self.starved_s > STARVED_S
        ):
            self.drop_look = False  # the bass has gone again: a breakdown

        if self.drop_look:
            if kick:
                self.rings.append((now, self.color_i))
            hit = (
                _reads(data, "snare_now") or _reads(data, "hat_now")
                if hasattr(data, "snare_now")
                else _reads(data, "onset")
            )
            if hit:
                n = len(self.spark_t)
                self.spark_t[self.rng.integers(0, n, max(1, n // 24))] = now
        if kick:
            self.last_kick = now
        self.rings = [r for r in self.rings if now - r[0] < RING_S]

    @override
    def render(self) -> None:
        n = self.pixel_count
        now = self.song_s
        out = np.zeros((n, 3))
        # 0 in the middle, 1 at the ends
        idx = np.abs(np.arange(n) - (n - 1) / 2) / (n / 2)
        if self.drop_look:
            # dark between kicks; the bass pumps a bar in the middle, and each
            # kick's ring runs out from it
            hot = HOT[self.color_i % len(HOT)]
            out[:] = hot * 0.03
            level = 0.7 + 0.3 * self.energy
            bar = np.clip((0.45 * self.bass - idx) / 0.1, 0, 1) * self.bass
            out = np.maximum(out, bar[:, None] * hot * level)
            for start, colour in self.rings:
                age = (now - start) / RING_S
                ring = np.clip(1 - np.abs(idx - age) / 0.18, 0, 1) * (1 - age) ** 1.5
                # the kick's own flash: most of the strip but its ends, fading
                # out over KICK_S
                core = np.clip((0.7 - idx) / 0.15, 0, 1) * max(
                    0.0, 1 - (now - start) / KICK_S
                )
                glow = np.maximum(ring, core)[:, None] * HOT[colour % len(HOT)] * level
                out = np.maximum(out, glow)
            sparks = np.clip(1 - (now - self.spark_t) / SPARK_S, 0, 1)
            out = np.maximum(out, sparks[:, None] * WHITE * 0.9)
        else:
            col = COOL[self.color_i % len(COOL)]
            r = self.build
            tense = self.tense_s > 0
            # calm: dark, breathing slowly (one breath every four beats), a small beat pulse
            breath = 0.5 + 0.5 * np.cos(
                2 * np.pi * (now - self.last_beat) / (4 * self.beat_period)
            )
            pulse = max(0.0, 1 - (now - self.last_beat) / 0.25) ** 2
            level = (0.03 if tense else 0.05) + 0.04 * breath + 0.12 * pulse
            out[:] = col * level
            if r > 0:
                # the build: light fills in from both ends (at most 60 % of the
                # strip) and brightens towards the drop, staying dimmer than it
                fill = np.clip((idx - (1 - 0.6 * r)) / 0.1, 0, 1)
                shimmer = 0.85 + 0.15 * np.cos(idx * 18 - now * 6)
                build = (
                    fill[:, None]
                    * (col * 0.5 + WHITE * 0.5)
                    * (0.06 + 0.34 * r)
                    * shimmer[:, None]
                )
                out = np.maximum(out, build)
        # the drop's shockwave: a white ring out from the middle, and the whole
        # strip white, fading over drop_hit_s
        age = (now - self.hit_t) / self.config.drop_hit_s
        if 0 <= age < 1:
            ring = np.clip(1 - np.abs(idx - age * 1.2) / 0.15, 0, 1)
            wash = (1 - age) ** 2
            out = np.maximum(
                out, np.maximum(ring * (1 - age * 0.5), wash)[:, None] * WHITE
            )
        self.pixels = out
