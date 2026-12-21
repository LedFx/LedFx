"""Waves that never stop: in from both ends at the tempo, wound up by a build."""

import numpy as np
from typing_extensions import override

from ledfx.color import hsv_to_rgb_vect
from ledfx.effects.drop_builds import BuildBlock, BuildStyle

# hues for the music's darkest sounds (purple) and brightest (green-cyan)
HUE_LOW, HUE_HIGH = 0.86, 0.42
SPEED = 0.4  # how many wavelengths the waves travel in a beat, at rest
WIND_UP = 2.5  # and this many times as far at the end of a build
MAX_RATE = 2.0  # wavelengths a second at most, or the waves count as flashing
WAVES = 2.5  # waves over the lit part of each half of the strip at rest
WAVES_WOUND = 3.5  # and at the end of a build
FRONT = 0.06  # how much of a wave is its rising front
TAIL = 0.7  # and how its tail fades: under 1 stays bright longer
LOW = 0.12  # how bright the strip stays between the crests
LOW_WOUND = 0.5  # and at the end of a build
REACH = 0.9  # how far out the waves come from when the music is at its quietest
CORE = 0.4  # and at the end of a build: squeezed into the middle
REACH_S = 0.6  # the lit part grows and shrinks over this long
WIND_S = 20.0  # a build winds up over no less than this, so a long one keeps going
UNWIND_S = 8.0  # and lets go this slowly, holding over a gap before the drop
DIMMED = 0.35  # how much dimmer the waves are at the end of a build
LEVEL_RELEASE_S = 0.25  # the waves' brightness falls back this slowly
ACCENT = 0.25  # the music jumping this far over its level is an accent,
ACCENT_S = 0.15  # which sends in a bright stretch this long
STRONG_GAP_S = 0.53  # full pulses are this far apart: two flashes a second
STRONG = 0.45  # how much of the brightness a full pulse adds, gone by the next beat
SPARED = 0.8  # and how much less at the end of a build: the drop needs the flashes
WEAK = 0.1  # and a beat between: too little to count as a flash
MIN_LEVEL = 0.01  # a melbank under this is silence
PAST = 400  # audio blocks of loudness and hue the waves carry in


class Style(BuildStyle):
    """Waves flow from both ends to the middle at the song's tempo, and the strip
    pulses on the beat. They reach further out the louder the music is, and come
    in as bright as it is loud and in the colour of its spectral balance, which
    they carry to the middle. A build winds them up: faster, closer, whiter, squeezed
    into the middle, for the drop to throw back out."""

    def __init__(self, idx: np.ndarray) -> None:
        super().__init__(idx)
        self.now = 0.0
        self.flow = 0.0  # where the waves are at the last block, in wavelengths
        self.rate = 0.0  # and how fast they go, in wavelengths a second
        self.wind = 0.0  # how far a build has wound them up, 0 to 1
        self.level = 0.0  # how loud the music is against its loudest lately
        self.reach = 0.0  # and over REACH_S
        self.playing = 0.0  # 1 while there is music, fading to 0 in silence
        self.balance = 0.5  # the spectral balance: 0 all bass, 1 all highs
        self.usual_balance = 0.5  # and over the last few seconds
        self.accent = 0.0  # 1 on an accent, fading over ACCENT_S
        self.full = STRONG  # how much a full pulse adds now
        self.pulse = 0.0  # how much the last beat's pulse added
        self.pulse_t = -9.0  # and when
        self.period = 0.5
        # the flow, loudness and hue of the last blocks, oldest first
        self.past = np.zeros((3, PAST))

    @override
    def audio(self, block: BuildBlock) -> None:
        now, dt, period = block.now, block.dt, block.beat_period
        self.now = now
        if block.beat:
            every = int(np.ceil(STRONG_GAP_S / period))  # each beat, or each second one
            self.full = STRONG * (1 - SPARED * self.wind)
            self.pulse = self.full if block.beats % every == 0 else WEAK
            self.pulse_t, self.period = now, period
        self.wind = max(
            min(block.build, self.wind + dt / WIND_S), self.wind - dt / UNWIND_S
        )
        self.rate = min(SPEED * WIND_UP**self.wind / period, MAX_RATE)
        self.flow += self.rate * dt

        loud = min(1.0, float(np.mean(block.mel)) / block.energy_peak)
        accent = loud > self.level + ACCENT
        rise = 0.6 if loud > self.level else min(1.0, dt / LEVEL_RELEASE_S)
        self.level += rise * (loud - self.level)
        self.reach += min(1.0, dt / REACH_S) * (loud - self.reach)
        low, mid, high = (float(np.mean(part)) for part in np.array_split(block.mel, 3))
        music = low + mid + high > 3 * MIN_LEVEL
        self.playing += min(1.0, dt / 0.5) * (float(music) - self.playing)
        if music:
            balance = (0.5 * mid + high) / (low + mid + high)
            self.balance += min(1.0, dt / 0.08) * (balance - self.balance)
            # as the music starts, take its balance as the usual one
            slow = 1.0 if self.playing < 0.2 else min(1.0, dt / 6.0)
            self.usual_balance += slow * (balance - self.usual_balance)
        bright = float(np.clip(0.5 + 4 * (self.balance - self.usual_balance), 0, 1))
        self.accent = 1.0 if accent else max(0.0, self.accent - dt / ACCENT_S)
        self.past = np.roll(self.past, -1, axis=1)
        hue = HUE_LOW + (HUE_HIGH - HUE_LOW) * bright
        self.past[:, -1] = self.flow, max(0.75 * self.level, self.accent), hue

    @override
    def render(self, now: float) -> np.ndarray:
        r = self.wind
        flow = self.flow + self.rate * float(np.clip(now - self.now, 0, 0.05))
        loose = REACH + (1 - REACH) * self.reach
        u = self.idx / (loose * (1 - r) + CORE * r)  # 0 in the middle, 1 at the edge
        inside = np.clip((1 - u) / 0.15, 0, 1)
        waves = WAVES + (WAVES_WOUND - WAVES) * r
        # a sharp front runs in, with a long tail behind it: few LEDs brighten at
        # once, so the waves should not count as a flash (a smooth one lifts half of them)
        phase = (waves * u + flow) % 1.0
        tail = ((1 - phase) / (1 - FRONT)) ** TAIL
        crest = np.where(phase < FRONT, phase / FRONT, np.minimum(tail, 1))
        # each part of a wave keeps the loudness and hue it came in with
        came_in = flow - waves * (1 - np.minimum(u, 1))
        loud = np.interp(came_in, self.past[0], self.past[1])
        hue = np.interp(came_in, self.past[0], self.past[2])
        low = LOW + (LOW_WOUND - LOW) * r
        value = (low + (1 - low) * crest) * (0.75 + 0.25 * loud)
        left = float(np.clip(1 - (now - self.pulse_t) / (0.8 * self.period), 0, 1))
        value *= (1 - self.full + self.pulse * left) * inside * self.playing
        value *= 1 - DIMMED * r  # room for the drop to be the brighter
        # the crests whiten as the build winds up
        return hsv_to_rgb_vect(hue % 1.0, 1 - 0.6 * r**2 * crest, np.clip(value, 0, 1))
