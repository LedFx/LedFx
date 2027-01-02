"""Which button or fader somebody uses, among all that programs and desks send."""

import math
import time
from collections.abc import Callable
from unittest.mock import MagicMock

import pytest

from ledfx.controls.finding import ControlFinder, LooksLike, Universe, Used
from ledfx.controls.mappings import ControlKey, DmxKey, OscKey
from ledfx.controls.moves import CHANNELS, Moves
from tests.test_utilities.fake_loop import FakeLoop

NEVER = float("inf")
TICK = 1 / 40  # a desk sends that often


class Desk:
    """One universe, all channels at 0. LedFx hears it all the time, and looks for a fader
    from look on."""

    def __init__(self) -> None:
        self.loop = FakeLoop()
        self.told: list[Used | None] = []
        self.set_up: set[ControlKey] = set()
        self.finder: ControlFinder | None = None
        self.values = bytearray(CHANNELS)
        self.moves = Moves(bytes(self.values), self.loop.time())

    def look(self) -> None:
        finder_loop: MagicMock = self.loop  # type: ignore[assignment]
        self.finder = ControlFinder(
            finder_loop, self.told.append, self.set_up.__contains__
        )

    def set(self, **channels: int) -> None:
        """Some channels at once, as c5=255."""
        for name, value in channels.items():
            self.values[int(name.removeprefix("c")) - 1] = value
        went_far = self.moves.add(bytes(self.values), self.loop.time())
        if self.finder is not None:
            universe = Universe("artnet", 0, self.moves)
            self.finder.desk_sent("desk", universe, went_far=went_far)

    def slide(self, channel: int, *, to: int, seconds: float) -> None:
        begin = self.values[channel - 1]
        steps = max(1, round(seconds / TICK))
        for step in range(1, steps + 1):
            self.loop.advance(TICK)
            self.set(**{f"c{channel}": begin + (to - begin) * step // steps})

    def run(
        self,
        program: Callable[[float], dict[str, int]],
        seconds: float,
        hand: Callable[[float], int] | None = None,
    ) -> None:
        """A program goes on for so long. hand: where somebody has channel 40 meanwhile."""
        for _ in range(round(seconds / TICK)):
            now = self.loop.time() - 1000
            channels = program(now)
            if hand is not None:
                channels["c40"] = hand(now)
            self.set(**channels)
            self.loop.advance(TICK)

    def found(self) -> tuple[ControlKey, LooksLike] | None:
        last = self.told[-1] if self.told else None
        return None if last is None else (last.key, last.looks_like)


@pytest.fixture
def desk() -> Desk:
    """LedFx has heard it for a while, nothing moved, and it looks for a fader now."""
    desk = Desk()
    desk.loop.advance(30)
    desk.look()
    return desk


# What runs on a desk, by what each sends after so many seconds.


def nothing(now: float) -> dict[str, int]:
    return {}


def chase(now: float) -> dict[str, int]:
    """Four lamps, one after the other."""
    return {f"c{lamp + 1}": 255 * (int(now * 2) % 4 == lamp) for lamp in range(4)}


def chase_with_gaps(now: float) -> dict[str, int]:
    """Dark for a while after each lamp."""
    return {name: value * (now * 2 % 1 < 0.6) for name, value in chase(now).items()}


def rainbow(now: float) -> dict[str, int]:
    """Two RGB lamps. Each color rests at 0 and at 255 for a while."""
    return {
        f"c{3 * lamp + color + 1}": round(
            min(1, max(0, 1.5 * math.cos(now + lamp / 2 + color * 2) + 0.5)) * 255
        )
        for lamp in range(2)
        for color in range(3)
    }


def lamps_that_start_one_by_one(now: float) -> dict[str, int]:
    return {f"c{n + 1}": 255 * ((now - 0.08 * n) % 4 > 2) for n in range(5)}


def blinking_lamp(now: float) -> dict[str, int]:
    return {"c1": 255 * (now % 3 < 1)}


def moving_light(now: float) -> dict[str, int]:
    """It goes up and down with 16 bits, and waits between."""
    half, at = divmod(now, 3)
    way = min(1, at / 1.2)
    place = round(65535 * (way if half % 2 else 1 - way))
    return {"c1": place >> 8, "c2": place & 0xFF}


def one_rgb_lamp(now: float) -> dict[str, int]:
    return {name: value for name, value in rainbow(now).items() if name < "c4"}


PROGRAMS = [
    one_rgb_lamp,
    chase,
    chase_with_gaps,
    rainbow,
    lamps_that_start_one_by_one,
    blinking_lamp,
    moving_light,
]


@pytest.mark.parametrize("program", PROGRAMS)
@pytest.mark.parametrize("waits", [1.5, 5, 10])
def test_a_fader_beside_a_program(
    program: Callable[[float], dict[str, int]], waits: float
) -> None:
    """It ran before somebody looked for the fader, and isn't found itself, but for a
    lamp that moves all alone: that could be a hand."""
    desk = Desk()
    desk.run(program, 45)
    desk.look()
    desk.run(program, waits)
    if program not in (blinking_lamp, moving_light):
        assert set(desk.told) <= {None}
    began = desk.loop.time() - 1000
    desk.run(program, 2, hand=lambda now: min(200, round(150 * (now - began))))
    assert desk.found() == (DmxKey(0, 40), "fader")
    assert desk.told[-1] is not None
    assert desk.told[-1].value == 200


@pytest.mark.parametrize("program", PROGRAMS)
def test_a_fader_that_somebody_tried_before(
    program: Callable[[float], dict[str, int]],
) -> None:
    desk = Desk()
    desk.run(program, 30)
    for to in (200, 0):  # and back
        desk.run(program, 0.5, hand=lambda _, to=to: to)
        desk.run(program, 3)
    desk.run(program, 7)
    desk.look()
    desk.run(program, 2)
    desk.run(program, 2, hand=lambda _: 200)
    assert desk.found() == (DmxKey(0, 40), "button")


@pytest.mark.parametrize("times", range(1, 13))
@pytest.mark.parametrize("pause", [2.5, 6, 9])
@pytest.mark.parametrize("program", [nothing, chase, chase_with_gaps])
def test_a_fader_that_somebody_tried_many_times(
    program: Callable[[float], dict[str, int]], pause: float, times: int
) -> None:
    """That is what people do first, and who isn't found goes on with it."""
    desk = Desk()
    desk.run(program, 60)
    for n in range(times):
        desk.run(program, 0.5, hand=lambda _, n=n: 200 * (n % 2 == 0))
        desk.run(program, pause + n % 3 / 2)
    desk.look()
    desk.run(program, 2)
    to = 200 * (times % 2 == 0)
    desk.run(program, 2, hand=lambda _: to)
    assert desk.found() == (DmxKey(0, 40), "button")


def test_it_says_when_it_cannot_tell() -> None:
    """Nobody has to wait for what doesn't come."""
    desk = Desk()
    desk.run(chase, 30)
    desk.look()
    desk.run(chase, 3)
    assert desk.told == [None]


def test_it_waits_until_it_knows_the_desk() -> None:
    """The first lamp of a chase moves alone."""
    desk = Desk()
    desk.look()
    desk.run(chase, 3.5)
    assert desk.told == []
    desk.run(chase, 3)
    assert desk.found() is None


def test_a_fader_right_after_the_desk_begins() -> None:
    desk = Desk()
    desk.look()
    desk.slide(5, to=255, seconds=1)
    desk.loop.advance(5)
    assert desk.found() == (DmxKey(0, 5), "fader")


def test_a_slow_fade_is_no_hand(desk: Desk) -> None:
    desk.slide(3, to=255, seconds=40)
    assert desk.told == []


def test_a_fader_that_is_moved_in_coarse_steps(desk: Desk) -> None:
    for value in range(20, 201, 20):
        desk.set(c5=value)
        desk.loop.advance(1 / 3)
    assert desk.found() == (DmxKey(0, 5), "fader")


@pytest.mark.parametrize(("begin", "to"), [(0, 200), (255, 100)])
def test_a_fader_is_found_whichever_way_it_goes(
    desk: Desk, begin: int, to: int
) -> None:
    desk.set(c5=begin)
    desk.loop.advance(30)
    desk.told.clear()
    desk.look()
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


def test_one_that_is_moved_later_takes_its_place(desk: Desk) -> None:
    desk.slide(5, to=255, seconds=1)
    assert desk.found() == (DmxKey(0, 5), "fader")
    desk.loop.advance(1)
    desk.slide(6, to=200, seconds=1)
    assert desk.found() == (DmxKey(0, 6), "fader")
    told = len(desk.told)
    desk.set(c5=250)  # of the first one, nothing is told any more
    assert len(desk.told) == told
    desk.set(c6=12)
    assert desk.told[-1] is not None
    assert desk.told[-1].value == 12


def test_another_search_right_after_the_first(desk: Desk) -> None:
    """What somebody moved for the one before doesn't count any more."""
    desk.slide(5, to=255, seconds=1)
    desk.loop.advance(1)
    desk.told.clear()
    desk.look()
    desk.set(c7=255)
    desk.loop.advance(0.5)
    assert desk.found() == (DmxKey(0, 7), "button")


def test_one_that_was_set_up_just_now_is_over(desk: Desk) -> None:
    desk.slide(5, to=255, seconds=1)
    desk.slide(5, to=0, seconds=1)
    desk.set_up.add(DmxKey(0, 5))
    desk.look()
    desk.slide(6, to=200, seconds=1)
    assert desk.found() == (DmxKey(0, 6), "fader")


def test_several_that_move_together_are_none_of_them(desk: Desk) -> None:
    """As with a color of a lamp, or a fade."""
    for step in range(1, 41):
        desk.loop.advance(TICK)
        desk.set(c1=6 * step, c3=4 * step, c5=5 * step)
    assert desk.told
    assert set(desk.told) == {None}
    desk.loop.advance(5)
    desk.slide(3, to=0, seconds=1)
    assert desk.found() == (DmxKey(0, 3), "fader")


@pytest.mark.parametrize("seconds", [0.5, 1, 2])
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
        assert desk.finder is not None
        desk.finder.heard(OscKey("/1"), value, quiet_for=NEVER, source="phone")
    assert desk.found() == (OscKey("/1"), looks_like)


def test_an_osc_message_that_comes_by_itself_is_left_out(desk: Desk) -> None:
    for name, quiet_for in (("/clock", 0.5), ("/go", 2.5), ("/late", NEVER)):
        assert desk.finder is not None
        desk.finder.heard(OscKey(name), None, quiet_for=quiet_for, source="phone")
    assert desk.found() == (OscKey("/go"), "button")


def test_osc_goes_before_a_desk(desk: Desk) -> None:
    """Something that sends OSC is sure, and a channel can be part of a program."""
    desk.slide(5, to=255, seconds=1)
    assert desk.finder is not None
    desk.finder.heard(OscKey("/1"), 1.0, quiet_for=NEVER, source="phone")
    assert desk.found() == (OscKey("/1"), "button")
    desk.loop.advance(2)
    desk.slide(6, to=255, seconds=1)
    assert desk.found() == (OscKey("/1"), "button")


def test_the_last_channel_and_one_of_another_universe(desk: Desk) -> None:
    """Nothing comes after the last one."""
    assert desk.finder is not None
    other = Moves(bytes(CHANNELS), desk.loop.time() - 30)
    desk.set_up.update({DmxKey(0, 512), DmxKey(1, 1)})
    desk.set(c512=255)
    went_far = other.add(b"\xff" + bytes(CHANNELS - 1), desk.loop.time())
    desk.finder.desk_sent("other", Universe("artnet", 1, other), went_far=went_far)
    desk.loop.advance(0.5)
    assert desk.told == [None]


def test_nothing_is_told_after_the_end(desk: Desk) -> None:
    desk.set(c5=255)
    assert desk.finder is not None
    desk.finder.end()
    desk.loop.advance(1)
    assert desk.told == []


def test_all_channels_of_many_universes_at_once(desk: Desk) -> None:
    """Somebody pulls the grand master, or a stranger floods the port."""
    assert desk.finder is not None
    sends = {number: Moves(bytes(CHANNELS), desk.loop.time()) for number in range(64)}
    desk.loop.advance(5)
    for value in (80, 160, 240):
        for number, moves in sends.items():
            went_far = moves.add(bytes([value]) * CHANNELS, desk.loop.time())
            universe = Universe("artnet", number, moves)
            desk.finder.desk_sent(f"desk/{number}", universe, went_far=went_far)
        desk.loop.advance(TICK)
    began = time.perf_counter()
    desk.loop.advance(0.3)
    # About 0.1 s: comparing each with each takes minutes.
    assert time.perf_counter() - began < 2
    assert desk.told == [None]
    for number in sends:
        desk.finder.forget(f"desk/{number}")
    assert desk.finder._universes == {}
