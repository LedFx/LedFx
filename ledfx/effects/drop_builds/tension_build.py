"""Blooms that follow the music, squeezed by walls of light closing in from both
ends; dark in the gap before the drop.

- Calm parts: the lows, mids and highs as three nested blooms from the middle,
  each as deep as it is loud against its own level lately, in cool colours that
  drift slowly. They breathe once a bar and lift a little on each beat. As a
  build comes on they swell slowly instead of jumping.
- A build: walls of light close in from both ends and squeeze the blooms into
  the middle. They pulse on the beat, from
  blue to hot pink, brighter as the build comes on, and thin lines run in from
  the ends on each beat, then on its halves.
- The gap: when the music falls away late in a build, the strip goes dark but
  for an ember in the middle, for at most GAP_BEATS.
"""

import numpy as np
from typing_extensions import override

from ledfx.effects.audio import SECTION_BUILDUP
from ledfx.effects.drop_builds import BuildBlock, BuildStyle

RISER_SPAN = 0.3  # a riser this far over its floor is a full build
BUILDUP_BEATS = 64  # a buildup without one is, after this many beats,
BUILDUP_MAX = 0.85  # this far on
CALM_MAX = 0.45  # and a long breakdown without either never gets past this
CLIMB_S = 6.0  # a build comes on over no less than this,
SINK_S = 1.5  # and sinks over this,
DIP = 0.7  # once it is wanted under this share of where it is
MIN_LEVEL = 0.02  # a melbank level under this is silence
MEL_RISE, MEL_FALL = 0.3, 0.05  # the blooms' smoothing, per block
SWELL_S = 1.5  # in a build the blooms swell over this long,
STEADY_AT = 0.35  # from this far into it: jumping, they would use up the flashes
# the drop's kicks need. Before that they jump with the music
PEAK_S = 6.0  # the loudest each bloom has been lately halves over this long
BLOOM_HUES = (0.8, 0.62, 0.52)  # lows violet, mids blue, highs teal
BLOOM_DEPTH = np.array([0.35, 0.32, 0.25])  # each at its loudest, of half the strip
BLOOM_LEVEL = 0.5  # the blooms at their brightest, of full
HUE_DRIFT_S = 32.0  # their colours swing to and fro over this long
WALL_HUE, BUILD_HUE = 0.68, 0.92  # the walls run from blue to hot pink
WALL_LEVEL = 0.24  # the walls at a full build, of full: room for the drop
PULSE_LEVEL = 0.07  # on the beat they brighten by this, of full: with a line, too
PULSE_PALE = 0.3  # little to count as a flash. They turn this much paler too
LINE_WIDTH = 0.035  # a line's half width, of half the strip
LINE_S = 0.33  # no lines closer than this: each LED brightens as one passes
LINE_SPEED = 0.8  # of half the strip a second: a faster one would light enough LEDs
# at once for FlashGuard to count it as a flash, and the drop's kicks need those
HALVES_FROM = 0.3  # how far into a build lines run on the half beats too
GAP_FROM = 0.5  # a gap counts only this far into a build
GAP_SHARE = 0.45  # the music under this share of its level lately is a gap
GAP_AFTER_S = 0.05  # once it has lasted this long (between two kicks is no gap)
GAP_BEATS = 4.0  # a gap is dark for at most this many beats
GAP_RAMP_S = 0.06  # going dark takes this long


def _hsv(hue: float, sat: float, value: float) -> np.ndarray:
    """A colour from hue (0 to 1, wrapping), saturation and value, as RGB 0 to 255."""
    k = np.mod(np.array([5.0, 3.0, 1.0]) + 6.0 * hue, 6.0)
    return 255.0 * value * (1.0 - sat * np.clip(np.minimum(k, 4.0 - k), 0.0, 1.0))


