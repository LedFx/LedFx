"""Dark and slow until a build, then light fills in from both ends."""

import numpy as np
from typing_extensions import override

from ledfx.effects.drop_builds import BuildBlock, BuildStyle

COOL = np.array([[30, 80, 255], [0, 200, 255], [140, 60, 255]], dtype=float)
WHITE = np.array([255.0, 255.0, 255.0])


class Style(BuildStyle):
    @override
    def audio(self, block: BuildBlock) -> None:
        self.block = block

    @override
    def render(self, now: float) -> np.ndarray:
        block = self.block
        colour = COOL[block.beats % len(COOL)]
        since_beat = now - block.last_beat
        # calm: dark, breathing slowly (one breath every four beats), with a small
        # beat pulse: too small to be a flash, which would cost the drop a kick
        breath = 0.5 + 0.5 * np.cos(2 * np.pi * since_beat / (4 * block.beat_period))
        pulse = max(0.0, 1 - since_beat / 0.25) ** 2
        level = (0.03 if block.tense else 0.05) + 0.04 * breath + 0.07 * pulse
        out = np.tile(colour * level, (len(self.idx), 1))
        if block.build > 0:
            # the build: light fills in from both ends (at most 60 % of the
            # strip) and brightens towards the drop, staying dimmer than it. The
            # shimmer and the colours together must not swing enough to be a flash
            fill = np.clip((self.idx - (1 - 0.6 * block.build)) / 0.1, 0, 1)
            shimmer = 0.85 + 0.08 * np.cos(self.idx * 18 - now * 6)
            bright = fill * shimmer * (0.06 + 0.34 * block.build)
            light = colour * 0.5 + WHITE * 0.5
            out = np.maximum(out, bright[:, None] * light)
        return out
