"""Drop Pulse draws one half of the light, in single precision, and works out only the
LEDs that something shines on. It shows what its formulas give for every LED in double
precision."""

from types import SimpleNamespace

import numpy as np
import pytest

from ledfx.effects import drop_build as build
from ledfx.effects import drop_pulse as pulse
from tests.drop_pulse_helpers import (
    BREAKDOWN,
    DROP,
    RISING,
    banded_melbank,
    draw,
    hear,
    make_data,
    make_effect,
)


class PlainFormulas:
    """The frames of a Drop Pulse, from its state, LED by LED."""

    def __init__(self, leds: int) -> None:
        middle = (leds - 1) / 2
        self.idx = np.abs(np.arange(leds) - middle) / (leds / 2)
        self.near = np.maximum(self.idx - 1 / leds, 0)
        self.bars = np.zeros((leds, 3))
        self.drawn = 0.0

    def frame(self, effect: SimpleNamespace) -> np.ndarray:
        now = effect.now - effect.t0
        look = self.drop_look if effect.drop_look else self.build_up
        out = look(effect, now)
        age = (now - effect.hit_t) / effect.config.drop_hit_s
        if 0 <= age < 1:
            ahead = np.clip((self.idx - age * 1.2) / 0.15 + 1, 0, 1)
            white = np.maximum(ahead * (1 - age * 0.5), (1 - age) ** 2)
            out = np.maximum(out, white[:, None] * 255)
        return np.clip(out, 0, 255)

    def drop_look(self, effect: SimpleNamespace, now: float) -> np.ndarray:
        hot = pulse.HOT[effect.color_i % len(pulse.HOT)]
        level = 0.7 + 0.3 * effect.energy
        bar = np.clip((0.45 * effect.bass - self.near) / 0.1, 0, 1) * effect.bass
        out = np.maximum(hot * 0.03, bar[:, None] * hot * level)
        for start, color in effect.rings:
            since = max(0.0, now - start)
            age = min(1.0, since / pulse.RING_S)
            ring = np.clip(1 - np.abs(self.idx - age) / 0.18, 0, 1) * (1 - age) ** 1.5
            core = np.clip((0.7 - self.idx) / 0.15, 0, 1)
            core *= max(0.0, 1 - since / pulse.KICK_S)
            glow = np.maximum(ring, core)[:, None] * level
            out = np.maximum(out, glow * pulse.HOT[color % len(pulse.HOT)])
        sparks = np.clip(1 - (now - effect.spark_t) / pulse.SPARK_S, 0, 1)
        return np.maximum(out, sparks[:, None] * 255 * 0.9)

    def build_up(self, effect: SimpleNamespace, now: float) -> np.ndarray:
        up = effect.build_up
        r = up.build
        colors = build.bar_colors(r)
        frames = 60 * np.clip(now - self.drawn, 0, 0.1)
        self.drawn = now
        steady = np.clip(
            (r - build.STEADY[0]) / (build.STEADY[1] - build.STEADY[0]), 0, 1
        )
        reach = up.reach + steady * (up.slow - up.reach)
        reach *= (1 - build.NARROW * r) * (1 - build.NARROW * steady)
        capped = build.STEADY_REACH * np.tanh(reach / build.STEADY_REACH)
        reach += steady * (capped - reach)
        bars = np.zeros_like(self.bars)
        for band in np.argsort(-reach, kind="stable"):
            within = np.clip((reach[band] - self.near) / build.BAR_EDGE, 0, 1)
            bars += within[:, None] * (colors[band] - bars)
        bars *= build.CALM_LEVEL + (build.TOP_LEVEL - build.CALM_LEVEL) * r
        rises = bars > self.bars
        keep = np.where(rises, 1 - build.BAR_RISE, 1 - build.BAR_DECAY) ** frames
        self.bars = bars + keep * (self.bars - bars)

        lit = max(np.mean(self.bars.max(axis=1) > 25), 1e-3)
        area = build.RIPPLE_AREA + steady * (build.TIGHT_AREA - build.RIPPLE_AREA)
        depth = build.RIPPLE_DEPTH * min(1.0, (area / lit) ** 2)
        lag = (1 - steady) / build.RIPPLE_SPEED + steady / build.TIGHT_SPEED
        hit = np.interp(now - self.idx * lag, up.hits_t, up.hits)
        rippled = self.bars * (1 - depth * (1 - hit))[:, None]

        flare = max(0.0, 1 - (now - up.jump_t) / build.FLARE_S) ** 2
        white = (1 - steady) * (0.15 + 0.35 * r) + steady * build.STEADY_WHITE
        peak = rippled.max(axis=1, keepdims=True)
        out = rippled + flare * white * (peak - rippled)
        out = np.maximum(out, r * (build.GLOW + build.FLARE * flare) * colors[0])
        step = (up.mark_i % build.MARK_STEPS + 0.5) / build.MARK_STEPS
        place = 1 - (1 - build.MARK_END) * step
        mark = np.abs(self.idx - place) < build.MARK_WIDTH / 2
        fade = max(0.0, 1 - (now - up.mark_t) / build.MARK_S) * min(1.0, 3 * r)
        return np.maximum(out, (mark * fade * up.mark_level)[:, None] * 255)


@pytest.mark.parametrize("leds", [1, 2, 3, 4, 7, 100, 101, 1000, 16384])
def test_it_shows_what_its_formulas_give(
    monkeypatch: pytest.MonkeyPatch, leds: int
) -> None:
    rng = np.random.default_rng(leds)
    effect = make_effect(monkeypatch, leds)
    plain = PlainFormulas(leds)
    looks = set()
    # A build, its drop, a break, and a drop again: 8 seconds.
    for section in (BREAKDOWN, RISING, DROP, BREAKDOWN, RISING, DROP):
        loud = rng.uniform(0.05, 0.6)
        for block in range(80):
            effect.clock.t += 1 / 60
            effect.melbank = banded_melbank(np.abs(rng.normal(loud, loud / 3, 32)))
            beat = block % 27 == 0
            hear(effect, make_data(section, beat, kick=beat, snare=block % 20 == 0))
            effect.clock.t += rng.uniform(0, 1 / 60)

            draw(effect)

            wanted = plain.frame(effect)
            np.testing.assert_allclose(effect.pixels, wanted, atol=0.01)
            looks.add(effect.drop_look)
    assert looks == {False, True}
