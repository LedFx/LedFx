"""The beat that all lights are drawn on (ledfx/beat.py), fed with the times at which blocks
of sound come, as they were recorded or worked out for each kind of input."""

import math
from collections.abc import Sequence
from itertools import accumulate, cycle, pairwise

import pytest

from ledfx.beat import (
    BEAT_S,
    FRAME_RATES,
    HALF_BEATS,
    Beat,
    frames_drawn,
    half_beats_between_frames,
)

MS = 0.001
SECONDS = 20.0
# By then, the beat has found the sound.
SETTLED = 4.0


def beats(
    blocks: Sequence[float], until: float = SECONDS, late_by: Sequence[float] = (0.0,)
) -> list[tuple[float, int]]:
    """Each beat and each moment halfway to the next: when it was, and its number. The
    waits for LedFx's own end late, by late_by in turn."""
    lateness = cycle(late_by)
    beat = Beat(0.0)
    given: list[tuple[float, int]] = []
    left = [*blocks, math.inf]
    while True:
        now = min(left[0], beat.is_due_at(or_halfway=True) + next(lateness))
        if now >= until:
            return given
        if left[0] <= now:
            del left[0]
            is_one = beat.sound_came(now)
        else:
            is_one = beat.time_passed(now)
        if is_one:
            given.append((now, beat.number))


def whole(given: list[tuple[float, int]]) -> list[float]:
    """When the whole beats were, once they are settled."""
    return [when for when, number in given if number % 2 == 0 and when > SETTLED]


def pauses(times: Sequence[float]) -> list[float]:
    return [after - before for before, after in pairwise(times)]


def even(a_second: float) -> list[float]:
    """Blocks that come evenly, from some moment on."""
    return [0.0071 + number / a_second for number in range(int(SECONDS * a_second))]


def handed_over_every(seconds: float) -> list[float]:
    """60 blocks a second from an input that hands over what it has every so often: a
    block comes with the first one that completes it."""
    return [
        math.ceil(when / seconds - 1e-6) * seconds + number % 2 * 0.0003
        for number, when in enumerate(even(60))
    ]


STEADY = {
    "even": even(60),
    "sendspin": [when + number % 5 * MS for number, when in enumerate(even(60))],
    "a card at 16 kHz": even(16_000 / 266),
}
# What Windows' loopback handed over: the pauses between its blocks, in ms, measured.
LOOPBACK = """
9.6 21.3 20.4 8.6 20.7 19.8 9.6 21.9 19.3 10.7 17.8 22.0 8.6 20.4 20.8
9.1 20.0 20.4 8.7 21.9 18.7 12.2 18.0 20.8 9.1 20.4 20.3 9.6 20.1 20.7
9.7 20.3 18.3 11.5 19.4 18.8 12.2 19.5 19.2 10.1 20.5 19.8 9.1 19.8 19.8
11.7 20.4 18.7 10.3 20.0 20.4 9.6 21.3 18.9 10.2 19.4 21.4 8.3 21.3 19.1
10.2 20.0 20.4 10.4 19.4 19.6 9.6 20.9 19.4 11.6 20.2 19.2 9.1 20.3 19.4
10.0 21.3 19.4 10.3 20.9 18.7 9.7 19.8 19.4 10.6 22.2 17.7 11.2 19.9 19.5
9.9 20.4 20.1 9.6 20.9 19.2 10.6 18.4 21.4 9.6 19.8 20.8 10.1 19.4 19.5
10.6 20.4 19.2 9.1 20.4 20.0 9.7 19.9 21.9 8.8 19.8 21.0 9.2 20.0 21.1
9.1 20.8 18.8 9.6 20.7 20.2 9.6 20.5 19.1 11.2 20.1 18.8 11.3 20.5 18.3
10.6 19.5 20.8 9.6 20.5 19.6 10.2 19.2 19.7 10.3 20.9 19.8 11.7 17.8 19.5
10.5 19.7 20.2 9.6 20.5 19.4 10.8 21.4 18.1 10.2 21.3 19.7 10.3 19.9 20.4
8.2 20.8 19.8 10.2 20.1 21.8 8.6 18.8 20.6 10.3 18.9 20.8 10.5 20.1 20.7
"""


