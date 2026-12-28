"""What a WLED says of itself, and how many frames went to it."""

import asyncio
import gc
from collections.abc import AsyncIterator, Coroutine
from dataclasses import dataclass, field
from weakref import ref

import pytest

from ledfx.devices import wled_reports
from ledfx.devices.wled import WLEDDevice
from ledfx.devices.wled_reports import WledReport, WledReports
from ledfx.utils import WLED, WLEDNoAnswer, WLEDRefused
from tests.test_utilities.device_context import device_context
from tests.test_utilities.stand_in_wled import StandInWled, on_loopback

INFO = {
    "ver": "0.15.3",
    "name": "Wall",
    "leds": {"fps": 55, "count": 1024, "rgbw": False},
    "wifi": {"rssi": -61, "signal": 78},
    "brand": "WLED",
}


SETTINGS = {"wifi": {"sleep": True, "phy": False}, "ap": {"ssid": "WLED-AP"}}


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
    settings: object = field(default_factory=lambda: SETTINGS)
    settings_questions: int = 0
    output: Output | None = field(default_factory=Output)
    answering: asyncio.Event = field(default_factory=asyncio.Event)

    async def each_second(self, seconds: int) -> WledReport:
        """The last report of somebody who watches that long."""
        report = await self.after(0)
        for _ in range(seconds):
            report = await self.after(1)
        return report

    async def after(self, seconds: float) -> WledReport:
        """The latest report, once the question that reading it asks has its
        answer."""
        self.now += seconds
        report = self.reports.latest(self.device)
        await asyncio.sleep(0.01)
        return report


def make_wled(address: str = "192.0.2.7") -> WLEDDevice:
    config = {"name": "Wall", "ip_address": address, "pixel_count": 1024}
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

    async def get_settings(wled: WLED) -> object:
        wall.settings_questions += 1
        if isinstance(wall.settings, Exception):
            raise wall.settings
        return wall.settings

    def open_output(device: WLEDDevice) -> Output | None:
        return wall.output

    monkeypatch.setattr(WLED, "get_info", get_info)
    monkeypatch.setattr(WLED, "get_settings", get_settings)
    monkeypatch.setattr(WLEDDevice, "open_output", property(open_output))
    monkeypatch.setattr(wled_reports, "clock", lambda: wall.now)
    return wall


async def test_nothing_is_known_until_it_answers(wall: Wall) -> None:
    assert await wall.after(0) == WledReport(info=None, sent_fps=None, settings=None)
    assert await wall.after(1) == WledReport(
        info=None, sent_fps=0, settings=None
    )  # this one asks
    info = (await wall.after(1)).info
    assert info is not None
    assert (info.name, info.ver) == ("Wall", "0.15.3")
    assert (info.leds.fps, info.leds.count) == (55, 1024)
    assert (info.wifi.rssi, info.wifi.signal) == (-61, 78)


async def test_a_rate_from_before_the_frames_is_not_theirs(wall: Wall) -> None:
    """As when LedFx's probe asked the WLED while it showed its own effect."""
    wall.device.keep_answer(INFO | {"leds": {"fps": 0, "count": 1024}}, wall.now - 1)
    for seconds in (0, 1):
        info = (await wall.after(seconds)).info
        assert info is not None
        assert (info.leds.fps, info.leds.count, info.wifi.rssi) == (None, 1024, -61)
    info = (await wall.after(1)).info
    assert info is not None
    assert info.leds.fps == 55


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
    await wall.each_second(2)
    wall.answers = answers
    assert (await wall.each_second(9)).info is not None  # the last one asks
    assert (await wall.after(1)).info is None


async def test_an_old_answer_is_not_shown_to_who_comes_later(wall: Wall) -> None:
    assert (await wall.each_second(2)).info is not None
    assert (await wall.after(60)).info is None


