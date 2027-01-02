"""How a built effect is slowed down, and drawn better again."""

from ledfx.effect_builder.pace import Pace, PaceKeeper

BUDGET = 0.004


class _Frames:
    """Sixty frames a second, each with the time it took."""

    def __init__(self, pace: Pace = Pace.FULL) -> None:
        self.keeper = PaceKeeper(pace)
        self.now = 100.0

    def draw(
        self,
        seconds: float,
        *taken: float,
        worked: float | None = None,
        by_effects: float = 0.0,
    ) -> Pace:
        """Frames for so many seconds, that take these times in turn. All of it is
        their own work, unless worked says how much is. by_effects comes on top: what
        effects of LedFx take in each."""
        for index in range(round(seconds * 60)):
            self.now += 1 / 60
            took = taken[index % len(taken)]
            own = took if worked is None else worked
            self.keeper.drew(took + by_effects, own, BUDGET, self.now, by_effects)
        return self.keeper.pace


def test_an_effect_within_its_time_is_drawn_in_full() -> None:
    assert _Frames().draw(60, 0.9 * BUDGET) is Pace.FULL


def test_too_slow_is_first_coarser_then_less_often_then_told() -> None:
    frames = _Frames()
    assert frames.draw(0.4, 9 * BUDGET) is Pace.FULL
    assert frames.draw(0.3, 9 * BUDGET) is Pace.HALF_SIZE
    assert not frames.keeper.too_slow
    assert frames.draw(0.6, 9 * BUDGET) is Pace.HALF_RATE
    assert not frames.keeper.too_slow
    assert frames.draw(0.6, 9 * BUDGET) is Pace.HALF_RATE
    assert frames.keeper.too_slow


def test_at_half_the_rate_a_frame_may_take_twice_as_long() -> None:
    frames = _Frames(Pace.HALF_RATE)
    frames.draw(5, 1.9 * BUDGET)
    assert not frames.keeper.too_slow
    assert frames.draw(1, 2.1 * BUDGET) is Pace.HALF_RATE
    assert frames.keeper.too_slow
    frames.draw(1, 1.9 * BUDGET)
    assert not frames.keeper.too_slow


def test_on_a_busy_computer_it_is_slowed_but_not_too_slow() -> None:
    """Too slow ends the work on a draft's light, and the draft can't help it."""
    frames = _Frames()
    assert frames.draw(30, 9 * BUDGET, worked=0.5 * BUDGET) is Pace.HALF_RATE
    assert not frames.keeper.too_slow
    # At half the rate, there is the time of two frames for each.
    frames.draw(1, 9 * BUDGET, worked=1.9 * BUDGET)
    assert not frames.keeper.too_slow
    frames.draw(1, 9 * BUDGET, worked=2.1 * BUDGET)
    assert frames.keeper.too_slow


def test_a_stall_now_and_then_does_not_count() -> None:
    assert _Frames().draw(60, *[0.5 * BUDGET] * 9, 100 * BUDGET) is Pace.FULL


def test_a_few_very_slow_frames_are_enough() -> None:
    """At less than two frames a second."""
    keeper = PaceKeeper()
    for index in range(3):
        assert keeper.pace is Pace.FULL
        keeper.drew(0.6, 0.6, BUDGET, index * 0.6)
    assert keeper.pace is Pace.HALF_SIZE


def test_with_room_for_it_an_effect_is_drawn_better_again() -> None:
    frames = _Frames(Pace.HALF_RATE)
    assert frames.draw(9, 0.1 * BUDGET) is Pace.HALF_RATE
    assert frames.draw(3, 0.1 * BUDGET) is Pace.HALF_SIZE
    assert frames.draw(9, 0.1 * BUDGET) is Pace.HALF_SIZE
    assert frames.draw(3, 0.1 * BUDGET) is Pace.FULL


def test_an_effect_that_would_be_too_slow_in_full_stays_coarse() -> None:
    assert _Frames(Pace.HALF_SIZE).draw(60, 0.2 * BUDGET) is Pace.HALF_SIZE


def _seconds_at(frames: _Frames, pace: Pace, full: float, half: float) -> float:
    """How long it stays at pace, with these times at full and at half size."""
    seconds = 0.0
    while frames.keeper.pace is pace and seconds < 3000:
        frames.draw(0.1, full if pace is Pace.FULL else half)
        seconds += 0.1
    return seconds


def test_half_the_rate_stays_while_every_frame_would_be_too_much() -> None:
    """That is known: a try would tell nothing."""
    frames = _Frames(Pace.HALF_RATE)
    assert _seconds_at(frames, Pace.HALF_RATE, BUDGET, 1.5 * BUDGET) >= 3000


def test_after_a_stall_full_size_is_tried_again_though_it_may_not_fit() -> None:
    """Full size need not take four times as long as half."""
    frames = _Frames()
    assert frames.draw(0.6, 9 * BUDGET) is Pace.HALF_SIZE
    frames.draw(0.5, 0.27 * BUDGET)
    assert 55 < _seconds_at(frames, Pace.HALF_SIZE, 0.8 * BUDGET, 0.27 * BUDGET) < 65
    assert frames.draw(120, 0.8 * BUDGET) is Pace.FULL


