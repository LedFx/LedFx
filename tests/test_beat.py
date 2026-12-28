"""The frame rates that LedFx draws at (ledfx/beat.py)."""

from ledfx.beat import (
    FRAME_RATES,
    HALF_BEATS,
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
