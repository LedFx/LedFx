"""Which button or fader somebody uses, among all that programs and desks send."""

import time
from collections.abc import Callable
from unittest.mock import MagicMock

import pytest

from ledfx.controls.finding import ControlFinder, LooksLike, Used
from ledfx.controls.mappings import ControlKey, DmxKey, OscKey
from tests.test_utilities.fake_loop import FakeLoop

NEVER = float("inf")
TICK = 1 / 40  # a desk sends that often


class Desk:
    """All channels at 0, and a finder that hears them."""

    def __init__(self) -> None:
        self.loop = FakeLoop()
        self.told: list[Used | None] = []
        finder_loop: MagicMock = self.loop  # type: ignore[assignment]
        self.finder = ControlFinder(finder_loop, self.told.append)
        self.values: dict[int, int] = {}

    def set(self, **channels: int) -> None:
        """Some channels at once, as c5=255."""
        for name, value in channels.items():
            channel = int(name.removeprefix("c"))
            last = self.values.get(channel, 0)
            self.values[channel] = value
            if value != last:
                self.finder.heard(
                    DmxKey(0, channel), value, last=last, quiet_for=0.0, source="desk"
                )

    def slide(self, channel: int, *, to: int, seconds: float) -> None:
        begin = self.values.get(channel, 0)
        steps = max(1, round(seconds / TICK))
        for step in range(1, steps + 1):
            self.loop.advance(TICK)
            self.set(**{f"c{channel}": begin + (to - begin) * step // steps})

    def found(self) -> tuple[ControlKey, LooksLike] | None:
        last = self.told[-1] if self.told else None
        return None if last is None else (last.key, last.looks_like)


@pytest.fixture
def desk() -> Desk:
    """It has been looked at for a while, and nothing moves."""
    desk = Desk()
    desk.loop.advance(1.5)
    return desk


def chase(
    desk: Desk,
    seconds: float,
    step: float = 0.5,
    also: Callable[[], None] | None = None,
) -> None:
    """Four lamps, one after the other, each for so long. also runs all the time."""
    ticks = round(step / TICK)
    for tick in range(round(seconds / TICK)):
        if tick % ticks == 0:
            on = tick // ticks % 4
            desk.set(**{f"c{lamp + 1}": 255 if lamp == on else 0 for lamp in range(4)})
        # A hand doesn't begin at the same moment.
        if also is not None and tick > 3:
            also()
        desk.loop.advance(TICK)


@pytest.mark.parametrize(("begin", "to"), [(0, 200), (255, 100)])
def test_a_fader_is_found_whichever_way_it_goes(
    desk: Desk, begin: int, to: int
) -> None:
    desk.values[5] = begin
    desk.slide(5, to=to, seconds=1)
    assert desk.found() == (DmxKey(0, 5), "fader")
    used = desk.told[-1]
    assert used is not None
    assert used.value == to
    assert (used.lowest, used.highest) == (min(begin, to), max(begin, to))


def test_a_button_is_found(desk: Desk) -> None:
    desk.set(c7=255)
    desk.loop.advance(0.1)
    desk.set(c7=0)
    desk.loop.advance(1)
    assert desk.found() == (DmxKey(0, 7), "button")


def test_a_mixer_that_trembles_is_no_hand(desk: Desk) -> None:
    for value in (1, 0, 2, 0):
        desk.set(c5=value)
        desk.loop.advance(2)
    assert desk.told == []


def test_only_the_one_that_was_found_is_told_of(desk: Desk) -> None:
    desk.slide(5, to=255, seconds=1)
    told = len(desk.told)
    desk.slide(6, to=255, seconds=1)
    assert len(desk.told) == told
    desk.set(c5=12)
    assert desk.told[-1] is not None
    assert desk.told[-1].value == 12


def test_what_moves_already_is_left_out() -> None:
    desk = Desk()
    for to in (255, 0) * 4:  # a slow wave, and then a hand beside it
        desk.slide(3, to=to, seconds=2)
    assert desk.told == []
    desk.loop.advance(0.1)
    desk.set(c9=255)
    desk.loop.advance(0.1)
    desk.slide(3, to=255, seconds=2)
    assert desk.found() == (DmxKey(0, 9), "button")


def test_several_that_move_together_are_none_of_them(desk: Desk) -> None:
    """As with a color of a lamp, or a fade."""
    for step in range(1, 41):
        desk.loop.advance(TICK)
        desk.set(c1=6 * step, c2=4 * step, c3=5 * step)
    assert desk.told
    assert set(desk.told) == {None}
    desk.loop.advance(1)
    desk.slide(2, to=0, seconds=1)
    assert desk.found() == (DmxKey(0, 2), "fader")


@pytest.mark.parametrize("looked_for", [0.0, 0.2, 0.6, 1.5])
@pytest.mark.parametrize("step", [0.1, 0.25, 0.5, 1.5])
def test_a_chase_is_not_found_and_hides_no_fader(
    looked_for: float, step: float
) -> None:
    """Whenever somebody begins to look."""
    desk = Desk()
    desk.values[4] = 255  # its last lamp: it runs already
    desk.loop.advance(looked_for)
    chase(desk, seconds=12, step=step)
    assert desk.found() is None
    if step < 0.2:
        return  # a hand hardly moves between two steps then, and isn't found
    values = iter(range(0, 256, 2))
    chase(desk, seconds=3, step=step, also=lambda: desk.set(c9=next(values)))
    assert desk.found() == (DmxKey(0, 9), "fader")


def test_a_lamp_that_blinks_slowly_beside_a_fader(desk: Desk) -> None:
    desk.values[2] = 255
    for _ in range(4):
        desk.set(c1=255, c2=0)
        desk.loop.advance(1.5)
        desk.set(c1=0, c2=255)
        desk.loop.advance(1.5)
    assert desk.found() is None
    desk.set(c1=255, c2=0)
    desk.loop.advance(0.2)
    desk.slide(9, to=255, seconds=1)
    assert desk.found() == (DmxKey(0, 9), "fader")


@pytest.mark.parametrize("seconds", [0.5, 2, 10])
def test_of_a_fader_with_16_bits_the_first_channel_is_taken(
    desk: Desk, seconds: float
) -> None:
    steps = round(seconds / TICK)
    for step in range(1, steps + 1):
        desk.loop.advance(TICK)
        value = 65535 * step // steps
        desk.set(c5=value >> 8, c6=value & 0xFF)
    assert desk.found() == (DmxKey(0, 5), "fader")


# ---- OSC, which is silent until somebody uses something ----


@pytest.mark.parametrize(
    ("values", "looks_like"),
    [
        ([None], "button"),
        ([1.0], "button"),
        ([1.0, 0.0, 1.0], "button"),
        ([127, 0], "button"),
        ([0.53], "fader"),
        ([64, 65, 66], "fader"),
        ([0.0, 0.25], "fader"),
    ],
)
def test_what_an_osc_message_looks_like(
    desk: Desk, values: list[float | None], looks_like: LooksLike
) -> None:
    for value in values:
        desk.finder.heard(
            OscKey("/1"), value, last=None, quiet_for=NEVER, source="phone"
        )
    assert desk.found() == (OscKey("/1"), looks_like)


def test_an_osc_message_that_comes_by_itself_is_left_out(desk: Desk) -> None:
    for name, quiet_for in (("/clock", 0.5), ("/go", 2.5), ("/late", NEVER)):
        desk.finder.heard(
            OscKey(name), None, last=None, quiet_for=quiet_for, source="phone"
        )
    assert desk.found() == (OscKey("/go"), "button")


def test_nothing_is_told_after_the_end(desk: Desk) -> None:
    desk.set(c5=255)
    desk.finder.end()
    desk.loop.advance(1)
    assert desk.told == []


def test_all_channels_of_many_universes_at_once(desk: Desk) -> None:
    """Somebody pulls the grand master, or a stranger floods the port."""
    places = [
        DmxKey(universe, channel) for universe in range(40) for channel in range(512)
    ]
    for value in (80, 160, 240):
        for key in places:
            desk.finder.heard(
                key,
                value,
                last=value - 80,
                quiet_for=0.0,
                source=f"desk/{key.universe}",
            )
        desk.loop.advance(TICK)
    began = time.perf_counter()
    desk.loop.advance(1)
    assert time.perf_counter() - began < 2  # comparing each with each takes minutes
    assert desk.told == [None]
    for universe in range(40):
        desk.finder.forget(f"desk/{universe}")
    assert desk.finder._channels == {}
