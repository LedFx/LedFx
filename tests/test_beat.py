"""The frame rates that LedFx draws at, and the beat of the sound (ledfx/beat.py)."""

import math
import random

import pytest

from ledfx.beat import (
    BEATS_A_SECOND,
    FRAME_RATES,
    HALF_BEATS,
    TO_BE_SURE_S,
    Beat,
    frames_drawn,
    half_beats_between_frames,
)


def test_the_rates_are_the_ones_that_half_beats_give() -> None:
    assert FRAME_RATES == (120, 60, 40, 30, 24, 20, 15, 12, 10)
    for half_beats, rate in zip(HALF_BEATS, FRAME_RATES, strict=True):
        assert half_beats * rate == 120
        assert half_beats_between_frames(rate) == half_beats


def test_a_light_gets_the_fastest_rate_up_to_what_it_is_set_to() -> None:
    for at_most in range(1000):
        up_to_it = [rate for rate in FRAME_RATES if rate <= at_most]
        assert at_most < 10 or frames_drawn(at_most) == max(up_to_it)
    assert [frames_drawn(at_most) for at_most in (125, 62, 100, 28.6)] == [
        120,
        60,
        60,
        24,
    ]


def test_a_device_that_takes_fewer_than_the_slowest_rate_gets_no_more() -> None:
    """Some Twinkly lights say 5."""
    assert [frames_drawn(at_most) for at_most in (9, 5, 2, 1)] == [8, 5, 2, 1]
    for at_most in range(1, 10):
        drawn = frames_drawn(at_most)
        assert drawn <= at_most
        assert half_beats_between_frames(drawn) * at_most >= 120


BETWEEN_TWO_S = 1 / BEATS_A_SECOND


def off_by(beat: Beat, due: float) -> float:
    """How long after the best moment that is; below 0 if it is before."""
    assert beat.best_at is not None
    return math.remainder(due - beat.best_at, BETWEEN_TWO_S)


def beat_of(blocks: list[float]) -> Beat:
    beat = Beat()
    for when in blocks:
        beat.block_came(when)
    return beat


def test_the_best_moment_is_soon_after_a_block() -> None:
    beat = beat_of([1000 + number * BETWEEN_TWO_S for number in range(600)])
    for late in (-0.004, 0.0, 0.004):
        due = 1000 + TO_BE_SURE_S + late
        assert off_by(beat, due) == pytest.approx(late, abs=0.0002)


@pytest.mark.parametrize("faster", [0.9995, 1.0005])
def test_the_beat_follows_a_sound_card_with_a_clock_of_its_own(faster: float) -> None:
    blocks = [1000 + number * BETWEEN_TWO_S * faster for number in range(6000)]
    after_it = -off_by(beat_of(blocks), blocks[-1])
    assert 0 < after_it < 0.001


def test_most_blocks_have_come_at_the_best_moment() -> None:
    chance = random.Random(1)
    late = [chance.uniform(0, 0.006) for _ in range(6000)]
    beat = beat_of(
        [1000 + number * BETWEEN_TWO_S + by for number, by in enumerate(late)]
    )
    best = -off_by(beat, 1000.0)
    assert 0.8 < sum(by <= best for by in late) / len(late) < 1


def test_one_late_block_changes_little() -> None:
    blocks = [1000 + number * BETWEEN_TWO_S for number in range(600)]
    before = off_by(beat_of(blocks), 1000.0)
    after = beat_of([*blocks, blocks[-1] + 0.007 + BETWEEN_TWO_S])
    assert off_by(after, 1000.0) == pytest.approx(before, abs=0.001)


def test_there_is_no_best_moment_before_the_first_block_nor_if_they_come_at_any_time() -> (
    None
):
    assert Beat().best_at is None
    chance = random.Random(1)
    beat = beat_of(sorted(1000 + chance.uniform(0, 100) for _ in range(6000)))
    assert beat.best_at is None
