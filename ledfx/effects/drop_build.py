"""Drop Pulse before a drop: Energy's level bars, building up to it.

Drop Pulse decides how far a build has come and when the drop starts, and draws
the drop itself. This draws the rest.

Three bars from the middle for the lows, mids and highs, as Energy draws them.
They jump to the music's level on the beat, at most twice a second, and between
jumps every hit runs outwards through them as a ripple. As a build climbs the
bars tighten, their colors go from cool to hot, and a faint glow fills the strip
around them. Small white marks step in from the ends, one step a beat, then an
eighth, then a sixteenth note.

Late in a build the bars stop jumping: their length holds steady and the ripples
bunch up, so that the light stays even before the drop. The bars stay well under
full brightness, so the drop is brighter. First written as the energy_plus build style (LedFx #2421)."""

from dataclasses import dataclass

import numpy as np

from ledfx.effects.audio import AudioAnalysisSource, AudioReactiveEffect

# The bars' colors for the lows, mids and highs: cool in calm parts, warming
# towards CLIMAX as a build comes to its top
CALM = np.array([[150, 0, 255], [0, 255, 120], [0, 40, 255]], dtype=float)
CLIMAX = np.array([[255, 0, 0], [255, 110, 0], [255, 0, 110]], dtype=float)
# A long breakdown alone takes the build this far; the riser, from this much of
# it, takes it the rest of the way
UNRISEN = 0.75
FULL_RISE = 0.4
# The bars: Energy's length per unit of melbank level (at its blur of 4), how soft
# their ends are (in half-strips), and its smoothing at sensitivity 0.6, per
# sixtieth of a second
BAR_GAIN = 1.6 - 4.0 / 17
BAR_EDGE = 0.04
BAR_RISE = 0.6
BAR_DECAY = 0.35
JUMP_GAP_S = 0.51  # the bars jump and flare no closer than this: twice a second
JUMP_S = 0.08  # how long a jump may climb
ALONE_S = 0.8  # with no beat for this long they jump on the music alone,
JUMP = 0.1  # when it is this far over them
FOLLOW = 0.03  # between jumps they climb at most this far from their low
FALL = 0.9  # and fall this far in a second (lengths in half-strips)
# The ripples: how far they run in a second, how much darker the bars are between
# them, and how much of the strip the bars may light before they get shallower
RIPPLE_SPEED = 0.8
TIGHT_SPEED = 0.2  # near the top of a build: they bunch up, so the light stays even
RIPPLE_SMOOTH = 0.3  # per audio block
RIPPLE_DEPTH = 0.7
RIPPLE_AREA = 0.3
TIGHT_AREA = 0.2  # once they bunch up
RIPPLES = 128  # audio blocks of music kept for them: two seconds
# Over this much of a build the bars go from jumping to holding steady, so that
# the light is even right before the drop
STEADY = (0.4, 0.7)
STEADY_S = 1.5  # how slowly they then follow the music
STEADY_WHITE = 0.08  # and how far a beat still takes them towards white
NARROW = 0.5  # how much less far the bars reach: over a build, and again over STEADY
STEADY_REACH = 0.16  # and however loud the music, no further than this once steady
CALM_LEVEL = 0.75  # how bright the bars are in a calm part,
TOP_LEVEL = 0.8  # and at the top of a build
GLOW = 0.08  # how bright the strip around them glows at the top,
FLARE = 0.04  # and how much brighter on a jump
FLARE_S = 0.3  # how long a jump's flare takes to fade
# The marks' steps per beat, by how far the build has come: quarter notes, then
# eighths, then sixteenths
SUBDIVISIONS = ((0.35, 1), (0.7, 2), (np.inf, 4))
MARK_STEPS = 8  # how many steps from the ends
MARK_END = 0.3  # to this near the middle
MARK_WIDTH = 0.03  # a mark's length, in half-strips
MARK_S = 0.15  # how long a mark takes to fade
MARK_LIGHT = 0.045  # a mark lights a quarter of the strip by this much at most


