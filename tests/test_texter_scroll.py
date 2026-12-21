"""Texter's Side Scroll: which way the text moves, and how its words stand."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualIdStr
from ledfx.effects.texter2d import Texter2d
from ledfx.effects.utils.words import reads_right_to_left
from ledfx.events import EffectCycleCompleteEvent
from tests.test_utilities.virtuals_core import cfg, running_core

MATRIX = VirtualIdStr("matrix")
LEFT_TO_RIGHT = {"scroll_direction": "Left to Right"}


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def _texter(ledfx: MagicMock, **config: object) -> Texter2d:
    virtual = ledfx.virtuals.set_effect(MATRIX, "texter2d", cfg(config))
    texter = virtual.active_effect
    assert isinstance(texter, Texter2d)
    texter._render()  # the first frame lays the text out
    texter.side_scroll_init()
    return texter


def _positions(texter: Texter2d) -> dict[str, float]:
    return {word.text: word.pose.x for word in texter.sentence.wordblocks}


def _cycles(ledfx: MagicMock) -> int:
    fired = [call.args[0] for call in ledfx.events.fire_event.call_args_list]
    return sum(isinstance(event, EffectCycleCompleteEvent) for event in fired)


def test_text_moves_left_unless_asked_otherwise(ledfx: MagicMock) -> None:
    texter = _texter(ledfx, text="one two")
    start = _positions(texter)
    assert 1 < start["one"] < start["two"]  # off the right edge

    texter.sentence.update(0.1)

    assert _positions(texter)["one"] < start["one"]


@pytest.mark.parametrize("sound_reactive", [False, True])
def test_text_can_move_right(ledfx: MagicMock, sound_reactive: bool) -> None:
    texter = _texter(ledfx, text="one two", option_1=sound_reactive, **LEFT_TO_RIGHT)
    start = _positions(texter)
    assert start["one"] < start["two"] < -1  # off the left edge

    texter.lows_impulse = 0.5
    texter.side_scroll_func()
    texter.sentence.update(0.1)

    assert _positions(texter)["two"] > start["two"]


@pytest.mark.parametrize("config", [{}, LEFT_TO_RIGHT])
def test_the_bass_speeds_the_text_up_with_option_1(
    ledfx: MagicMock, config: dict[str, object]
) -> None:
    def moved(bass: float) -> float:
        texter = _texter(ledfx, text="one", option_1=True, **config)
        start = _positions(texter)["one"]
        texter.lows_impulse = bass
        texter.side_scroll_func()
        texter.sentence.update(0.1)
        return _positions(texter)["one"] - start

    assert moved(0.5) == pytest.approx(1.5 * moved(0))


@pytest.mark.parametrize("config", [{}, LEFT_TO_RIGHT])
def test_a_cycle_ends_once_all_text_has_left(
    ledfx: MagicMock, config: dict[str, object]
) -> None:
    """A text shown once, such as a track's title, waits for this event."""
    texter = _texter(ledfx, text="one two", **config)
    start = _positions(texter)
    ledfx.events.fire_event.reset_mock()

    for _ in range(10_000):
        visible = any(
            abs(word.pose.x) - word.w_width / 2 < 1
            for word in texter.sentence.wordblocks
        )
        texter.side_scroll_func()
        if _cycles(ledfx):
            break
        texter.sentence.update(0.01)

    assert _cycles(ledfx) == 1
    assert not visible
    assert _positions(texter) == start  # ready to scroll through again


@pytest.mark.parametrize("speed", [0, 1])
def test_hebrew_words_stand_from_right_to_left_when_moving_right(
    ledfx: MagicMock, speed: int
) -> None:
    texter = _texter(ledfx, text="שלום עולם", speed_option_1=speed, **LEFT_TO_RIGHT)
    positions = _positions(texter)
    assert positions["שלום"] > positions["עולם"]


@pytest.mark.parametrize("speed", [0, 1])
def test_right_to_left_keeps_the_words_in_their_old_order(
    ledfx: MagicMock, speed: int
) -> None:
    """The fonts have no Hebrew letters: the title is all there is to read."""
    texter = _texter(ledfx, text="שלום - Live in Paris", speed_option_1=speed)
    positions = _positions(texter)
    in_order = ["שלום", "-", "Live", "in", "Paris"]
    assert sorted(positions, key=positions.__getitem__) == in_order


@pytest.mark.parametrize("config", [{}, LEFT_TO_RIGHT])
def test_text_without_speed_is_centered(
    ledfx: MagicMock, config: dict[str, object]
) -> None:
    texter = _texter(ledfx, text="one two", speed_option_1=0, **config)
    first, last = texter.sentence.wordblocks
    left_edge = first.pose.x - first.w_width / 2
    right_edge = last.pose.x + last.w_width / 2
    assert left_edge == pytest.approx(-right_edge)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Hello", False),
        ("Hello שלום", False),
        ("שלום Hello", True),
        ("مرحبا", True),
        ('"2024: שלום"', True),
        ("123 !", False),
        ("", False),
    ],
)
def test_the_first_letter_decides_the_reading_direction(
    text: str, expected: bool
) -> None:
    assert reads_right_to_left(text) is expected
