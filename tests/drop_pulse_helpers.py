"""Stand-ins and measures shared by the Drop Pulse tests: the effect itself and
its build styles (tests/test_drop_build_*.py)."""

from collections.abc import Callable, Sequence
from types import SimpleNamespace
from typing import cast

import numpy as np
import pytest

from ledfx.effects import drop_pulse as drop_pulse_module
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
    """time.monotonic for the effect: moves only when told to."""

    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


def make_effect(
    monkeypatch: pytest.MonkeyPatch, n: int = 64, rows: int = 1, **settings: object
) -> SimpleNamespace:
    """The state DropPulse reads and writes, without a LedFx core."""
    clock = Clock()
    monkeypatch.setattr(drop_pulse_module.time, "monotonic", clock)
    effect = SimpleNamespace(
        clock=clock,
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


def run(effect: SimpleNamespace, data: SimpleNamespace, blocks: int = 1) -> np.ndarray:
    for _ in range(blocks):
        effect.clock.t += 1 / 60
        DropPulse.audio_data_updated(
            cast(DropPulse, effect), cast(AudioAnalysisSource, data)
        )
        DropPulse.render(cast(DropPulse, effect))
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
        DropPulse.audio_data_updated(
            cast(DropPulse, effect), cast(AudioAnalysisSource, data(i))
        )
        while drawn < len(at) and at[drawn] < (i + 1) / 60:
            effect.clock.t = max(start + i / 60, start + at[drawn])
            DropPulse.render(cast(DropPulse, effect))
            frames.append(effect.pixels.copy())
            drawn += 1
    effect.clock.t = start + blocks / 60
    return frames


def _rises(signals: np.ndarray, goes_on: bool) -> np.ndarray:
    """For each column over time: where it is a tenth of full over its last low,
    once until it falls a tenth again. With goes_on, brightening on by another
    tenth before that is the same rise, at its later time."""
    signals = np.round(signals, 6)  # so that a tenth is a tenth
    tenth = 0.1 - 1e-9
    shape = signals.shape[1:]
    up = np.zeros(shape, dtype=bool)
    turn, mark = np.zeros(shape), np.zeros(shape)  # it starts from black
    last = np.zeros(shape, dtype=int)
    rose = np.zeros(signals.shape, dtype=bool)
    for i, now in enumerate(signals):
        rises = ~up & (now - turn >= tenth)
        falls = up & (turn - now >= tenth)
        on = up & (now - mark >= tenth) & goes_on
        if on.any():
            where = np.nonzero(on)
            rose[(last[where], *where)] = False
        rose[i] = rises | on
        last = np.where(rises | on, i, last)
        mark = np.where(rises | on, now, mark)
        up = (up | rises) & ~falls
        further = np.where(up, np.maximum(turn, now), np.minimum(turn, now))
        turn = np.where(rises | falls, now, further)
    return rose


TINY_S = 1e-4  # so that sixty even frames are a second


def _most_in_a_second(at: np.ndarray) -> int:
    return max((int(np.sum((at >= a) & (at < a + 1 - TINY_S))) for a in at), default=0)


def most_flashes(
    frames: Sequence[np.ndarray] | np.ndarray,
    fps: int = 60,
    rows: int = 1,
    times: np.ndarray | None = None,
) -> int:
    """The most large-area flashes in any second of what is sent to the LEDs, at
    times (seconds), or evenly at fps. Counted apart from FlashGuard's own count,
    by luminance and by the brightest channel, two ways: a quarter of the LEDs,
    wherever they are, rising within a twelfth of a second; and the mean of the
    strip, of any solid quarter of it, or of any block a quarter the size of a
    matrix of rows rows, rising. ledfx-rig counts with a copy of this
    (ledfx_rig/flashes.py)."""
    cells = np.asarray(frames).astype(np.uint8).astype(float) / 255.0
    signals = np.stack([cells @ [0.2126, 0.7152, 0.0722], cells.max(-1)], axis=1)
    at = np.arange(len(cells)) / fps if times is None else np.asarray(times, float)
    span = 1 / 12 - TINY_S

    most = 0
    for rose in _rises(signals, False).swapaxes(0, 1):  # frames x LEDs, per signal
        flashes: list[float] = []
        first = np.searchsorted(at, at - span, side="right")
        for i in np.flatnonzero(rose.any(1).cumsum()):
            if flashes and at[i] - flashes[-1] < span:
                continue
            if rose[first[i] : i + 1].any(0).mean() >= 0.25:
                flashes.append(float(at[i]))
        most = max(most, _most_in_a_second(np.array(flashes)))

    zone_rose = _rises(_zone_means(signals, rows), True).reshape(len(signals), -1)
    each = [_most_in_a_second(at[z]) for z in zone_rose.T]
    return max(most, *each)


def _zone_means(signals: np.ndarray, rows: int) -> np.ndarray:
    """The mean of each zone (frames x 2 x zones), by running sums: a song is
    too long to hold every zone's LEDs."""
    n = signals.shape[-1]
    quarter = max(1, round(n / 4))
    sums = np.pad(signals.cumsum(-1), ((0, 0), (0, 0), (1, 0)))
    means = [(sums[..., quarter:] - sums[..., :-quarter]) / quarter, sums[..., -1:] / n]
    if rows > 1:
        grid = signals.reshape(*signals.shape[:2], rows, -1)
        high, wide = (round(x / 2) for x in grid.shape[2:])
        total = np.pad(grid.cumsum(2).cumsum(3), ((0, 0), (0, 0), (1, 0), (1, 0)))
        blocks = total[..., high:, wide:] - total[..., :-high, wide:]
        blocks += total[..., :-high, :-wide] - total[..., high:, :-wide]
        means.append(blocks.reshape(*signals.shape[:2], -1) / (high * wide))
    return np.concatenate(means, axis=-1)