def recorded(pauses_ms: str) -> list[float]:
    """The blocks that came so far apart, again and again."""
    apart = [float(pause) * MS for pause in pauses_ms.split()]
    longer = apart * math.ceil(SECONDS / sum(apart))
    return list(accumulate(longer))


UNEVEN: dict[str, list[float]] = {
    "pulseaudio": handed_over_every(2 / 60),
    "browser": handed_over_every(1024 / 48_000),
    "browser, another rate": even(48_000 / 1024),
    "windows": recorded(LOOPBACK),
    "30 a second": even(30),
    "100 a second": even(100),
    "120 a second": even(120),
    "none": [],
}


@pytest.mark.parametrize("name", STEADY)
def test_steady_sound_gives_the_beat_at_once(name: str) -> None:
    blocks = [when for when in STEADY[name] if when > SETTLED]
    assert whole(beats(STEADY[name])) == blocks


@pytest.mark.parametrize("name", UNEVEN)
def test_other_sound_leaves_the_beat_even(name: str) -> None:
    given = whole(beats(UNEVEN[name]))
    assert len(given) == pytest.approx(60 * (SECONDS - SETTLED), rel=0.01)
    for pause in pauses(given):
        assert pause == pytest.approx(BEAT_S, abs=1.1 * MS)


@pytest.mark.parametrize(
    ("name", "at_most"), [("pulseaudio", 6 * MS), ("windows", 10 * MS)]
)
def test_uneven_sound_comes_just_before_a_beat(name: str, at_most: float) -> None:
    """Not at any moment, or some would wait for nearly a whole one."""
    given = whole(beats(UNEVEN[name]))
    blocks = [when for when in UNEVEN[name] if SETTLED < when < SECONDS - 0.1]
    waits = [min(when for when in given if when >= block) - block for block in blocks]
    in_time = [wait for wait in waits if wait <= at_most]
    assert len(in_time) >= 0.97 * len(waits)


@pytest.mark.parametrize("name", [*STEADY, *UNEVEN])
def test_there_is_a_moment_halfway(name: str) -> None:
    given = [turn for turn in beats((STEADY | UNEVEN)[name]) if turn[0] > SETTLED]
    assert [after[1] - before[1] for before, after in pairwise(given)] == [1] * (
        len(given) - 1
    )
    for pause in pauses([when for when, _ in given]):
        assert BEAT_S / 4 <= pause <= 0.75 * BEAT_S


def gaps(lasting: float) -> list[float]:
    """Nothing for so long, once a second; then all that waited comes at once."""
    blocks: list[float] = []
    for number, when in enumerate(even(60)):
        gap_ends = math.floor(when) + 0.4 + lasting
        late = max(when, gap_ends) if when % 1 >= 0.4 else when
        blocks.append(late + number * 1e-6)
    return blocks


@pytest.mark.parametrize("lasting", [0.02, 0.03, 0.048, 0.08, 0.123, 0.4])
def test_gaps_in_the_sound(lasting: float) -> None:
    """On a busy computer. No pause is longer than a beat and a half, or shorter than
    half a one, and the sound stays in charge."""
    blocks = gaps(lasting)
    given = beats(blocks)
    for pause in pauses(whole(given)):
        assert 0.499 * BEAT_S <= pause <= 1.501 * BEAT_S
    if lasting < 0.13:
        at_once = {when for when, _ in given}
        in_time = [when for when in blocks if when > SETTLED and when % 1 < 0.35]
        assert at_once.issuperset(in_time)


def test_a_flood_of_old_blocks_moves_nothing() -> None:
    """A browser and PulseAudio hand over 5 s of sound at once after a standstill."""
    flood = [5 + number * 0.0003 for number in range(300)]
    given = whole(beats([*(when for when in even(60) if when < 5), *flood], until=7))
    for pause in pauses(given):
        assert 0.499 * BEAT_S <= pause <= 1.501 * BEAT_S


def test_a_change_of_the_input_leaves_no_long_pause() -> None:
    changes = [
        [when for when in even(60) if when < 6],
        [when for when in UNEVEN["browser"] if 6.3 < when < 9],
        [when + 0.0049 for when in even(60) if when > 9.05],
    ]
    given = whole(beats([when for part in changes for when in part]))
    for pause in pauses(given):
        assert 0.499 * BEAT_S <= pause <= 1.501 * BEAT_S