def test_each_try_that_fails_makes_the_next_wait_longer() -> None:
    frames = _Frames(Pace.HALF_SIZE)
    waits: list[float] = []
    for _ in range(6):
        waits.append(_seconds_at(frames, Pace.HALF_SIZE, 2 * BUDGET, 0.27 * BUDGET))
        assert _seconds_at(frames, Pace.FULL, 2 * BUDGET, 0.27 * BUDGET) < 1
    assert [round(wait, -1) for wait in waits] == [60, 120, 240, 480, 600, 600]


def test_it_does_not_swing_when_the_room_was_misjudged() -> None:
    """Half size leaves room for four times as much, and full size takes seven."""
    frames = _Frames(Pace.HALF_SIZE)
    waits: list[float] = []
    for _ in range(4):
        waits.append(_seconds_at(frames, Pace.HALF_SIZE, 1.05 * BUDGET, 0.15 * BUDGET))
        _seconds_at(frames, Pace.FULL, 1.05 * BUDGET, 0.15 * BUDGET)
    assert [round(wait, -1) for wait in waits] == [10, 20, 40, 80]


def test_a_try_that_holds_makes_the_waits_short_again() -> None:
    frames = _Frames(Pace.HALF_SIZE)
    for _ in range(3):
        _seconds_at(frames, Pace.HALF_SIZE, 2 * BUDGET, 0.1 * BUDGET)
        _seconds_at(frames, Pace.FULL, 2 * BUDGET, 0.1 * BUDGET)
    _seconds_at(frames, Pace.HALF_SIZE, 0.4 * BUDGET, 0.1 * BUDGET)
    assert frames.draw(20, 0.4 * BUDGET) is Pace.FULL
    assert frames.draw(0.6, 2 * BUDGET) is Pace.HALF_SIZE
    frames.draw(0.5, 0.1 * BUDGET)
    assert 9 < _seconds_at(frames, Pace.HALF_SIZE, 0.4 * BUDGET, 0.1 * BUDGET) < 12


def test_one_busy_moment_starts_the_wait_again() -> None:
    frames = _Frames(Pace.HALF_SIZE)
    frames.draw(8, 0.1 * BUDGET)
    frames.draw(1, 0.9 * BUDGET)
    assert frames.draw(8, 0.1 * BUDGET) is Pace.HALF_SIZE
    assert frames.draw(4, 0.1 * BUDGET) is Pace.FULL


# ---- with effects of LedFx in its layers -------------------------------------


def test_effects_that_take_most_of_the_time_are_drawn_less_often_and_not_coarser() -> (
    None
):
    frames = _Frames()
    for seconds in (0.6, 60):
        pace = frames.draw(seconds, 0.1 * BUDGET, by_effects=9 * BUDGET)
        assert pace is Pace.EVERY_SECOND_FRAME
    assert not frames.keeper.too_slow


def test_layers_that_take_most_of_the_time_are_coarser_first() -> None:
    frames = _Frames()
    assert frames.draw(0.6, 0.9 * BUDGET, by_effects=0.5 * BUDGET) is Pace.HALF_SIZE
    assert frames.draw(0.6, 9 * BUDGET, by_effects=0.5 * BUDGET) is Pace.HALF_RATE


def test_only_the_layers_themselves_can_be_too_slow() -> None:
    frames = _Frames(Pace.HALF_RATE)
    frames.draw(1, 1.9 * BUDGET, by_effects=1.8 * BUDGET)
    assert not frames.keeper.too_slow
    frames.draw(1, 2.1 * BUDGET, by_effects=0.5 * BUDGET)
    assert frames.keeper.too_slow


def test_layers_that_are_too_much_themselves_are_coarser_beside_slow_effects_too() -> (
    None
):
    frames = _Frames()
    for _ in range(3):
        frames.draw(0.6, 12 * BUDGET, by_effects=30 * BUDGET)
    assert frames.keeper.pace is Pace.HALF_RATE
    frames.draw(1, 12 * BUDGET, by_effects=30 * BUDGET)
    assert frames.keeper.too_slow


def test_effects_that_have_time_again_are_drawn_in_every_frame_again() -> None:
    frames = _Frames(Pace.EVERY_SECOND_FRAME)
    assert frames.draw(9, 0, by_effects=0.6 * BUDGET) is Pace.EVERY_SECOND_FRAME
    assert frames.draw(3, 0, by_effects=0.6 * BUDGET) is Pace.FULL


def test_from_half_the_rate_effects_get_their_full_size_back_first() -> None:
    frames = _Frames(Pace.HALF_RATE)
    pace = frames.draw(12, 0.01 * BUDGET, by_effects=1.2 * BUDGET)
    assert pace is Pace.EVERY_SECOND_FRAME
