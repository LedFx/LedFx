"""Drop Pulse: an effect that follows the song's shape, from aubio-ledfx's
section tracker (AudioAnalysisSource.sections).

- Calm parts and breakdowns are dark and slow: the strip breathes in cool
  colours, with a small pulse on each beat.
- In a breakdown or a build (the section tracker's, or the bass down to under
  half its usual level), or while the riser climbs, light fills in from both
  ends and brightens towards the drop.
- The drop hits with a white shockwave from the middle that lasts drop_hit_s.
  It fires on the section tracker's drop, or before it when, after a riser,
  the bass drops out and jumps back to near the song's own kicks (with no
  breakdown heard by the tracker it has to jump further). A soft thump in a breakdown is no drop,
  and one drop hits once: the next is at least DROP_GAP_S later. The drop look
  ends when the bass has been gone for two seconds, or the tracker has said
  breakdown or build for BACK_S.
- In the drop, the strip is dark between kicks; each kick sends a hot-coloured
  ring out from the middle (on the filtered kick where LedFx reads one, else on
  a low-end jump), as bright as the music's energy, and snares and hi-hats
  (or onsets, where LedFx reads no drums) sparkle in white.

Large areas flash at most three times in any second (FlashGuard), whatever the
music does, unless fast_flashes is turned on.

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
BACK_S = 4.0  # a breakdown or build the tracker hears for this long ends a drop
BUILD_BEATS = 32  # how many beats of a breakdown or build fill the strip
BUILD_MIN_S = 8.0  # and in no less than this
# FlashGuard: a flash is FLASH_AREA of the LEDs brightening by a tenth of full
# from their last low within FLASH_SPAN_S of each other, as in WCAG 2.3.1's
# general flash; at most MAX_FLASHES in any second. A LED is held at FLASH_HOLD
# over its low or let past FLASH_RISE, so none stops near the tenth
FLASH_RISE = 0.11
FLASH_HOLD = 0.08
FLASH_FALL = 0.09
FLASH_AREA = 0.25
FLASH_SPAN_S = 0.12
FLASH_WINDOW_S = 1.02  # a second, and a frame to spare
MAX_FLASHES = 3
# The latest of the three is kept for a beat, a kick or the drop, for this long
FLASH_KEEP_S = 0.1
LUMINANCE = np.array([0.2126, 0.7152, 0.0722]) / 255.0


def _reads(data: AudioAnalysisSource, name: str) -> bool:
    """data.<name>() where this LedFx has it (the drums triggers), else False."""
    read: Callable[[], bool] | None = getattr(data, name, None)
    return bool(read()) if callable(read) else False


class FlashGuard:
    """Holds back brightening that would make a large area flash more than
    MAX_FLASHES times in any second. Fast flashing over a large area can set
    off seizures in people with photosensitive epilepsy.

    Each LED is followed by its luminance and by its brightest channel (a
    saturated red flash has little luminance). A LED rises when it goes
    clearly over its last low, or jumps on from where it was. Any number of
    LEDs may rise together in a flash; between flashes only as many as stay
    under area (a share of them) in FLASH_SPAN_S may, those nearest the middle
    first, and the rest are held just over their low."""

    def __init__(self, idx: np.ndarray, area: float) -> None:
        n = len(idx)
        self.order = np.argsort(idx, kind="stable")
        self.room = max(1, int(np.ceil(area * n)) - 1)
        self.up = np.zeros((2, n), dtype=bool)
        self.turn = np.zeros((2, n))  # the last low while down, high while up
        self.base = np.zeros((2, n))  # where a jump is measured from
        self.rose_t = np.full(n, -9.0)  # when each LED last rose
        self.in_flash = np.zeros(n, dtype=bool)  # and if it was in the last flash
        self.flashes: list[float] = []  # when the last second's flashes began

    def apply(self, pixels: np.ndarray, now: float, keep: bool) -> np.ndarray:
        """pixels, held back where they would flash too often; keep: this is
        a beat, a kick or the drop, which may use the last flash."""
        pixels = np.clip(pixels, 0.0, 255.0)
        self.flashes = [t for t in self.flashes if now - t <= FLASH_WINDOW_S]
        signals = np.stack([pixels @ LUMINANCE, pixels.max(-1) / 255.0])
        just_rose = now - self.rose_t < FLASH_SPAN_S
        crosses = ~self.up & (signals > self.turn + FLASH_HOLD)
        clearly = (~self.up & (signals > self.turn + FLASH_RISE)).any(0)
        jumps = (self.up & (signals > self.base + FLASH_RISE)).any(0) & ~just_rose
        wants = clearly | jumps
        recent = just_rose & ~self.in_flash
        allowed = wants
        flash = False
        if np.count_nonzero(wants | recent) > self.room:
            budget = MAX_FLASHES if keep else MAX_FLASHES - 1
            rested = not self.flashes or now - self.flashes[-1] >= FLASH_SPAN_S
            flash = rested and len(self.flashes) < budget
            if flash:
                self.flashes.append(now)
            else:
                ranked = self.order[(wants & ~recent)[self.order]]
                room = self.room - np.count_nonzero(recent)
                allowed = wants & recent & (room >= 0)
                allowed[ranked[: max(0, room)]] = True
        # hold every LED that would rise and may not
        held = (crosses.any(0) | jumps) & ~allowed
        limit = np.where(
            self.up,
            np.where(jumps, self.base + FLASH_HOLD, np.inf),
            self.turn + FLASH_HOLD,
        )
        scale = np.min(limit / np.maximum(signals, 1e-6), axis=0)
        scale = np.where(held, np.minimum(scale, 1.0), 1.0)
        pixels = pixels * scale[:, None]
        signals = signals * scale

        self.rose_t[allowed] = now
        # a flash made up partly of LEDs that rose before it has no room left
        whole = flash and np.count_nonzero(clearly) > self.room
        self.in_flash = (self.in_flash & ~allowed) | (allowed & whole)
        rose = ~self.up & allowed & (signals > self.turn + FLASH_RISE)
        fell = self.up & (signals < self.turn - FLASH_FALL)
        self.up = (self.up | rose) & ~fell
        further = np.where(
            self.up, np.maximum(self.turn, signals), np.minimum(self.turn, signals)
        )
        self.turn = np.where(rose | fell, signals, further)
        follow = allowed | just_rose
        self.base = np.where(follow, signals, np.minimum(self.base, signals))
        return pixels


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
        fast_flashes: bool = Field(
            False,
            description="WARNING: lets large areas flash more than three times a second, which can trigger seizures in people with photosensitive epilepsy",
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
        self.bass = 0.0  # the bass over its running level, 0 to 1
        self.build = 0.0  # how far a build has come, 0 to 1
        self.color_i = 0
        self.beat_period = 0.5
        self.last_beat = 0.0
        self.last_kick = -9.0
        self.drop_look = False
        self.hit_t = -99.0  # when the drop's shockwave started
        self.rings: list[tuple[float, int]] = []  # (start, colour) of each kick's ring
        self.spark_t = np.full(pixel_count, -9.0)  # when each LED last sparkled
        self.rng = np.random.default_rng(2)
        middle = (pixel_count - 1) / 2
        idx = np.abs(np.arange(pixel_count) - middle) / (pixel_count / 2)
        self.guard = FlashGuard(idx, FLASH_AREA)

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
        if (
            (drop_start or back)
            and not self.drop_look
            and now - self.hit_t > DROP_GAP_S
        ):
            self.drop_look, self.hit_t = True, now
            self.down_s = self.starved_s = 0.0  # the bass has this long to stay
        elif back:
            self.down_s = 0.0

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
        if self.config.fast_flashes:
            self.pixels = out
            return
        # the drop, a kick or a beat may use the second's last flash; the bar may not
        marked = max(self.hit_t, self.last_kick, self.last_beat)
        self.pixels = self.guard.apply(out, now, keep=now - marked < FLASH_KEEP_S)
