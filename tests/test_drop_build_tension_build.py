"""The tension_build style: what is its own. What every style keeps to is in
tests/test_drop_builds.py."""

from types import SimpleNamespace

import numpy as np
import pytest

from ledfx.effects.audio import (
    SECTION_BREAKDOWN,
    SECTION_BUILDUP,
    SECTION_OTHER,
    SongSection,
)
from tests.drop_pulse_helpers import (
    BREAKDOWN,
    DROP,
    RISING,
    banded_melbank,
    flat_melbank,
    make_data,
    make_effect,
    play,
    run,
)

BUILDUP = SongSection(SECTION_BUILDUP, 0.6, 0.0, False)
LOST = SongSection(SECTION_OTHER, 0.4, 0.0, False)
HIT = SongSection(DROP.section, 0.8, 0.0, True)


def _tension(monkeypatch: pytest.MonkeyPatch, level: float = 0.2) -> SimpleNamespace:
    effect = make_effect(monkeypatch, build_style="tension_build")
    effect.melbank = flat_melbank(level)
    return effect


def _built(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """An effect at a full build, the music steady."""
    effect = _tension(monkeypatch)
    run(effect, make_data(RISING), 600)
    assert effect.style.build == 1.0
    return effect


def _lit(pixels: np.ndarray, over: float = 40) -> np.ndarray:
    return pixels.max(-1) > over


def test_the_blooms_follow_the_music(monkeypatch: pytest.MonkeyPatch) -> None:
    effect = _tension(monkeypatch, 0.3)
    loud = run(effect, make_data(BREAKDOWN), 120).copy()
    effect.melbank = flat_melbank(0.06)
    soft = run(effect, make_data(BREAKDOWN), 60).copy()
    assert 0 < _lit(soft).sum() < _lit(loud).sum()  # narrower
    middle = len(loud) // 2
    assert _lit(loud)[middle] and not _lit(loud)[0]  # out from the middle
    assert loud.min(-1).max() < 40  # colour: white is the drop's
    effect.melbank = flat_melbank(0.0)
    assert run(effect, make_data(BREAKDOWN), 120).max() < 2  # silence is dark


def test_each_bloom_is_its_part_of_the_melbank(monkeypatch: pytest.MonkeyPatch) -> None:
    depths = []
    for third in range(3):
        effect = _tension(monkeypatch)
        run(effect, make_data(BREAKDOWN), 60)  # every part heard
        bands = np.zeros(32)
        bands[np.array_split(np.arange(32), 3)[third]] = 0.3
        effect.melbank = banded_melbank(bands)
        run(effect, make_data(BREAKDOWN), 120)
        depths.append(effect.style.loud / effect.style.peak)
    assert (np.argmax(depths, axis=1) == [0, 1, 2]).all()


def _wall(pixels: np.ndarray) -> int:
    """How far in from the end, in LEDs, its hue reaches: a line may cross it."""
    hues = pixels / np.maximum(pixels.max(-1, keepdims=True), 1e-6)
    same = np.abs(hues - hues[0]).max(-1) < 0.05
    return int(np.flatnonzero(same[: len(same) // 2 + 1]).max()) + 1


def test_the_walls_close_in_from_the_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    effect = _tension(monkeypatch)
    effect.melbank = banded_melbank(np.r_[np.zeros(22), np.full(10, 0.2)])  # teal
    run(effect, make_data(BREAKDOWN), 60)
    walls = []
    for _ in range(4):
        run(effect, make_data(RISING), 150)
        run(effect, make_data(RISING, beat=True))  # a new line starts at the ends
        px = run(effect, make_data(RISING), 20)  # and has run in from there
        walls.append(_wall(px))
        assert _lit(px, 10)[[0, -1]].all()
    assert 0 < walls[0] < walls[1] < min(walls[2:]) and max(walls) < len(px) // 2


def test_a_long_breakdown_builds_part_of_the_way_a_buildup_further(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _tension(monkeypatch)
    run(effect, make_data(BREAKDOWN), 60 * 60)
    calm = effect.style.build
    run(effect, make_data(BUILDUP), 60 * 60)
    buildup = effect.style.build
    run(effect, make_data(RISING), 60 * 10)
    assert 0.3 < calm < 0.5 < buildup < effect.style.build == 1.0


def test_the_gap_is_dark_for_four_beats_at_most(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _built(monkeypatch)
    lit = effect.pixels.mean()
    effect.melbank = flat_melbank(0.03)
    dark = run(effect, make_data(LOST), 30).copy()  # half a second into the gap
    assert dark.mean() < 0.1 * lit and dark.max() > 0  # an ember is left
    assert effect.style.build == 1.0  # though the tracker has lost the build
    run(effect, make_data(RISING), 120)  # past four beats of half a second
    assert effect.pixels.mean() > 5 * dark.mean()


def test_quiet_music_that_is_no_build_stays_lit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _tension(monkeypatch)
    run(effect, make_data(BREAKDOWN), 60 * 60)
    effect.melbank = flat_melbank(0.05)
    px = run(effect, make_data(BREAKDOWN), 30)
    assert effect.style.gap_s == 0.0 and _lit(px, 20).any()


@pytest.mark.parametrize(
    ("section", "beat_blocks", "hits", "late"),  # 150 and 180 bpm
    [(SECTION_BUILDUP, 24, 1, 6), (SECTION_BREAKDOWN, 20, 2, 10)],
)
def test_a_build_without_a_riser_leaves_the_drop_its_kicks(
    monkeypatch: pytest.MonkeyPatch,
    section: int,
    beat_blocks: int,
    hits: int,
    late: int,
) -> None:
    """The walls stop part of the way in, and the blooms between them hear every
    hit. Neither may flash: the drop, late blocks after a beat, and its kicks need
    the second's three. The shared tests build with a riser."""
    effect = _tension(monkeypatch)

    def rising(i: int) -> SimpleNamespace:
        level = 0.6 if i % (beat_blocks // hits) < 4 else 0.15
        bands = np.repeat([level, 0.7 * level, 0.45 * level], [6, 10, 16])
        effect.melbank = banded_melbank(bands)
        low_riser = SongSection(section, 0.6, min(0.1, i / 1200), False)
        return make_data(low_riser, beat=i % beat_blocks == 0, kick=False)

    def dropped(i: int) -> SimpleNamespace:
        effect.melbank = flat_melbank(0.9 if i % beat_blocks < 5 else 0.1)
        on = i % beat_blocks == 0
        return make_data(DROP if i else HIT, beat=on, kick=on)

    play(effect, 1800 // beat_blocks * beat_blocks + late, rising)
    level = np.array(play(effect, 4 * beat_blocks, dropped)).max(-1).mean(1)
    kicks = [level[k * beat_blocks :][:6].max() for k in range(1, 4)]
    assert min(kicks) > 0.7 * max(kicks)


def test_the_next_build_starts_afresh_after_a_drop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _built(monkeypatch)
    run(effect, make_data(HIT))
    run(effect, make_data(DROP), 120)
    assert effect.drop_look and effect.style.build == 0.0
