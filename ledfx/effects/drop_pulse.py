"""Drop Pulse: an effect that follows the song's shape, from aubio-ledfx's
section tracker (AudioAnalysisSource.sections).

- Before a drop it plays the build_style: a module in ledfx/effects/drop_builds.
- In a breakdown or a build (the section tracker's, or the bass down to under
  half its usual level), or while the riser climbs, the build level the style
  follows rises towards the drop.
- The drop hits with a white shockwave from the middle that lasts drop_hit_s.
  It fires on the section tracker's drop, or before it when, after a riser,
  the bass drops out and jumps back to near the song's own kicks (with no
  breakdown heard by the tracker it has to jump further). A soft thump in a
  breakdown is no drop, and one drop hits once: the next is at least DROP_GAP_S
  later. The drop look ends when the bass has been gone for two seconds, or the
  tracker has said breakdown or build for BACK_S.
- In the drop, the strip is dark between kicks; each kick sends a hot-coloured
  ring out from the middle (on the filtered kick where LedFx reads one, else on
  a low-end jump), as bright as the music's energy, and snares and hi-hats
  (or onsets, where LedFx reads no drums) sparkle in white.

FlashGuard aims to keep large areas to three flashes in any second, whatever the
music does, unless fast_flashes is turned on. It is no guarantee. The limit comes
before the kicks: from about 170 bpm, a kick on every beat is more than three a
second, and some of them come up to 50 ms late, or are held back.

Without a section tracker in the installed aubio-ledfx, the effect still
breathes and pulses on the beat.
"""

import time
from collections.abc import Callable

import numpy as np
from pydantic import Field
from typing_extensions import override  # typing.override is Python 3.12+

from ledfx.configuration.fields import (
    X_LEGACY_SOURCE,
    CoercedFloat,
    EnumSource,
    register_enum_source,
)
from ledfx.configuration.plugin import TypedConfig
from ledfx.effects import drop_builds
from ledfx.effects.audio import (
    SECTION_BREAKDOWN,
    SECTION_BUILDUP,
    SECTION_DROP,
    SECTION_OTHER,
    AudioAnalysisSource,
    AudioReactiveEffect,
)
from ledfx.effects.drop_builds import BuildBlock
from ledfx.effects.flash_guard import MAX_FLASHES, FlashGuard

HOT = np.array([[255, 30, 0], [255, 0, 150], [255, 150, 0]], dtype=float)
WHITE = np.array([255.0, 255.0, 255.0])
RING_S = 0.45  # how long a kick's ring takes to reach the ends
KICK_S = 0.3  # how long a kick's flash takes to fade
KICK_GAP_S = 0.18  # no two low-end kicks closer than this
BAR_S = 0.05  # how long a kick holds the bass bar full,
BAR_HELD_S = 3.0  # for this long after a drop, to keep its first kicks
SPARK_S = 0.08  # how long a sparkle lasts
BASS_S = 1.5  # the bass level is smoothed over this long
MIN_BASS = 0.02  # a low end under this is no bass at all
# the bass is down (a breakdown or build) below this share of its usual level,
REDUCED = 0.5
RESTORED = 0.7  # and back over this one
STARVED = 0.35  # and gone below this share
STARVED_S = 2.0  # gone for this long ends a drop
# When the bass coming back is a drop. Chosen on 49 Raveform tracks with
# annotated drops and checked on 50 others (LedFx #2358).
# After a riser, within NEAR_S of a breakdown or build the tracker heard:
RISER = 0.2  # the tracker's riser reached this lately (it fades over RISER_S);
RISER_S = 8.0
NEAR_S = 8.0
DOWN_S = 0.6  # the bass was down for this long (its smoothed level),
KICK_SHARE = 0.6  # and comes back to this share of the song's kicks
MIN_HIT = 0.05  # and to at least this level
# Where the tracker heard no breakdown (or there is none), it takes more:
FAR_DOWN_S = 3.0
FAR_KICK_SHARE = 0.8
FAR_SURGE = 2.5  # x surge
FIRST_S = 8.0  # with no bass heard yet: music without it for this long
DROP_GAP_S = 8.0  # one drop, one shockwave: no other sooner than this
# A drop follows a breakdown or a build. Without this much of one lately, the
# tracker's drop (LedFx started mid-song, say) shows the drop look, but no hit
TENSION_S = 2.0
TENSION_MAX_S = 20.0  # it adds up to this, and fades at a quarter of the pace
AWAY_S = 4.0  # in the drop look, the tracker's drop hits after this long out of one
STRONG_KICK = 0.5  # of the song's kicks: a kick over it may use the last flash
BACK_S = 4.0  # a breakdown or build the tracker hears for this long ends a drop
BUILD_BEATS = 32  # how many beats of a breakdown or build fill the strip
BUILD_MIN_S = 8.0  # and in no less than this
BUILD_SINK_S = 3.0  # how long a full build takes to sink when the music lets go
# The drop and its kicks may use the second's last flash, for this long
FLASH_KEEP_S = 0.1
# From this far into a build the style gets no flash (FlashGuard.apply with most 0),
# but light may come back after a blackout: a flash in the second before the drop
# would cost the drop a kick
RIPE = 0.5