@dataclass(frozen=True)
class BuildBlock:
    """What Drop Pulse knows after an audio block. Times are in seconds since
    the effect started."""

    now: float
    dt: float  # since the block before
    mel: np.ndarray  # 32 unfiltered melbank bands, low to high
    beat: bool  # a beat on this block
    beats: int  # how many so far
    beat_period: float
    last_beat: float
    energy: float  # the music's energy against its loudest lately, 0 to 1
    energy_peak: float  # that loudest, as a mean of mel
    section: int  # a SECTION_ value
    build: float  # how far a build has come, 0 to 1: the riser, or time in one
    rise: float  # the tracker's smoothed riser over riser_floor; 0 without one
    tense: bool  # in a breakdown or a build
    drop_look: bool  # the drop is showing, not the build-up
    data: AudioAnalysisSource  # for what else is read (onset(), ...)
    config: AudioReactiveEffect.Config  # Drop Pulse's settings, as they are now


def steps_per_beat(build: float) -> int:
    """How many steps a beat the marks take this far into a build: 1, 2 or 4."""
    return next(k for top, k in SUBDIVISIONS if build < top)


def bar_colors(build: float) -> np.ndarray:
    """The bars' colors this far into a build, each at full brightness and
    saturated on the way (a plain mix of cool and hot goes grey)."""
    mix = (1 - build) * CALM + build * CLIMAX
    mix -= 0.8 * mix.min(-1, keepdims=True)
    return mix * 255.0 / mix.max(-1, keepdims=True)


