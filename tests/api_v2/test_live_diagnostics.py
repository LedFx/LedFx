"""subscribe_virtual_diagnostics over the websocket."""

from collections.abc import AsyncIterator
from unittest.mock import MagicMock, patch

import pytest

from ledfx.devices.wled import WLEDDevice
from ledfx.devices.wled_reports import WledReports
from ledfx.drawing import Standing
from ledfx.events import LedFxShutdownEvent
from ledfx.frame_times import FrameTimer
from ledfx.utils import WLED, WLEDNoAnswer
from tests.api_v2.live_client import Json, LiveClient, greeted
from tests.api_v2.virtuals_client import IDS, NO_VIRTUAL, Client
from tests.test_utilities.device_context import device_context
from tests.test_utilities.virtuals_core import (
    add_virtual,
    deliver_events,
    running_core,
)
from tests.test_utilities.waiting import until

PATH = "/api/v2/websocket"
ROOM = "vrt_r00m000000"
WALL = "dev_wa11000000"
SHELF = "dev_she1f00000"


@pytest.fixture
async def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    for core in running_core(monkeypatch, IDS):
        deliver_events(core)
        core.frame_timer = FrameTimer(core.loop)
        core.wled_reports = WledReports(core.loop)
        yield core


@pytest.fixture
async def live(v2_client: Client, v2_ledfx: MagicMock) -> AsyncIterator[LiveClient]:
    client = await greeted(await v2_client.ws_connect(PATH))
    yield client
    v2_ledfx.events.fire_event(LedFxShutdownEvent())


def draw_a_second(core: MagicMock, virtual_id: str, *, sends_frames: bool) -> None:
    """Eight frames that took 4 ms each, and the first of the next second. Each
    began 2 ms late, on the lane for late work."""
    # Not the clock itself: the drawing thread reads that too.
    with patch("ledfx.frame_times.time") as time:
        for frame in range(9):
            began = 100 + frame / 8
            time.perf_counter.return_value = began + 0.004
            core.frame_timer.drew(
                virtual_id,
                began,
                target_fps=60,
                sends_frames=sends_frames,
                standing=Standing(is_late_work=True, late_by_s=0.002),
            )


async def test_any_effect_is_measured_while_someone_listens(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    answer = await live.ask("subscribe_virtual_diagnostics", 3, virtual_id=IDS.bird)
    assert answer["type"] == "ok"

    draw_a_second(v2_ledfx, IDS.bird, sends_frames=False)
    # Another virtual's, after it: the newest would take its place.
    draw_a_second(v2_ledfx, IDS.matrix, sends_frames=True)

    assert await live.receive() == {
        "type": "virtual_diagnostics",
        "id": 3,
        "fps": 8,
        "target_fps": 60,
        "sends_frames": False,
        "render_ms_average": pytest.approx(4),
        "render_ms_min": pytest.approx(4),
        "render_ms_max": pytest.approx(4),
        "longest_gap_ms": 125,
        "late_ms_average": pytest.approx(2),
        "late_ms_max": pytest.approx(2),
        "slow_lane": True,
        "devices": [],
    }
    await live.expect_nothing_more()


async def test_each_wled_of_a_virtual_says_what_it_shows(
    live: LiveClient, v2_ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also for a virtual that is not the device's own. The answer of one that
    is silent is null."""

    async def get_info(wled: WLED) -> object:
        if wled.ip_address != "192.0.2.1":
            raise WLEDNoAnswer("silent")
        return {
            "ver": "0.15.3",
            "name": "Wall",
            "leds": {"fps": 55, "count": 30},
            "wifi": {"rssi": -61, "signal": 78},
        }

    monkeypatch.setattr(WLED, "get_info", get_info)
    for number, device_id in enumerate((WALL, SHELF), start=1):
        wled = WLEDDevice(
            device_context(),
            WLEDDevice.Config.model_validate(
                {
                    "name": f"WLED {number}",
                    "ip_address": f"192.0.2.{number}",
                    "pixel_count": 30,
                }
            ),
        )
        wled._id = device_id
        v2_ledfx.devices._objects[device_id] = wled
    segments: list[list[object]] = [
        [SHELF, 0, 9, False],
        [IDS.strip, 0, 9, False],
        [WALL, 0, 9, False],
        [SHELF, 10, 19, False],
    ]
    add_virtual(v2_ledfx, ROOM, "Room", segments)

    await live.ask("subscribe_virtual_diagnostics", 1, virtual_id=ROOM)
    draw_a_second(v2_ledfx, ROOM, sends_frames=True)

    silent: Json = {
        "sent_fps": None,
        "fps": None,
        "firmware_version": None,
        "pixel_count": None,
        "name": None,
        "rssi_dbm": None,
        "signal_percent": None,
    }
    assert (await live.receive())["devices"] == [
        {"device_id": SHELF, **silent},
        {
            "device_id": WALL,
            "sent_fps": None,
            "fps": 55,
            "firmware_version": "0.15.3",
            "pixel_count": 30,
            "name": "Wall",
            "rssi_dbm": -61,
            "signal_percent": 78,
        },
    ]


async def test_an_unknown_virtual_is_a_404(live: LiveClient) -> None:
    answer = await live.ask("subscribe_virtual_diagnostics", 1, virtual_id=NO_VIRTUAL)
    problem = answer["problem"]
    assert isinstance(problem, dict)
    assert problem["status"] == 404


@pytest.mark.parametrize("ends", ["close", "gone"])
async def test_ended_diagnostics_are_no_longer_made(
    live: LiveClient, v2_ledfx: MagicMock, ends: str
) -> None:
    def wanted() -> bool:
        return bool(v2_ledfx.frame_timer.is_watched(IDS.bird))

    await live.ask("subscribe_virtual_diagnostics", 1, virtual_id=IDS.bird)
    assert wanted()
    if ends == "close":
        await live.ask("close", 1)
    else:
        await live.socket.close()
    await until(lambda: not wanted())