# The settings page lists the styles there are; the exported schema gives only
# the default, so a new style changes no generated file.
register_enum_source("drop_pulse_builds", EnumSource(options=drop_builds.styles))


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
            4.0,
            description="How far the bass has to jump over its level of the last second or two to start a drop",
            ge=1.2,
            le=20.0,
        )
        drop_hit_s: CoercedFloat = Field(
            0.3,
            description="How long the drop's white shockwave lasts, in seconds",
            ge=0.1,
            le=1.5,
        )
        build_style: str = Field(
            drop_builds.DEFAULT,
            description="What plays before a drop. fill: dark, then light filling in from both ends",
            examples=[drop_builds.DEFAULT],
            json_schema_extra={X_LEGACY_SOURCE: "drop_pulse_builds"},
        )
        fast_flashes: bool = Field(
            False,
            description="WARNING: turns off the limit that aims for at most three large flashes a second. Fast flashing can trigger seizures in people with photosensitive epilepsy. The limit lowers that risk, but is no guarantee",
        )

    config = TypedConfig(Config)

    def on_activate(self, pixel_count: int) -> None:
        self.song_s = 0.0  # seconds, on the audio blocks' clock
        self.t0: float | None = None
        self.riser = 0.0
        self.riser_lately = 0.0  # its highest lately
        self.section = SECTION_OTHER
        self.energy = 0.0  # the music's energy against its loudest lately, 0 to 1
        self.energy_peak = 0.05
        self.low_fast = 0.0  # the low melbank bands, smoothed over a few frames
        self.low_slow = 0.0  # and over BASS_S
        self.low_peak = 0.0  # the song's usual bass level: the loudest low_slow lately
        self.kick_peak = (
            0.0  # how loud the song's kicks are: the loudest low_fast lately
        )
        self.starved_s = 0.0  # how long the bass has been gone
        self.down_s = 0.0  # and how long it has been down
        self.tracked_s = 0.0  # how long the tracker has said breakdown or build
        self.tracked_t = -99.0  # and when it last did
        self.tense_s = 0.0  # how long a breakdown or build has lasted
        self.tension_s = 0.0  # how much of one there was lately
        self.away_s = 0.0  # how long the tracker has said anything but drop
        self.bass = 0.0  # the bass over its running level, 0 to 1
        self.build = 0.0  # how far a build has come, 0 to 1
        self.color_i = 0
        self.beat_period = 0.5
        self.last_beat = 0.0
        self.last_kick = -9.0
        self.strong_kick = False
        self.drop_look = False
        self.hit_t = -99.0  # when the drop's shockwave started
        self.rings: list[tuple[float, int]] = []  # (start, colour) of each kick's ring
        self.spark_t = np.full(pixel_count, -9.0)  # when each LED last sparkled
        self.rng = np.random.default_rng(2)
        # each LED's distance from the middle: 0 there, 1 at the ends
        middle = (pixel_count - 1) / 2
        self.idx = np.abs(np.arange(pixel_count) - middle) / (pixel_count / 2)
        rows = getattr(getattr(self, "_virtual", None), "rows", 1)
        self.guard = FlashGuard(pixel_count, rows)
        self.style_name = self.config.build_style
        self.style = drop_builds.create(self.style_name, self.idx)

    @override
    def audio_data_updated(self, data: AudioAnalysisSource) -> None:
        clock = time.monotonic()
        self.t0 = clock if self.t0 is None else self.t0
        now = clock - self.t0
        dt = min(max(now - self.song_s, 0.0), 0.1)
        self.song_s = now
        sec = data.sections()
        section_before = self.section
        self.section = sec.section if sec else SECTION_OTHER
        riser = sec.riser if sec else 0.0
        self.riser = 0.85 * self.riser + 0.15 * riser
        self.riser_lately = max(riser, self.riser_lately - dt / RISER_S)
        beat = bool(data.bpm_beat_now())
        if beat:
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
        kick_ref, peak_before = self.low_fast, self.low_peak
        self.low_fast += 0.3 * (low - self.low_fast)
        self.low_slow += min(1.0, dt / BASS_S) * (low - self.low_slow)
        self.low_peak = max(self.low_peak * 0.5 ** (dt / 30.0), self.low_slow)
        # the bass over its running level: about 1 on a drop's kick, 0 between them
        over = (self.low_fast - self.low_slow) / max(2 * self.low_peak, MIN_BASS)
        self.bass = float(np.clip(over, 0.0, 1.0))
        kicks = self.kick_peak  # before this block's own hit
        bass_known = peak_before > MIN_BASS
        self.kick_peak = max(kicks * 0.5 ** (dt / 45.0), self.low_fast)
        heard = self.low_peak > MIN_BASS
        # music without bass yet (a song or set heard from its breakdown) counts
        # as the bass being down too
        if self.low_slow < REDUCED * self.low_peak if heard else energy > MIN_BASS:
            self.down_s += dt
        elif heard and self.low_slow > RESTORED * self.low_peak:
            self.down_s = 0.0
        starved = heard and self.low_slow < STARVED * self.low_peak
        self.starved_s = self.starved_s + dt if starved else 0.0
        tracked = self.section in (SECTION_BREAKDOWN, SECTION_BUILDUP)
        self.tracked_s = self.tracked_s + dt if tracked else 0.0
        self.tracked_t = now if tracked else self.tracked_t
        tense = tracked or self.down_s > 0
        self.tension_s += dt if tense else -dt / 4
        self.tension_s = min(max(self.tension_s, 0.0), TENSION_MAX_S)
        away_s = self.away_s  # before this block
        self.away_s = 0.0 if self.section == SECTION_DROP else away_s + dt
        self.tense_s = self.tense_s + dt if tense and not self.drop_look else 0.0
        # how far the build has come: aubio's riser, or how long the breakdown or
        # build has lasted; it climbs no faster than over BUILD_MIN_S, so a
        # build always grows visibly, and sinks over BUILD_SINK_S
        rise = (self.riser - self.config.riser_floor) / 0.35
        built = (self.tense_s - 1.0) / (BUILD_BEATS * self.beat_period)
        target = float(np.clip(max(rise, built), 0.0, 1.0))
        climbing = min(target, self.build + dt / BUILD_MIN_S)
        sinking = max(target, self.build - dt / BUILD_SINK_S)
        self.build = climbing if target > self.build else sinking

        # a kick: the filtered kick where LedFx reads one, else a jump in the low end
        if hasattr(data, "kick_filtered_now"):
            kick = _reads(data, "kick_filtered_now")
        else:
            kick = (
                low > 1.4 * kick_ref
                and low > MIN_BASS
                and now - self.last_kick > KICK_GAP_S
            )

        if self.drop_look and (
            self.starved_s > STARVED_S
            or (self.tracked_s > BACK_S and now - self.hit_t > BACK_S)
        ):
            self.drop_look = False
        drop_start = bool(sec and sec.drop_start) or (
            self.section == SECTION_DROP and section_before != SECTION_DROP
        )
        near = now - self.tracked_t < NEAR_S
        rising = near and self.riser_lately >= RISER
        if not bass_known and (near or sec is None):
            down_s, share, surge = FIRST_S, KICK_SHARE, 1.0
        elif bass_known and rising:
            down_s, share, surge = DOWN_S, KICK_SHARE, 1.0
        elif near or not bass_known:
            # a breakdown without a riser, or a song's first bass after an intro
            # that is no breakdown: the tracker's drop only
            down_s, share, surge = np.inf, KICK_SHARE, 1.0
        else:
            down_s, share, surge = FAR_DOWN_S, FAR_KICK_SHARE, FAR_SURGE
        back = (
            self.down_s >= down_s
            and self.low_fast > max(share * kicks, MIN_HIT)
            and self.low_fast > surge * self.config.surge * self.low_slow
        )
        called = drop_start and self.tension_s >= TENSION_S
        if self.drop_look:  # a drop after a breakdown nothing else heard
            called = called and away_s >= AWAY_S
            back = back and bass_known and rising
        if (called or back) and now - self.hit_t > DROP_GAP_S:
            self.drop_look, self.hit_t = True, now
            self.tension_s = 0.0
            self.down_s = self.starved_s = 0.0  # the bass has this long to stay
        elif drop_start and not self.drop_look:
            self.drop_look, self.starved_s = True, 0.0
        elif back:
            self.down_s = 0.0

        if self.drop_look:
            self.build = 0.0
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
            self.strong_kick = low >= STRONG_KICK * self.kick_peak
        self.rings = [r for r in self.rings if now - r[0] < RING_S]

        if self.config.build_style != self.style_name:
            self.style_name = self.config.build_style
            self.style = drop_builds.create(self.style_name, self.idx)
        self.style.audio(
            BuildBlock(
                now=now,
                dt=dt,
                mel=mel,
                beat=beat,
                beats=self.color_i,
                beat_period=self.beat_period,
                last_beat=self.last_beat,
                energy=self.energy,
                energy_peak=self.energy_peak,
                section=self.section,
                build=self.build,
                rise=max(0.0, self.riser - self.config.riser_floor),
                tense=self.tense_s > 0,
                drop_look=self.drop_look,
                data=data,
                config=self.config,
            )
        )

    @override
    def render(self) -> None:
        if self.t0 is None:  # no audio block yet
            self.pixels = np.zeros((self.pixel_count, 3))
            return
        now = time.monotonic() - self.t0  # frames come between blocks too
        idx = self.idx
        if self.drop_look:
            # dark between kicks; the bass pumps a bar in the middle, and each
            # kick's ring runs out from it
            hot = HOT[self.color_i % len(HOT)]
            out = np.tile(hot * 0.03, (len(idx), 1))
            level = 0.7 + 0.3 * self.energy
            # (full from the start of a drop's first kicks: were it to dim with the
            # shockwave or a kick's flash and come up after it, that would be a second
            # flash. Not later on: where the song's own bass comes a little after its
            # kick, the bar let go and came up again, a second flash all the same)
            held = now - self.last_kick < BAR_S and now - self.hit_t < BAR_HELD_S
            bass = 1.0 if held else self.bass
            bar = np.clip((0.45 * bass - idx) / 0.1, 0, 1) * bass
            out = np.maximum(out, bar[:, None] * hot * level)
            for start, colour in self.rings:
                age = min(1.0, (now - start) / RING_S)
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
            out = self.style.render(now)
        # the drop's shockwave: the whole strip white, and the white runs out from
        # the middle, fading behind its front. No LED brightens twice, so it is
        # one flash and leaves the kicks after it theirs
        age = (now - self.hit_t) / self.config.drop_hit_s
        if 0 <= age < 1:
            ahead = np.clip((idx - age * 1.2) / 0.15 + 1, 0, 1)
            wash = (1 - age) ** 2
            white = np.maximum(ahead * (1 - age * 0.5), wash)
            out = np.maximum(out, white[:, None] * WHITE)
        if self.config.fast_flashes:
            self.pixels = out
            return
        # the second's last flash is kept for the drop before it, and for its
        # strong kicks in it
        hit = now - self.hit_t < FLASH_KEEP_S
        kicked = self.strong_kick and now - self.last_kick < FLASH_KEEP_S
        kicked = kicked and self.drop_look
        most = MAX_FLASHES if hit or kicked else MAX_FLASHES - 1
        if self.build >= RIPE:  # it is 0 in the drop
            most = 0
        # by the clock as the frame goes out, not as its drawing began
        self.pixels = self.guard.apply(out, time.monotonic() - self.t0, most)