@pytest.fixture
async def stand_in(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[StandInWled]:
    wled = StandInWled()
    async with on_loopback(wled, monkeypatch):
        yield wled


async def two_watch_for_a_minute(
    device: WLEDDevice, reports: WledReports, monkeypatch: pytest.MonkeyPatch
) -> WledReport:
    """Each reads the report once a second. Returns the last one. The clock waits for
    each answer, as the questions go over a real connection, which can be slow."""
    under_way: list[asyncio.Task[None]] = []

    def ask(
        loop: asyncio.AbstractEventLoop, question: Coroutine[object, object, None]
    ) -> None:
        under_way.append(loop.create_task(question))

    monkeypatch.setattr(wled_reports, "start_on_loop", ask)
    start = wled_reports.clock()
    report = reports.latest(device)
    for second in range(1, 61):
        monkeypatch.setattr(wled_reports, "clock", lambda now=start + second: now)
        reports.latest(device)
        report = reports.latest(device)
        while under_way:
            await under_way.pop()
    return report


async def test_a_light_that_two_watch_is_asked_every_ten_seconds(
    stand_in: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    reports = WledReports(asyncio.get_running_loop())
    report = await two_watch_for_a_minute(make_wled("127.0.0.1"), reports, monkeypatch)
    assert report.info is not None
    assert stand_in.requests.count("/json/cfg") == 1
    assert 5 <= stand_in.requests.count("/json/info") <= 7


async def test_a_silent_one_is_left_alone_until_its_probe_reaches_it(
    stand_in: StandInWled, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = make_wled("127.0.0.1")
    reports = WledReports(asyncio.get_running_loop())
    stand_in.is_there = False
    report = await two_watch_for_a_minute(device, reports, monkeypatch)
    assert report.info is None
    # aiohttp asks a second time when the connection breaks off.
    questions = len(stand_in.requests)
    assert 1 <= questions <= 2

    stand_in.is_there = True
    device.keep_answer(INFO, wled_reports.clock() + 0.5)  # as the probe does
    a_second_later = wled_reports.clock() + 1
    monkeypatch.setattr(wled_reports, "clock", lambda: a_second_later)
    report = reports.latest(device)
    assert report.info is not None
    assert len(stand_in.requests) == questions
    await two_watch_for_a_minute(device, reports, monkeypatch)
    assert 5 <= stand_in.requests.count("/json/info") - questions <= 7


async def test_whoever_begins_to_watch_a_silent_one_asks_it_once_more(
    wall: Wall,
) -> None:
    wall.answers = WLEDNoAnswer("WLED 192.0.2.7: Failed to connect")
    await wall.each_second(30)
    assert wall.questions == 1
    wall.now += 60
    await wall.each_second(30)
    assert wall.questions == 2


async def test_what_its_probe_heard_is_there_at_once(
    stand_in: StandInWled,
) -> None:
    device = make_wled("127.0.0.1")
    await device.async_initialize()
    assert stand_in.requests == ["/json/info"]
    report = WledReports(asyncio.get_running_loop()).latest(device)
    assert report.info is not None
    assert report.info.leds.count == 60
    await asyncio.sleep(0.01)
    assert stand_in.requests == ["/json/info"]


def sleeps(report: WledReport) -> bool | None:
    return None if report.settings is None else report.settings.wifi.sleep


async def test_its_settings_are_read_every_ten_minutes(wall: Wall) -> None:
    assert sleeps(await wall.each_second(3)) is True
    wall.settings = {"wifi": {"sleep": False}}
    assert sleeps(await wall.each_second(500)) is True
    assert wall.settings_questions == 1
    assert sleeps(await wall.each_second(150)) is False
    assert wall.settings_questions == 2


async def test_its_settings_are_read_anew_for_who_comes_later(wall: Wall) -> None:
    await wall.each_second(3)
    wall.settings = {"wifi": {"sleep": False}}
    wall.now += 60
    assert sleeps(await wall.after(0)) is None
    assert sleeps(await wall.each_second(3)) is False


async def test_a_silent_one_tells_no_settings(wall: Wall) -> None:
    await wall.each_second(3)
    wall.answers = WLEDNoAnswer("WLED 192.0.2.7: Failed to connect")
    assert (await wall.each_second(15)).settings is None


@pytest.mark.parametrize(
    "settings",
    [
        WLEDRefused("WLED 192.0.2.7: API Error - 401", 401),
        WLEDNoAnswer("WLED 192.0.2.7: Failed to connect"),
        {"wifi": {"sleep": "often"}},
        {"wifi": None},
        "a router's page",
        {},
    ],
)
async def test_one_that_does_not_tell_its_settings_still_says_the_rest(
    wall: Wall, settings: object
) -> None:
    wall.settings = settings
    report = await wall.each_second(30)
    assert sleeps(report) is None
    assert report.info is not None
    assert wall.settings_questions == 1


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
    wall.now += 1
    wall.reports.latest(removed)
    await asyncio.sleep(0.01)
    left = ref(removed)

    wall.output = None
    del removed
    gc.collect()
    assert left() is None