class Style(BuildStyle):
    def __init__(self, idx: np.ndarray) -> None:
        super().__init__(idx)
        self.loud = np.zeros(3)  # the lows, mids and highs, smoothed
        self.swell = np.zeros(3)  # and smoothed over a couple of seconds
        self.peak = np.full(3, MIN_LEVEL)  # and the loudest each was lately
        self.bars = 0.0  # how many have gone by: the blooms breathe once a bar
        self.level = 0.0  # the music's level over a few blocks
        self.usual = 0.0  # and over the last couple of seconds
        self.build = 0.0  # how far the build has come, 0 to 1
        self.buildup_s = 0.0  # how long the section tracker has heard a buildup
        self.hold_until = 0.0  # the build does not sink before this
        self.gap_s = 0.0  # how long the music has fallen away in a build

    @override
    def audio(self, block: BuildBlock) -> None:
        self.block = block
        self.bars += block.dt / (4 * block.beat_period)
        if not len(block.mel):
            return
        now = np.array([float(np.mean(x)) for x in np.array_split(block.mel, 3)])
        self.loud += np.where(now > self.loud, MEL_RISE, MEL_FALL) * (now - self.loud)
        self.swell += min(1.0, block.dt / SWELL_S) * (self.loud - self.swell)
        faded = self.peak * 0.5 ** (block.dt / PEAK_S)
        self.peak = np.maximum(np.maximum(faded, self.loud), MIN_LEVEL)

        level = float(np.mean(block.mel))
        self.level += 0.4 * (level - self.level)
        if not self.in_gap:
            self.usual += min(1.0, block.dt / 2.0) * (level - self.usual)
        away = self.level < GAP_SHARE * self.usual
        late = self.build >= GAP_FROM or self.gap_s > 0
        gap = away and late and not block.drop_look
        self.gap_s = self.gap_s + block.dt if gap else 0.0
        self._climb(block)

    def _climb(self, block: BuildBlock) -> None:
        """How far the build has come. Slower than block.build, which a long
        breakdown fills by itself: that brings the walls only part of the way
        in, and the riser or a buildup the rest."""
        buildup = block.section == SECTION_BUILDUP and not block.drop_look
        self.buildup_s = self.buildup_s + block.dt if buildup else 0.0
        built = self.buildup_s / (BUILDUP_BEATS * block.beat_period)
        target = max(
            block.rise / RISER_SPAN, min(BUILDUP_MAX, built), CALM_MAX * block.build
        )
        target = 0.0 if block.drop_look else min(1.0, target)
        if self.in_gap:  # the tracker may lose the build in the gap
            self.hold_until = block.now + GAP_BEATS * block.beat_period
        if target >= self.build:
            self.build = min(target, self.build + block.dt / CLIMB_S)
        elif block.drop_look or (
            block.now >= self.hold_until and target < DIP * self.build
        ):
            self.build = max(target, self.build - block.dt / SINK_S)

    @property
    def in_gap(self) -> bool:
        return 0 < self.gap_s < GAP_BEATS * self.block.beat_period

    @override
    def render(self, now: float) -> np.ndarray:
        build = self.build
        # the walls reach from the ends to front, the blooms fill what is between
        front = 1.0 - 0.92 * build**1.5  # slowly at first
        out = self._blooms(self.idx / front, now)
        if build > 0:
            out = self._walls(out, front, now)
        out = out * min(1.0, 5 * self.block.energy)  # silence is dark
        if self.in_gap and self.gap_s > GAP_AFTER_S:
            dark = min(1.0, (self.gap_s - GAP_AFTER_S) / GAP_RAMP_S)
            ember = np.clip(1 - self.idx / 0.06, 0, 1)[:, None] * 30.0
            out = out * (1 - dark) + ember * dark
        return out

    def _blooms(self, x: np.ndarray, now: float) -> np.ndarray:
        """x: 0 in the middle to 1 where the walls start."""
        block = self.block
        steady = min(1.0, self.build / STEADY_AT)
        hit = np.clip(self.loud / self.peak, 0.0, 1.0)
        swell = np.clip(self.swell / self.peak, 0.0, 1.0)
        loud = hit + steady * (swell - hit)
        breath = 0.88 + 0.12 * np.cos(2 * np.pi * self.bars)
        lift = 0.1 * max(0.0, 1 - (now - block.last_beat) / 0.25) * (1 - steady)
        drift = 0.1 * np.sin(2 * np.pi * now / HUE_DRIFT_S)
        out = np.tile(_hsv(BLOOM_HUES[0] + drift, 1.0, 0.04), (len(x), 1))
        edges = 0.08 + np.cumsum(loud * BLOOM_DEPTH)
        # the lows' own edge always jumps: violet and blue are about as bright
        edges[0] = min(0.08 + hit[0] * BLOOM_DEPTH[0], edges[1])
        for k in (2, 1, 0):  # the outermost first
            bright = min(1.0, (0.45 + 0.4 * loud[k]) * breath + lift)
            mask = np.clip((edges[k] - x) / 0.12, 0.0, 1.0)[:, None]
            colour = _hsv(BLOOM_HUES[k] + drift, 0.9, BLOOM_LEVEL * bright)
            out = out * (1 - mask) + colour * mask
        return out

    def _walls(self, out: np.ndarray, front: float, now: float) -> np.ndarray:
        block, build = self.block, self.build
        phase = min(1.0, (now - block.last_beat) / block.beat_period)
        pulse = (1.0 - phase) ** 1.5
        hue = WALL_HUE + build * (BUILD_HUE - WALL_HUE)
        level = WALL_LEVEL * (0.3 + 0.7 * build)
        level -= min(PULSE_LEVEL, 0.55 * level) * (1 - pulse)
        pale = PULSE_PALE * build * pulse
        wall = np.clip((self.idx - front) / 0.06, 0.0, 1.0)[:, None]
        out = out * (1 - wall) + _hsv(hue, 0.7 + 0.3 * build - pale, level) * wall
        halves = build >= HALVES_FROM and block.beat_period / 2 >= LINE_S
        steps = 2 if halves else 1
        run = (phase * steps) % 1.0
        reach = min(1.0 - front, LINE_SPEED * block.beat_period / steps)
        at = 1.0 - run * reach
        line = np.clip(1 - np.abs(self.idx - at) / LINE_WIDTH, 0.0, 1.0)[:, None]
        line = line * min(1.0, 4 * (1 - run))  # it fades out at the end of its run
        line = line * min(1.0, build / 0.15)  # none in a build that has hardly begun
        return np.maximum(out, line * _hsv(hue, 0.45, 0.4 + 0.4 * build))
