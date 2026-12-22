"""Drop Pulse's energy_plus build style: what is its own. What every style keeps
to is in tests/test_drop_builds.py."""

from types import SimpleNamespace

import numpy as np
import pytest

from ledfx.effects.audio import SECTION_BREAKDOWN, SongSection
from ledfx.effects.drop_builds.energy_plus import UNRISEN
from tests.drop_pulse_helpers import (
    BREAKDOWN,
    RISING,
    banded_melbank,
    make_data,
    make_effect,
    most_flashes,
    play,
    run,
)
from tests.test_drop_builds import _up_to_a_drop

LOW_RISER = SongSection(SECTION_BREAKDOWN, 0.2, 0.1, False)


def _effect(monkeypatch: pytest.MonkeyPatch, n: int = 256) -> SimpleNamespace:
    effect = make_effect(monkeypatch, n, build_style="energy_plus")
    _music(effect, 0.6, 0.3, 0.15)
    return effect


def _music(effect: SimpleNamespace, lows: float, mids: float, highs: float) -> None:
    """The lows, mids and highs, as Energy splits the 32 bands, at these levels."""
    bands = np.r_[np.full(6, lows), np.full(10, mids), np.full(16, highs)]
    effect.melbank = banded_melbank(bands)


def _bars_reach(px: np.ndarray) -> float:
    """How far the bars reach from the middle, as a share of half the strip; the
    glow around them is dimmer than this."""
    n = len(px)
    lit = np.flatnonzero(px.max(-1) > 100)
    return float(np.abs(lit - (n - 1) / 2).max() / (n / 2)) if len(lit) else 0.0


def _beats(
    effect: SimpleNamespace, section: SongSection | None, beats: int
) -> list[np.ndarray]:
    """beats at 120 bpm."""
    return play(effect, 30 * beats, lambda i: make_data(section, beat=i % 30 == 0))