@pytest.mark.parametrize("name", ["none", "windows", "pulseaudio", *STEADY])
@pytest.mark.parametrize("late_by", [(0.5,), (0.0, 1.0, 0.3), (2.0, 0.1), (5.0,)])
def test_waits_that_end_late_do_not_add_up(name: str, late_by: Sequence[float]) -> None:
    """They always do, by a clock tick or while another light is drawn."""
    given = whole(
        beats((STEADY | UNEVEN)[name], late_by=[each * MS for each in late_by])
    )
    assert len(given) == pytest.approx(60 * (SECONDS - SETTLED), abs=2)
    if name in STEADY:
        blocks = [when for when in STEADY[name] if when > SETTLED]
        assert given == blocks


def test_a_few_blocks_beside_the_beat_leave_the_sound_in_charge() -> None:
    """Each fourth one, once it is steady."""
    blocks = [
        when + (6 * MS if when > SETTLED and number % 4 == 0 else 0)
        for number, when in enumerate(even(60))
    ]
    at_once = {when for when, _ in beats(blocks)}
    in_time = [when for number, when in enumerate(blocks) if number % 4 > 1]
    assert at_once.issuperset(when for when in in_time if when > SETTLED)


def test_sound_that_often_comes_beside_the_beat_does_not_lead() -> None:
    """Three of ten blocks do."""
    blocks = [
        when + (6 * MS if number % 10 in (0, 3, 6) else 0)
        for number, when in enumerate(even(60))
    ]
    assert not set(blocks).intersection(whole(beats(blocks)))


def test_after_a_beat_that_came_late_half_a_beat_passes() -> None:
    beat = Beat(0.0)
    assert beat.time_passed(0.01)
    late = 2 * BEAT_S - MS  # the next one is due 1 ms later
    assert beat.time_passed(late)
    assert beat.is_due_at(or_halfway=False) == pytest.approx(late + BEAT_S / 2)


def test_a_block_right_after_a_late_beat_gives_no_second_one() -> None:
    beat = Beat(0.0)
    for block in STEADY["even"]:
        if block > 2:
            break
        while (due := beat.is_due_at(or_halfway=False)) < block:
            beat.time_passed(due)
        assert beat.sound_came(block) or block < 1.5
    # Nobody asked for a while, as all were busy, and then two blocks came late.
    late = block + 0.011
    assert beat.time_passed(late)
    assert not beat.sound_came(late + 0.0005)
    assert not beat.sound_came(late + 0.001)


def test_what_was_missed_is_left_out_but_counted() -> None:
    """The computer slept, or was too busy to ask for an hour."""
    beat = Beat(0.0)
    assert beat.time_passed(0.01)
    assert beat.time_passed(3600.0)
    assert beat.number == pytest.approx(3600 * 120, abs=4)
    assert beat.number % 2 == 0
    assert not beat.time_passed(3600.001)
    assert 3600.001 < beat.is_due_at(or_halfway=False) <= 3600.0 + 1.5 * BEAT_S


@pytest.mark.parametrize("name", ["none", "windows", "browser", "even"])
def test_the_number_keeps_time_on_a_busy_computer(name: str) -> None:
    """Each third wait ends a tenth of a second late."""
    given = beats((STEADY | UNEVEN)[name], late_by=(0.0, 0.0, 0.1))
    when, number = given[-1]
    assert number == pytest.approx(120 * when, abs=6)


@pytest.mark.parametrize("name", ["none", "windows", "browser", "even"])
def test_a_beat_that_always_comes_too_late_keeps_time(name: str) -> None:
    """One light takes longer than a beat, and the thread asks only after each frame. The
    sound finds the beat all the same."""
    blocks, beat, late = (STEADY | UNEVEN)[name], Beat(0.0), 0.021
    for number, when in enumerate(pauses_of := [late * n for n in range(1, 400)]):
        before = pauses_of[number - 1] if number else 0.0
        for block in blocks:
            if before < block <= when:
                beat.sound_came(block)
        beat.time_passed(when)
        assert beat.number == pytest.approx(120 * when, abs=6)


def test_only_who_needs_it_waits_for_the_moment_halfway() -> None:
    beat = Beat(0.0)
    assert beat.time_passed(0.01)
    halfway = beat.is_due_at(or_halfway=True)
    whole_one = beat.is_due_at(or_halfway=False)
    assert halfway < whole_one
    assert beat.time_passed(whole_one)
    assert beat.number % 2 == 0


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
