"""Stand-ins and measures shared by the Drop Pulse tests: the effect itself and
its build-up (tests/test_drop_build.py)."""

from collections.abc import Callable
from types import SimpleNamespace
from typing import cast

import numpy as np
import pytest

from ledfx.effects.audio import (
    SECTION_BREAKDOWN,
    SECTION_DROP,
    AudioAnalysisSource,
    SongSection,
)
from ledfx.effects.drop_pulse import DropPulse


def flat_melbank(level: float) -> Callable[[bool, int], np.ndarray]:
    """A flat melbank at level, as Effect.melbank(filtered, size) returns it."""

    def melbank(filtered: bool, size: int) -> np.ndarray:
        return np.full(size, level)

    return melbank


def banded_melbank(bands: np.ndarray) -> Callable[[bool, int], np.ndarray]:
    """The melbank as these bands, low to high."""

    def melbank(filtered: bool, size: int) -> np.ndarray:
        return bands

    return melbank


def no_bass(filtered: bool, size: int) -> np.ndarray:
    """Music with an empty low end."""
    return np.r_[np.zeros(4), np.full(size - 4, 0.1)]


class Clock:
    """The engine's clock (timeit.default_timer): when each audio block comes
    (AudioAnalysisSource.block_time) and each frame is drawn (Effect.now).
    Moves only when told to."""

    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


def make_effect(
    monkeypatch: pytest.MonkeyPatch, n: int = 64, rows: int = 1, **settings: object
) -> SimpleNamespace:
    """The state DropPulse reads and writes, without a LedFx core."""
    clock = Clock()
    effect = SimpleNamespace(
        clock=clock,
        now=clock.t,
        pixel_count=n,
        _virtual=SimpleNamespace(rows=rows),
        pixels=np.zeros((n, 3)),
        config=DropPulse.Config.model_validate(settings),
        melbank=flat_melbank(0.05),
    )
    DropPulse.on_activate(cast(DropPulse, effect), n)
    return effect


def make_data(
    section: SongSection | None,
    beat: bool = False,
    kick: bool | None = None,
    snare: bool | None = None,
) -> SimpleNamespace:
    """What DropPulse reads from AudioAnalysisSource; the drum triggers only
    when given, as on a LedFx that has them."""
    data = SimpleNamespace(sections=lambda: section, bpm_beat_now=lambda: beat)
    if kick is not None:
        data.kick_filtered_now = lambda: kick
    if snare is not None:
        data.snare_now = lambda: snare
        data.hat_now = lambda: False
    return data


def hear(effect: SimpleNamespace, data: SimpleNamespace) -> None:
    """An audio block comes now, by the effect's clock."""
    data.block_time = lambda: effect.clock.t
    DropPulse.audio_data_updated(
        cast(DropPulse, effect), cast(AudioAnalysisSource, data)
    )


def draw(effect: SimpleNamespace) -> None:
    """A frame now, timed as Effect._render times it: Effect.now first."""
    effect.now = effect.clock.t
    DropPulse.render(cast(DropPulse, effect))


def run(effect: SimpleNamespace, data: SimpleNamespace, blocks: int = 1) -> np.ndarray:
    for _ in range(blocks):
        effect.clock.t += 1 / 60
        hear(effect, data)
        draw(effect)
    return effect.pixels


BREAKDOWN = SongSection(SECTION_BREAKDOWN, 0.2, 0.0, False)
RISING = SongSection(SECTION_BREAKDOWN, 0.2, 0.7, False)
DROP = SongSection(SECTION_DROP, 0.8, 0.0, False)


def count_hits(effect: SimpleNamespace, data: SimpleNamespace, blocks: int) -> int:
    """How many shockwaves start in this many blocks."""
    started = set()
    before = effect.hit_t
    for _ in range(blocks):
        run(effect, data)
        started.add(effect.hit_t)
    return len(started - {before})


# ms from one frame to the next, as ledfx-rig logged LedFx sending them for a
# 60 fps strip while the computer was busy with other work
REAL_GAPS_MS = """
10 11 15 9 15 14 8 18 16 11 9 15 7 12 13 10 14 19 6 18 5 11 13 18 7 20 6 12 12 9
16 20 8 9 12 10 31 14 7 11 12 12 10 11 11 15 17 13 9 13 12 14 11 10 12 11 12 11 11
12 10 12 12 12 18 7 13 23 3 27 0 12 19 11 26 5 10 14 18 12 12 14 12 15 29 11 11 12
10 14 9 14 11 14 7 13 12 15 13 11 11 14 16 15 13 13 18 7 53 0 14 0 6 11 12 13 10
10 16 32 0 9 19 10 15 13 11 14 9 15 12 7 12 11 11 12 15 8 15 11 12 11 14 9 11 12
12 11 12 11 11 12 15 11 11 11 12 11 13 13 12 16 10 16 12 11 14 11 9 11 11 12 11 12
12 11 11 11 14 9 12 11 11 11 11 11 12 11 11 11 12 11 31 19 23 11 11 13 12 17 7 17
11 13 11 13 13 8 16 7 13 15 7 11 13 11 14 9 11 11 11 11 12 13 11 12 10 11 11 11 12
10 11 13 11 11 15 7 12 28
"""


def uneven_times(
    rng: np.random.Generator, n: int, late: float = 0.0, lost: float = 0.0
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """n frames as a real run paces them: when each is drawn; when it reaches the
    LEDs, up to late seconds after; and which of them do, the rest being lost."""
    gaps = np.roll(np.array(REAL_GAPS_MS.split(), float) / 1000, rng.integers(200))
    drawn = np.cumsum(np.resize(gaps, n))
    shown = np.maximum.accumulate(drawn + rng.uniform(0, late, n))
    return drawn, shown, rng.random(n) >= lost


def play(
    effect: SimpleNamespace,
    blocks: int,
    data: Callable[[int], SimpleNamespace],
    fps: int = 60,
    times: np.ndarray | None = None,
) -> list[np.ndarray]:
    """The frames drawn at times (seconds from now), or evenly at fps, while
    blocks of audio, 60 a second, come in: data(i) is what the effect hears of
    block i."""
    frames = []
    start, drawn = effect.clock.t, 0
    at = np.arange(blocks * fps // 60 + 1) / fps if times is None else times
    for i in range(blocks):
        effect.clock.t = start + i / 60
        hear(effect, data(i))
        while drawn < len(at) and at[drawn] < (i + 1) / 60:
            effect.clock.t = max(start + i / 60, start + at[drawn])
            draw(effect)
            frames.append(effect.pixels.copy())
            drawn += 1
    effect.clock.t = start + blocks / 60
    return frames