def test_the_bars_follow_the_music_as_energy_does(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    _music(effect, 0.0, 0.0, 0.0)
    assert run(effect, make_data(None), 30).max() < 1  # silence: dark
    _music(effect, 0.2, 0.1, 0.05)
    quiet = run(effect, make_data(None), 60).copy()
    _music(effect, 0.6, 0.3, 0.15)
    loud = run(effect, make_data(None), 60).copy()
    assert 0 < _bars_reach(quiet) < _bars_reach(loud)  # louder: longer bars
    np.testing.assert_allclose(loud, loud[::-1])  # from the middle, both ways
    _music(effect, 0.0, 0.0, 0.0)
    falling = run(effect, make_data(None), 20)
    assert 0 < _bars_reach(falling) < _bars_reach(loud)  # they fall back slowly


def test_the_bars_move_alike_at_any_frame_rate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drawn = []
    for fps in (60, 120):
        effect = _effect(monkeypatch)
        _music(effect, 0.0, 0.0, 0.0)
        play(effect, 60, lambda i: make_data(None), fps)
        _music(effect, 0.6, 0.3, 0.15)
        drawn.append(play(effect, 30, lambda i: make_data(None), fps)[-1])
    np.testing.assert_allclose(drawn[0], drawn[1], atol=12)


def test_a_climbing_build_tightens_and_warms_the_bars_and_lights_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    calm = run(effect, make_data(None), 60).copy()
    top = run(effect, make_data(RISING), 900)
    assert effect.style.build == pytest.approx(1.0)
    assert 0 < _bars_reach(top) < _bars_reach(calm)
    assert top[0].max() > 10 > calm[0].max()  # a glow out to the ends
    middle = len(top) // 2
    assert calm[middle, 2] > calm[middle, 0]  # calm: blue over red
    assert top[middle, 0] > top[middle, 2]  # hot: red over blue


def test_a_breakdown_without_a_riser_does_not_reach_the_top(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    _beats(effect, LOW_RISER, 80)
    assert effect.build == pytest.approx(1.0)
    assert effect.style.build == pytest.approx(UNRISEN)


def test_the_marks_step_faster_as_the_build_climbs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    steps = []
    for section, warm_up in [(BREAKDOWN, 2), (RISING, 30)]:
        _beats(effect, section, warm_up)
        before = effect.style.mark_i
        _beats(effect, section, 4)
        steps.append(effect.style.mark_i - before)
    assert steps == [4, 16]  # quarter notes, then sixteenths


def test_the_marks_are_small(monkeypatch: pytest.MonkeyPatch) -> None:
    effect = _effect(monkeypatch)
    _music(effect, 0.0, 0.0, 0.0)
    frames = np.array(_beats(effect, RISING, 40)[-300:])
    white = (frames.min(-1) > 100).mean(-1)
    assert 0 < white.max() < 0.1


def test_the_bars_jump_at_most_twice_a_second(monkeypatch: pytest.MonkeyPatch) -> None:
    effect = _effect(monkeypatch)
    jumps = set()
    for i in range(20 * 16):  # sixteen beats at 180 bpm
        run(effect, make_data(RISING, beat=i % 20 == 0))
        jumps.add(effect.style.jump_t)
    assert len(jumps) == 8  # every other beat


@pytest.mark.parametrize(
    ("section", "beat_blocks", "climb"),  # 129, 180 and 90 bpm
    [(LOW_RISER, 28, 80), (RISING, 20, 45), (RISING, 40, 23)],
)
def test_late_in_a_build_nothing_counts_as_a_flash(
    monkeypatch: pytest.MonkeyPatch, section: SongSection, beat_blocks: int, climb: int
) -> None:
    """So the drop and its first kicks have the whole second's flashes to
    themselves. The bars keep moving."""
    effect = _effect(monkeypatch)

    def heard(i: int) -> SimpleNamespace:
        level = 1.0 if i % (beat_blocks // 2) < 4 else 0.2
        _music(effect, 0.9 * level, 0.6 * level, 0.4 * level)
        return make_data(section, beat=i % beat_blocks == 0)

    play(effect, climb * beat_blocks, heard)
    assert effect.style.build >= UNRISEN
    late = np.array(play(effect, 8 * beat_blocks, heard))
    assert most_flashes(late) <= 1  # the first frame, as it is counted from black
    moving = np.abs(np.diff(late.max(-1), axis=0)) > 2.5
    assert moving.mean() > 0.05


def test_a_low_riser_at_171_bpm_leaves_the_drop_its_kicks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With this style, a drop landing here lost a kick until Drop Pulse gave the
    style no flash from half way into a build (RIPE)."""
    _, drop, kicks = _up_to_a_drop(monkeypatch, "energy_plus", 171, 5, 0.1)
    level = drop.max(-1).mean(1)
    peaks = [level[k:][:6].max() for k in kicks[1:4]]
    assert min(peaks) > 0.7 * max(peaks)


def test_between_jumps_a_hit_runs_out_through_the_bars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bars stay as long as they were; the bright part moves outwards."""
    effect = _effect(monkeypatch)
    run(effect, make_data(None, beat=True))
    run(effect, make_data(None), 5)
    _music(effect, 0.0, 0.0, 0.0)
    run(effect, make_data(None), 6)
    _music(effect, 0.5, 0.25, 0.1)
    run(effect, make_data(None), 3)
    _music(effect, 0.0, 0.0, 0.0)
    half = slice(len(effect.pixels) // 2, None)
    early = run(effect, make_data(None), 3)[half].max(-1).copy()
    late = run(effect, make_data(None), 6)[half].max(-1).copy()
    hit, ran = (int(np.argmax(x)) for x in (early, late))
    assert ran > hit


def test_the_music_alone_makes_the_bars_jump_without_a_beat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    _music(effect, 0.0, 0.0, 0.0)
    run(effect, make_data(None), 60)
    _music(effect, 0.6, 0.3, 0.15)
    assert _bars_reach(run(effect, make_data(None), 6)) > 0.5


def test_flash_guard_seldom_has_to_dim_the_bars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Music with a hit every eighth note at 128 bpm: what is shown is nearly what
    the style drew."""
    effect = _effect(monkeypatch)
    draw = effect.style.render

    def render(now: float) -> np.ndarray:
        effect.drawn = draw(now)
        return effect.drawn

    monkeypatch.setattr(effect.style, "render", render)
    held = []
    for i in range(28 * 24):
        level = 1.0 if i % 14 < 4 else 0.3
        _music(effect, 0.6 * level, 0.4 * level, 0.2 * level)
        shown = run(effect, make_data(BREAKDOWN, beat=i % 28 == 0))
        drawn = effect.drawn
        held.append(drawn.max(-1).mean() - shown.max(-1).mean() > 0.02 * 255)
    assert np.mean(held) < 0.2