class BuildUp:
    """Built when the effect starts; keeps its smoothing state."""

    def __init__(self, idx: np.ndarray, near: np.ndarray, pixel_count: int) -> None:
        # Half of the light: each LED's distance from the middle, 0 there and 1 at the
        # end, and that of its nearer edge. A bar lights each LED it reaches into, so
        # that the middle of a light of 2 or 4 LEDs shows the short bars at a build's
        # top.
        self.idx = idx.astype(np.float64)  # for the ripples' times, exact after hours
        self.near = near
        self.pixel_count = pixel_count
        self.reach = np.zeros(3)  # how far the lows, mids and highs bars reach
        self.level = np.zeros(3)  # and the music, falling back slowly
        self.slow = np.zeros(3)  # and its average lately
        self.low = np.zeros(3)  # the bars' shortest since they jumped
        # how loud the music was against its level lately, oldest first
        self.hits_t = np.arange(-RIPPLES, 0) / 60.0
        self.hits = np.zeros(RIPPLES)
        self.bars = np.zeros((3, len(idx)), np.float32)
        self.drawn = 0.0  # when the bars were last drawn
        self.build = 0.0
        self.jump_t = -9.0  # when they last jumped
        self.mark_t = -9.0  # when the marks last stepped,
        self.mark_i = 0  # how many steps they have taken,
        self.beat_steps = 0  # and how many of those since the last beat
        n = pixel_count
        leds = max(1.0, np.ceil(MARK_WIDTH * n / 2))
        self.mark_level = min(1.0, MARK_LIGHT * max(1, round(n / 4)) / leds)

    def audio(self, block: BuildBlock) -> None:
        """Every audio block, in the drop too, so the bars are up to date when
        the drop ends."""
        # the lows, mids and highs as Energy splits them
        n = len(block.mel)
        thirds = np.split(block.mel, [int(0.2 * n), int(0.5 * n)])
        heard = np.array([np.mean(b) if len(b) else 0.0 for b in thirds])
        heard = np.clip(heard * BAR_GAIN, 0.0, 1.0)
        self.level = np.maximum(heard, self.level - FALL * block.dt)
        self.slow += min(1.0, block.dt / STEADY_S) * (self.level - self.slow)
        loud = float(np.sum(heard) / max(np.sum(self.level), 1e-3))
        self.hits_t = np.append(self.hits_t[1:], block.now)
        smooth = self.hits[-1] + RIPPLE_SMOOTH * (loud - self.hits[-1])
        self.hits = np.append(self.hits[1:], smooth)
        alone = not block.beats or block.now - block.last_beat > ALONE_S
        cue = block.beat or (alone and (self.level > self.reach + JUMP).any())
        if cue and block.now - self.jump_t > JUMP_GAP_S:
            self.jump_t = block.now
        if block.now - self.jump_t < JUMP_S:
            self.reach = self.low = np.maximum(self.reach, self.level)
        else:
            self.reach = np.minimum(self.level, self.low + FOLLOW)
            self.low = np.minimum(self.low, self.reach)
        self.build = min(block.build, max(UNRISEN, min(1.0, block.rise / FULL_RISE)))
        if block.beat:
            self._step(block.now, 0)
        elif block.beats and block.now - block.last_beat < 2 * block.beat_period:
            # the steps between beats; they carry on past one the tracker misses
            steps = steps_per_beat(self.build)
            step_s = block.beat_period / steps
            since = block.now - block.last_beat
            i = int((since + 0.5 * block.dt) / step_s)
            # the next beat's own step waits for the beat, unless it is late
            due = i % steps != 0 or since > block.beat_period + 0.5 * step_s
            if i > self.beat_steps and due:
                self._step(block.now, i)

    def _step(self, now: float, i: int) -> None:
        self.mark_t, self.beat_steps = now, i
        self.mark_i += 1

    def render(self, now: float) -> np.ndarray:
        """This half of the strip (red, green and blue x LEDs, 0 to 255) at now,
        which moves on between audio blocks. Called only after audio(), and not in
        the drop."""
        r = self.build
        colors = bar_colors(r).astype(np.float32)[:, :, None]
        frames = 60 * float(np.clip(now - self.drawn, 0.0, 0.1))
        self.drawn = now
        steady = float(np.clip((r - STEADY[0]) / (STEADY[1] - STEADY[0]), 0, 1))
        reach = self.reach + steady * (self.slow - self.reach)
        reach *= (1 - NARROW * r) * (1 - NARROW * steady)
        capped = STEADY_REACH * np.tanh(reach / STEADY_REACH)
        reach += steady * (capped - reach)
        within = reach.astype(np.float32)[:, None] - self.near
        within = np.clip(within / BAR_EDGE, 0.0, 1.0)
        bars = np.zeros_like(self.bars)
        for band in np.argsort(-reach, kind="stable"):  # the shortest on top
            bars += within[band] * (colors[band] - bars)
        bars *= CALM_LEVEL + (TOP_LEVEL - CALM_LEVEL) * r
        # The bars rise faster than they fall: of what both would leave of the way,
        # the larger one is right for a fall and for a rise.
        behind = self.bars - bars
        rising = behind * float((1 - BAR_RISE) ** frames)
        behind *= float((1 - BAR_DECAY) ** frames)
        self.bars = np.maximum(behind, rising, out=behind)
        self.bars += bars

        # each hit runs out from the middle; over more of the strip they are fainter
        peak = self.bars.max(0)
        lit_leds = 2 * np.count_nonzero(peak > 25.0)
        if self.pixel_count % 2 and peak[0] > 25.0:
            lit_leds -= 1  # both halves have the middle one
        lit = max(lit_leds / self.pixel_count, 1e-3)
        area = RIPPLE_AREA + steady * (TIGHT_AREA - RIPPLE_AREA)
        depth = RIPPLE_DEPTH * min(1.0, (area / lit) ** 2)
        lag = (1 - steady) / RIPPLE_SPEED + steady / TIGHT_SPEED
        hit = np.interp(now - self.idx * lag, self.hits_t, self.hits)
        rippled = (1 - depth * (1 - hit)).astype(np.float32)
        out = self.bars * rippled

        flare = max(0.0, 1 - (now - self.jump_t) / FLARE_S) ** 2
        # a jump takes the bars towards white, no brighter than they are
        white = flare * ((1 - steady) * (0.15 + 0.35 * r) + steady * STEADY_WHITE)
        if white:
            out *= 1 - white
            out += peak * rippled * white
        np.maximum(out, r * (GLOW + FLARE * flare) * colors[0], out=out)
        step = (self.mark_i % MARK_STEPS + 0.5) / MARK_STEPS
        place = 1 - (1 - MARK_END) * step
        fade = max(0.0, 1 - (now - self.mark_t) / MARK_S) * min(1.0, 3 * r)
        if fade:
            half = MARK_WIDTH / 2
            start, end = self.idx.searchsorted((place - half, place + half))
            mark = out[:, start:end]
            np.maximum(mark, fade * self.mark_level * 255, out=mark)
        return out
