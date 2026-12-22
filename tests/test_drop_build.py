"""Drop Pulse before a drop: Energy's level bars, building up to it
(ledfx/effects/drop_build.py), and what they leave the drop."""

from types import SimpleNamespace

import numpy as np
import pytest

from ledfx.effects.audio import (
    SECTION_BREAKDOWN,
    SECTION_BUILDUP,
    SECTION_DROP,
    SongSection,
)
from ledfx.effects.drop_build import UNRISEN
from tests.drop_pulse_helpers import (
    BREAKDOWN,
    DROP,
    RISING,
    banded_melbank,
    flat_melbank,
    make_data,
    make_effect,
    most_flashes,
    play,
    run,
)

RISER = SongSection(SECTION_BUILDUP, 0.6, 0.6, False)
HIT = SongSection(SECTION_DROP, 0.9, 0.0, True)
LOW_RISER = SongSection(SECTION_BREAKDOWN, 0.2, 0.1, False)


def _effect(monkeypatch: pytest.MonkeyPatch, n: int = 256) -> SimpleNamespace:
    effect = make_effect(monkeypatch, n)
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
    assert effect.build_up.build == pytest.approx(1.0)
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
    assert effect.build_up.build == pytest.approx(UNRISEN)


def test_the_marks_step_faster_as_the_build_climbs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    steps = []
    for section, warm_up in [(BREAKDOWN, 2), (RISING, 30)]:
        _beats(effect, section, warm_up)
        before = effect.build_up.mark_i
        _beats(effect, section, 4)
        steps.append(effect.build_up.mark_i - before)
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
        jumps.add(effect.build_up.jump_t)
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
    assert effect.build_up.build >= UNRISEN
    late = np.array(play(effect, 8 * beat_blocks, heard))
    assert most_flashes(late) <= 1  # the first frame, as it is counted from black
    moving = np.abs(np.diff(late.max(-1), axis=0)) > 2.5
    assert moving.mean() > 0.05


def test_a_low_riser_at_171_bpm_leaves_the_drop_its_kicks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A drop landing here lost a kick until Drop Pulse gave the build-up no flash
    from half way into a build (RIPE)."""
    _, drop, kicks = _up_to_a_drop(monkeypatch, 171, 5, 0.1)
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
    the bars drew."""
    effect = _effect(monkeypatch)
    draw = effect.build_up.render

    def render(now: float) -> np.ndarray:
        effect.drawn = draw(now)
        return effect.drawn

    monkeypatch.setattr(effect.build_up, "render", render)
    held = []
    for i in range(28 * 24):
        level = 1.0 if i % 14 < 4 else 0.3
        _music(effect, 0.6 * level, 0.4 * level, 0.2 * level)
        shown = run(effect, make_data(BREAKDOWN, beat=i % 28 == 0))
        drawn = effect.drawn
        held.append(drawn.max(-1).mean() - shown.max(-1).mean() > 0.02 * 255)
    assert np.mean(held) < 0.2


@pytest.mark.parametrize(("n", "fps"), [(1, 60), (144, 90)])
def test_a_restless_song_flashes_large_areas_at_most_three_times_a_second(
    monkeypatch: pytest.MonkeyPatch, n: int, fps: int
) -> None:
    """At 200 bpm, the level jumping, a kick and a snare several times a second:
    a build, a drop, a breakdown, a build and a drop."""
    effect = make_effect(monkeypatch, n)
    rng = np.random.default_rng(1)
    calm = SongSection(SECTION_BREAKDOWN, 0.2, 0.0, False)
    parts = [(RISER, 360), (HIT, 1), (DROP, 200), (calm, 300), (RISER, 360), (HIT, 1)]
    song = [section for section, blocks in [*parts, (DROP, 200)] for _ in range(blocks)]

    def heard(i: int) -> SimpleNamespace:
        low = 0.0 if song[i] is calm else float(rng.choice([0.05, 0.9]))
        bands = np.r_[np.full(10, low), rng.uniform(0, 0.8, 22)]
        effect.melbank = banded_melbank(bands)
        beat, kick, snare = i % 18 == 0, i % 9 == 0, i % 5 == 0
        return make_data(song[i], beat=beat, kick=kick, snare=snare)

    drawn = np.array(play(effect, len(song), heard, fps))
    assert drawn.shape[1:] == (n, 3) and np.isfinite(drawn).all()
    assert drawn.min() >= 0 and drawn.max() <= 255
    assert 1 <= most_flashes(drawn, fps) <= 3


def _up_to_a_drop(
    monkeypatch: pytest.MonkeyPatch,
    bpm: int,
    late: int = 1,
    riser: float = 0.8,
) -> tuple[np.ndarray, np.ndarray, list[int]]:
    """A 64-beat build whose riser climbs to riser, and four beats or two seconds
    of the drop that lands late blocks after its last one: the frames of each, 60
    a second, and the drop's kicks, by frame."""
    effect = make_effect(monkeypatch, 256)
    beats = [round(k * 3600 / bpm) for k in range(65)]
    kicks = beats[:5]

    def rising(i: int) -> SimpleNamespace:
        on = any(0 <= i - beat < 4 for beat in beats)
        effect.melbank = flat_melbank(0.6 if on else 0.15)
        section = SongSection(SECTION_BUILDUP, 0.6, min(riser, i / 1800), False)
        return make_data(section, beat=i in beats, kick=False)

    def dropped(i: int) -> SimpleNamespace:
        effect.melbank = flat_melbank(
            0.9 if any(0 <= i - k < 5 for k in kicks) else 0.1
        )
        return make_data(DROP if i else HIT, beat=i in kicks, kick=i in kicks)

    build = play(effect, beats[-1] + late, rising)
    drop = play(effect, max(120, kicks[-1]), dropped)
    return np.array(build), np.array(drop), kicks


def test_the_drop_is_brighter_than_the_build_and_hits_the_whole_strip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    build, drop, _ = _up_to_a_drop(monkeypatch, 128)
    assert (drop[0].min(-1) > 200).all()  # all of it white, a frame after a beat
    # the LED level, two seconds each side: the rig's "drop impact"
    before, after = (x.max(-1).mean() / 255 for x in (build[-120:], drop[:120]))
    assert after > before


# this lost a kick once, to the guard before 3893d6a3
@pytest.mark.parametrize(("bpm", "late", "riser"), [(140, 9, 0.1)])
def test_the_build_leaves_the_drop_all_its_kicks(
    monkeypatch: pytest.MonkeyPatch, bpm: int, late: int, riser: float
) -> None:
    """FlashGuard would hold a kick back if the build-up had just used up its flash,
    wherever in the beat the drop lands and however far the riser got."""
    _, drop, kicks = _up_to_a_drop(monkeypatch, bpm, late, riser)
    level = drop.max(-1).mean(1)
    peaks = [level[k:][:6].max() for k in kicks[1:4]]
    assert min(peaks) > 0.7 * max(peaks)
