"""Colour steps: one colour on the whole light, and the next in time with the beat."""

from collections.abc import Iterable
from fractions import Fraction
from itertools import pairwise

import numpy as np
import pytest

from ledfx.effect_builder.drawing import StepsDrawer
from ledfx.effect_builder.frame import Floats, Grid, Moment
from ledfx.effect_builder.node_types import StepsParams

BLACK_TO_WHITE = "linear-gradient(90deg, #000000 0%, #ffffff 100%)"
BULB = Grid(1, 1)
NO_SPECTRUM: Floats = np.zeros(0, np.float32)


def _levels(
    music: Iterable[float | None],
    fps: float,
    grid: Grid = BULB,
    drawer: StepsDrawer | None = None,
    **settings: object,
) -> list[float]:
    """How bright each frame is. music has the beat it is at in each, None where
    nothing is heard. The colours go from black to white, so that each has its own
    brightness."""
    params = StepsParams.model_validate({"gradient": BLACK_TO_WHITE, **settings})
    drawer = drawer or StepsDrawer()
    levels: list[float] = []
    for beat in music:
        bar = None if beat is None else beat % 4 / 4
        moment = Moment(grid, 1 / fps, frozenset(), NO_SPECTRUM, {}, {}, bar=bar)
        color = np.broadcast_to(
            drawer.draw(params, moment, {}).color, (grid.rows, grid.columns, 3)
        )
        assert np.ptp(color) == 0, "the whole light has one colour"
        levels.append(float(color[0, 0, 0]))
    return levels


def _steady(bpm: float, fps: float, seconds: float) -> list[float]:
    # A little after the beat, so that no frame falls right on one.
    return [0.01 + i / fps * bpm / 60 for i in range(round(seconds * fps))]


def _changes(levels: list[float]) -> list[int]:
    """The frames that have another colour than the one before."""
    return [i for i, (one, two) in enumerate(pairwise(levels), 1) if one != two]


@pytest.mark.parametrize("grid", [BULB, Grid(1, 300), Grid(16, 16)])
@pytest.mark.parametrize("fps", [10, 30, 60, 144])
def test_each_beat_brings_the_next_colour(grid: Grid, fps: int) -> None:
    levels = _levels(_steady(120, fps, 2.2), fps, grid, count=4)
    assert list(dict.fromkeys(levels)) == pytest.approx(
        [0.125, 0.375, 0.625, 0.875], abs=2e-3
    )
    assert np.array(_changes(levels)) / fps == pytest.approx(
        [0.5, 1, 1.5, 2], abs=1 / fps
    )
    # After the last colour comes the first.
    assert levels[-1] == levels[0]


@pytest.mark.parametrize("bpm", [60, 120, 170, 175, 190, 240])
@pytest.mark.parametrize("beats", ["1/8", "1/4", "1/2", "1", "2", "4", "16"])
def test_a_colour_stays_for_its_beats(beats: str, bpm: float) -> None:
    stays = Fraction(beats)
    music = _steady(bpm, 60, 20)
    changes = _changes(_levels(music, 60, beats=beats))
    assert [music[frame] // stays for frame in changes] == list(
        range(1, int(music[-1] // stays) + 1)
    )


def test_where_several_steps_fall_into_a_frame_the_newest_shows() -> None:
    # 64 colours a second.
    for fps in (20, 60, 144):
        music = _steady(240, fps, 5)
        levels = _levels(music, fps, beats="1/16", count=24)
        expected = [(int(beat * 16) % 24 + 0.5) / 24 for beat in music]
        assert levels == pytest.approx(expected, abs=2e-3)


@pytest.mark.parametrize("fps", [60, 62, 120])
def test_every_frame_has_a_new_colour_though_sound_comes_less_often(fps: int) -> None:
    """The sound comes in blocks, about 60 a second, and never quite evenly."""
    rng = np.random.default_rng(1)
    blocks = np.arange(0, 6, 1 / 60) + rng.uniform(0, 0.01, 360)
    music = [
        # Four beats a second, as the last block before this frame had it.
        float(blocks[max(0, np.searchsorted(blocks, frame / fps) - 1)] * 4)
        for frame in range(5 * fps)
    ]
    levels = _levels(music, fps, beats="1/16", count=24)
    changes = [frame for frame in _changes(levels) if frame >= fps]
    assert len(changes) >= 0.97 * 4 * min(fps, 64)


def test_a_fade_takes_its_time_at_every_frame_rate() -> None:
    # The second colour comes at 0.5 s.
    for fps in (20, 60, 120):
        levels = _levels(_steady(120, fps, 0.9), fps, count=2, fade_ms=200)
        assert levels[round(0.45 * fps)] == pytest.approx(0.25, abs=2e-3)
        halfway = levels[round(0.55 * fps)]
        assert 0.3 < halfway < 0.74
        assert levels[round(0.75 * fps)] == pytest.approx(0.75, abs=0.02)


def test_a_beat_that_is_taken_back_changes_nothing() -> None:
    """LedFx corrects its count when it was early."""
    levels = _levels([0.9, 1.1, 0.95, 1.05, 1.5, 0.98, 1.2], 60)
    assert _changes(levels) == [1]


def test_without_any_sound_a_colour_stays() -> None:
    levels = _levels([None] * 60, 30)
    assert levels[0] > 0
    assert not _changes(levels)
    # It goes on from there when the music comes back.
    levels = _levels([0.5, 1.5, None, None, 1.6, 2.1], 4)
    assert _changes(levels) == [1, 5]


def test_other_settings_show_at_once() -> None:
    drawer = StepsDrawer()
    [before] = _levels([0.5], 60, drawer=drawer, count=2)
    [fewer] = _levels([0.6], 60, drawer=drawer, count=4)
    [white] = _levels([0.7], 60, drawer=drawer, gradient="#ffffff")
    assert (before, fewer, white) == pytest.approx((0.25, 0.125, 1), abs=2e-3)


def test_another_number_of_beats_goes_on_from_the_same_colour() -> None:
    drawer = StepsDrawer()
    before = _levels([4.5, 5.5, 6.5], 60, drawer=drawer)
    after = _levels([6.6, 6.7], 60, drawer=drawer, beats="4")
    assert set(after) == {before[-1]}
