"""What a WLED says of itself, and how many frames went to it."""

import asyncio
import gc
from dataclasses import dataclass, field
from weakref import ref

import pytest

from ledfx.devices import wled_reports
from ledfx.devices.wled import WLEDDevice
from ledfx.devices.wled_reports import WledReport, WledReports
from ledfx.utils import WLED, WLEDNoAnswer
from tests.test_utilities.device_context import device_context

INFO = {
    "ver": "0.15.3",
    "name": "Wall",
    "leds": {"fps": 55, "count": 1024, "rgbw": False},
    "wifi": {"rssi": -61, "signal": 78},
    "brand": "WLED",
}


@dataclass(eq=False)
class Output:
    """What a WLED's frames go out through."""

    frames_on_the_wire: int = 0
    # The real one has it by way of the device's supervisor.
    device: WLEDDevice | None = None


@dataclass
class Wall:
    """A WLED, its answers and the time, all set by the test."""

    device: WLEDDevice
    reports: WledReports
    now: float = 1000.0
    answers: object = field(default_factory=lambda: INFO)
    questions: int = 0
    output: Output | None = field(default_factory=Output)
    answering: asyncio.Event = field(default_factory=asyncio.Event)

    async def after(self, seconds: float) -> WledReport:
        """The latest report, once the question that reading it asks has its
        answer."""
        self.now += seconds
        report = self.reports.latest(self.device)
        await asyncio.sleep(0.01)
        return report


def make_wled() -> WLEDDevice:
    config = {"name": "Wall", "ip_address": "192.0.2.7", "pixel_count": 1024}
    return WLEDDevice(device_context(), WLEDDevice.Config.model_validate(config))


@pytest.fixture
async def wall(monkeypatch: pytest.MonkeyPatch) -> Wall:
    wall = Wall(make_wled(), WledReports(asyncio.get_running_loop()))
    wall.answering.set()

    async def get_info(wled: WLED) -> object:
        assert wled.ip_address == "192.0.2.7"
        wall.questions += 1
        await wall.answering.wait()
        if isinstance(wall.answers, Exception):
            raise wall.answers
        return wall.answers

    def open_output(device: WLEDDevice) -> Output | None:
        return wall.output

    monkeypatch.setattr(WLED, "get_info", get_info)
    monkeypatch.setattr(WLEDDevice, "open_output", property(open_output))
    monkeypatch.setattr(wled_reports, "clock", lambda: wall.now)
    return wall


async def test_nothing_is_known_until_it_answers(wall: Wall) -> None:
    assert await wall.after(0) == WledReport(info=None, sent_fps=None)
    info = (await wall.after(1)).info
    assert info is not None
    assert (info.name, info.ver) == ("Wall", "0.15.3")
    assert (info.leds.fps, info.leds.count) == (55, 1024)
    assert (info.wifi.rssi, info.wifi.signal) == (-61, 78)


async def test_many_readers_ask_once_a_second(wall: Wall) -> None:
    for _ in range(5):
        await wall.after(0.05)
    assert wall.questions == 1
    await wall.after(1)
    assert wall.questions == 2


async def test_a_slow_one_is_not_asked_again_before_it_answers(wall: Wall) -> None:
    wall.answering.clear()
    for _ in range(3):
        await wall.after(1)
    assert wall.questions == 1
    wall.answering.set()
    await asyncio.sleep(0.01)
    await wall.after(1)
    assert wall.questions == 2


@pytest.mark.parametrize(
    "answers",
    [
        WLEDNoAnswer("WLED 192.0.2.7: Failed to connect"),
        "a router's page",
        {"leds": {"fps": "many"}},
        {"leds": None},
    ],
)
async def test_one_that_stops_answering_loses_its_last_values(
    wall: Wall, answers: object
) -> None:
    await wall.after(0)
    wall.answers = answers
    assert (await wall.after(1)).info is not None  # this one asks
    assert (await wall.after(1)).info is None


async def test_an_old_answer_is_not_shown_to_who_comes_later(wall: Wall) -> None:
    await wall.after(0)
    assert (await wall.after(60)).info is None


async def test_the_frames_that_went_out_are_counted(wall: Wall) -> None:
    assert wall.output is not None
    await wall.after(0)
    wall.output.frames_on_the_wire += 90
    assert (await wall.after(1.5)).sent_fps == 60
    # The next reader, at once, gets the same.
    assert (await wall.after(0)).sent_fps == 60
    assert (await wall.after(1)).sent_fps == 0


@pytest.mark.parametrize("output", [None, Output(500)])
async def test_the_count_starts_again_with_another_output(
    wall: Wall, output: Output | None
) -> None:
    await wall.after(0)
    wall.output = output
    assert (await wall.after(1)).sent_fps is None


async def test_a_count_from_long_ago_is_not_used(wall: Wall) -> None:
    assert wall.output is not None
    await wall.after(0)
    wall.output.frames_on_the_wire += 600
    assert (await wall.after(10)).sent_fps is None


async def test_a_removed_wled_does_not_stay_in_memory(wall: Wall) -> None:
    removed = make_wled()
    wall.output = Output(device=removed)
    wall.reports.latest(removed)
    await asyncio.sleep(0.01)
    left = ref(removed)

    wall.output = None
    del removed
    gc.collect()
    assert left() is None
