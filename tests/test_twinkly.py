"""The device type for Twinkly lights: what it reads from a light, how its LEDs
lie in LedFx, the frames it sends, and what it leaves behind."""

import asyncio
import logging
import math
import socket
import time
import traceback
from collections.abc import AsyncGenerator, Iterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from ipaddress import IPv4Address
from unittest.mock import Mock

import aiohttp
import numpy as np
import pytest

from ledfx.devices import MatrixShape, twinkly, twinkly_client
from ledfx.devices.context import DeviceContext
from ledfx.devices.session_watch import SessionAnswer
from ledfx.devices.twinkly import TwinklyDevice, in_a_strip, on_a_grid, place
from ledfx.devices.twinkly_client import (
    LedPosition,
    LightInfo,
    NoAnswer,
    OddAnswer,
    RequestRefused,
    TwinklyClient,
    TwinklyError,
    frame_version,
)
from ledfx.errors import RefusedConfig
from ledfx.events import DeviceGeometryChangedEvent
from tests.test_utilities.device_context import (
    device_context,
    device_context_parts,
)
from tests.test_utilities.device_output import key_offline, reason_offline, settle
from tests.test_utilities.fake_twinkly import FakeTwinkly
from tests.test_utilities.sentences import refused_with

LOOPBACK = IPv4Address("127.0.0.1")


class Frames:
    """The UDP datagrams that reach the light."""

    def __init__(self) -> None:
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.bind(("127.0.0.1", 0))
        self._socket.settimeout(5)
        self.port = int(self._socket.getsockname()[1])

    def next(self, count: int = 1) -> list[bytes]:
        return [self._socket.recv(2048) for _ in range(count)]

    def close(self) -> None:
        self._socket.close()


@pytest.fixture
def light(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeTwinkly]:
    """A string of four RGB LEDs in a 2 x 2 grid, unless told otherwise."""
    fake = FakeTwinkly()
    fake.about = {"product_code": "TWS250STP", "led_profile": "RGB", "fw_family": "F"}
    monkeypatch.setattr(twinkly_client, "HTTP_PORT", fake.port)
    yield fake
    fake.stop()


@pytest.fixture
def frames(monkeypatch: pytest.MonkeyPatch) -> Iterator[Frames]:
    received = Frames()
    monkeypatch.setattr(twinkly, "FRAME_PORT", received.port)
    yield received
    received.close()


def lamp(context: DeviceContext | None = None, **config: object) -> TwinklyDevice:
    settings = {"name": "Tree", "ip_address": "127.0.0.1", **config}
    return TwinklyDevice(
        context or device_context(), TwinklyDevice.Config.model_validate(settings)
    )


@asynccontextmanager
async def running(device: TwinklyDevice) -> AsyncGenerator[TwinklyDevice, None]:
    device.activate()
    await settle(device)
    try:
        yield device
    finally:
        await device.async_shutdown()


# ---- which frames a light takes


@pytest.mark.parametrize(
    ("fw_family", "firmware", "version"),
    [
        (None, "2.3.8", 1),
        ("D", "2.3.8", 1),
        ("F", "2.4.6", 2),
        ("F", "2.4.13", 2),
        ("F", "2.4.14", 3),
        ("G", "2.8.18", 3),
        ("AE", "2.10.0", 3),
        ("G", "newest", 3),
    ],
)
def test_the_frame_version_follows_the_generation_and_the_firmware(
    fw_family: str | None, firmware: str, version: int
) -> None:
    assert frame_version(fw_family, firmware) == version


# ---- where its LEDs are


def positions(places: Sequence[tuple[float, float]]) -> list[LedPosition]:
    return [LedPosition(x=x, y=y) for x, y in places]


def test_a_curtain_is_a_matrix_seen_from_the_front() -> None:
    """Two drops of three, the cable down one and up the other."""
    drops = [(-1, 1.0), (-1, 0.5), (-1, 0.0), (1, 0.0), (1, 0.5), (1, 1.0)]
    placement = on_a_grid(positions(drops))
    assert placement is not None
    assert (placement.rows, placement.columns) == (3, 2)
    assert placement.source_pixels == (0, 2, 4, 5, 3, 1)


def test_panels_in_an_l_leave_places_without_a_led() -> None:
    """Three panels of 2 x 2, with none at the top right."""
    panels = [(0, 0), (2, 0), (0, 2)]
    places = [(x + i, y + j) for x, y in panels for j in (0, 1) for i in (0, 1)]
    placement = on_a_grid(positions(places))
    assert placement is not None
    assert (placement.rows, placement.columns) == (4, 4)
    assert placement.source_pixels == (12, 13, 8, 9, 14, 15, 10, 11, 4, 5, 0, 1)


def test_places_need_not_be_quite_even() -> None:
    places = [(-1.0, 0.001), (-0.999, 1.0), (1.0, 0.0), (0.998, 0.999)]
    placement = on_a_grid(positions(places))
    assert placement is not None
    assert placement.source_pixels == (2, 0, 3, 1)


def test_the_widest_and_highest_row_of_squares_keeps_its_lines_apart() -> None:
    columns = np.linspace(-1, 1, 128)
    rows = np.linspace(0, 1, 128)
    wide = [(float(x), y) for y in (0.0, 0.1) for x in columns]
    high = [(x, float(y)) for x in (-0.1, 0.1) for y in rows]
    for places, shape in ((wide, (2, 128)), (high, (128, 2))):
        placement = on_a_grid(positions(places))
        assert placement is not None
        assert (placement.rows, placement.columns) == shape


@pytest.mark.parametrize(
    "places",
    [
        pytest.param([(-1, 0), (0, 0), (1, 0)], id="a line"),
        pytest.param([(0, 0), (0, 0), (1, 1), (1, 0)], id="two in one place"),
        pytest.param([(0, 0), (1, 1)], id="two LEDs"),
        pytest.param([(0, 0), (1, 0), (0, 1)], id="three LEDs"),
        pytest.param(
            [(x / 10, (x * 7 % 10) / 10) for x in range(10)], id="a mapped tree"
        ),
    ],
)
def test_leds_that_form_no_grid_are_a_strip(
    places: Sequence[tuple[float, float]],
) -> None:
    info = LightInfo("TWS", len(places), "RGB", 3, None, is_in_group=False)
    assert place(info, positions(places)) == in_a_strip(len(places))


def test_a_layout_of_other_leds_is_not_used() -> None:
    corners = positions([(-1, 0), (1, 0), (-1, 1), (1, 1)])
    info = LightInfo("TWS", 5, "RGB", 3, None, is_in_group=False)
    assert place(info, corners) == in_a_strip(5)


# ---- its frames


async def test_an_rgb_matrix_streams_in_the_order_of_its_leds(
    light: FakeTwinkly, frames: Frames
) -> None:
    async with running(lamp()) as device:
        assert device.online
        assert device.pixel_count == 4
        assert device.matrix_shape == MatrixShape(rows=2, columns=2)
        # From the top left: the light's LEDs start at the bottom left.
        device.flush(np.array([[1, 1, 1], [2, 2, 2], [3, 3, 3], [4, 5, 6]], float))
        [packet] = frames.next()
    assert packet == b"\x03" + light.frame_token + bytes(
        [0, 0, 0, 3, 3, 3, 4, 5, 6, 1, 1, 1, 2, 2, 2]
    )


@pytest.mark.parametrize(
    ("white_mode", "led"),
    [
        ("Zero", [0, 200, 50, 60]),
        ("Brighter", [50, 200, 50, 60]),
        ("Accurate", [50, 150, 0, 10]),
    ],
)
async def test_an_rgbw_light_gets_its_white_first(
    light: FakeTwinkly, frames: Frames, white_mode: str, led: list[int]
) -> None:
    light.about = {"led_profile": "RGBW", "fw_family": "G"}
    async with running(lamp(white_mode=white_mode, layout="Strip")) as device:
        device.flush(np.array([[200, 50, 60]] * 4, float))
        [packet] = frames.next()
    assert packet[12:] == bytes(led * 4)


async def test_white_is_accurate_unless_told_otherwise() -> None:
    assert lamp().config.white_mode == "Accurate"


async def test_a_light_of_the_first_generation(
    light: FakeTwinkly, frames: Frames
) -> None:
    """It names no family, has no layout, can't dim, and says it takes 4 bytes
    a LED, which it does not."""
    light.about = {
        "product_code": "TW105SEUP06",
        "led_profile": "RGB",
        "bytes_per_led": 4,
        "frame_rate": 25,
    }
    light.firmware = "2.3.4"
    light.led_count = 105
    light.refuses_with = {"led/layout/full": 404, "led/out/brightness": 404}
    async with running(lamp()) as device:
        assert device.pixel_count == 105
        assert device.matrix_shape is None
        device.flush(np.full((105, 3), 7.0))
        [packet] = frames.next()
        assert packet == b"\x01" + light.frame_token + bytes([105]) + b"\x07" * 315
    assert light.modes_asked == ["rt", "movie"]


async def test_a_big_light_gets_its_frame_in_fragments(
    light: FakeTwinkly, frames: Frames
) -> None:
    light.led_count = 750
    async with running(lamp(layout="Strip")) as device:
        device.flush(np.zeros((750, 3)))
        assert [len(packet) for packet in frames.next(3)] == [912, 912, 462]


@pytest.mark.parametrize(
    ("about", "firmware", "most"),
    [
        ({"led_profile": "RGB"}, "2.3.4", 255),
        ({"led_profile": "RGB", "fw_family": "F"}, "2.4.6", 21832),
        ({"led_profile": "RGBW", "fw_family": "F"}, "2.4.6", 16374),
        ({"led_profile": "RGB", "fw_family": "F"}, "2.8.18", 76800),
        ({"led_profile": "RGBW", "fw_family": "F"}, "2.8.18", 57600),
    ],
)
async def test_more_leds_than_a_frame_can_hold_are_refused(
    light: FakeTwinkly, about: dict[str, object], firmware: str, most: int
) -> None:
    light.about = about
    light.firmware = firmware
    light.led_count = most
    async with running(lamp(layout="Strip")) as device:
        assert device.online
    light.led_count = most + 1
    with pytest.raises(RefusedConfig, match="this many LEDs"):
        await lamp(layout="Strip").async_initialize()


# ---- its rate


@pytest.mark.parametrize(("reported", "rate"), [(24, 24), (17.86, 17)])
async def test_the_rate_the_light_reports_is_the_limit(
    light: FakeTwinkly, frames: Frames, reported: float, rate: int
) -> None:
    light.about["frame_rate"] = reported
    async with running(lamp(refresh_rate=60)) as device:
        assert device.max_refresh_rate == rate


@pytest.mark.parametrize("reported", [1, 500, None, math.nan, math.inf])
async def test_a_rate_that_says_nothing_changes_nothing(
    light: FakeTwinkly, frames: Frames, reported: float | None
) -> None:
    if reported is not None:
        light.about["frame_rate"] = reported
    async with running(lamp(refresh_rate=60)) as device:
        assert device.max_refresh_rate == device.config.refresh_rate


# ---- lights that LedFx can't drive


@pytest.mark.parametrize(
    ("about", "key"),
    [
        (
            {"led_profile": "AWW", "product_code": "TWS250GOP"},
            "twinkly_gold_and_silver_not_supported",
        ),
        ({"led_profile": "RBW"}, "twinkly_color_order_unknown"),
        (
            {"led_profile": "RGB", "product_code": "TW175GEUP06"},
            "twinkly_color_order_unknown",
        ),
        (
            {"led_profile": "RGB", "product_code": "TWPLUSCTRLSPI21"},
            "twinkly_pro_not_supported",
        ),
        (
            {"led_profile": "RGB", "product_code": "TWDJ1120STP"},
            "twinkly_pro_not_supported",
        ),
        ({"product_code": "TMD01USB"}, "twinkly_music_without_leds"),
        ({"led_profile": "XYZ"}, "twinkly_led_kind_unknown"),
    ],
)
async def test_a_light_that_ledfx_cannot_drive_is_refused(
    light: FakeTwinkly, about: dict[str, object], key: str
) -> None:
    light.about = about
    with refused_with(RefusedConfig, key):
        await lamp().async_initialize()
    # One that was changed for such a light later says so too.
    async with running(lamp(pixel_count=4)) as device:
        assert key_offline(device) == key
    assert light.logins == 0


async def test_a_firmware_version_behind_the_login_is_read(
    monkeypatch: pytest.MonkeyPatch, light: FakeTwinkly
) -> None:
    monkeypatch.setattr(light, "NEEDS_NO_TOKEN", ("login", "gestalt"))
    device = lamp()
    await device.async_initialize()
    assert device.config.pixel_count == 4
    assert light.logins == 1
    await device.async_shutdown()


async def test_a_controller_with_another_api_is_refused(light: FakeTwinkly) -> None:
    light.refuses_with = {"gestalt": 404}
    with pytest.raises(RefusedConfig, match="Pro, Plus and Lightwall"):
        await lamp().async_initialize()


async def test_a_light_that_refuses_for_now_is_added(light: FakeTwinkly) -> None:
    """Only a path that isn't there says that it is another device."""
    light.refuses_with = {"gestalt": 403}
    device = lamp()
    await device.async_initialize()
    light.refuses_with = {}
    async with running(device):
        assert device.online
        assert device.pixel_count == 4


async def test_a_light_that_was_there_is_waited_for(light: FakeTwinkly) -> None:
    """Something else can have its address for a while."""
    light.refuses_with = {"gestalt": 404}
    device = lamp(pixel_count=4)
    async with running(device):
        assert reason_offline(device) == "The Twinkly refused LedFx's request."
        light.refuses_with = {}
        device._supervisor.retry_now()
        await settle(device)
        assert device.online


async def test_a_light_that_refuses_to_start_says_so(light: FakeTwinkly) -> None:
    light.mode_codes = {"rt": 1104}
    async with running(lamp()) as device:
        assert reason_offline(device) == "The Twinkly refused LedFx's request."


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (403, "The Twinkly refused LedFx's request."),
        (503, "No answer from 127.0.0.1"),
    ],
)
async def test_a_light_that_does_not_say_how_bright_it_is(
    light: FakeTwinkly, status: int, reason: str
) -> None:
    light.refuses_with = {"led/out/brightness": status}
    async with running(lamp()) as device:
        assert reason_offline(device).rstrip(".") == reason.rstrip(".")
        assert device.contact == "answered"


async def test_a_light_that_gives_no_mode_says_so(light: FakeTwinkly) -> None:
    light.leaves_out_the_answer_to = "led/mode"
    async with running(lamp()) as device:
        assert reason_offline(device) == "LedFx could not read the Twinkly's answer."


async def test_a_light_that_starts_reports_no_leds(light: FakeTwinkly) -> None:
    light.led_count = 0
    device = lamp()
    await device.async_initialize()
    async with running(device):
        assert reason_offline(device) == "The Twinkly reports no LEDs."


# ---- adding it


async def test_a_new_light_is_read_before_its_virtual_is_made(
    light: FakeTwinkly,
) -> None:
    device = lamp()
    await device.async_initialize()
    assert (device.config.pixel_count, device.config.rows) == (4, 2)
    assert light.modes_asked == []
    await device.async_shutdown()


async def test_a_light_known_from_before_is_not_logged_in_to_at_start(
    light: FakeTwinkly,
) -> None:
    """A login ends another app's."""
    device = lamp(pixel_count=4)
    await device.async_initialize()
    assert light.paths_asked == []
    assert device.destination == LOOPBACK
    await device.async_shutdown()


async def test_an_edit_while_the_light_is_read_counts(
    monkeypatch: pytest.MonkeyPatch, light: FakeTwinkly, frames: Frames
) -> None:
    """What was read for the old settings is not used."""
    reading, go_on = asyncio.Event(), asyncio.Event()
    read_positions = TwinklyClient.read_positions

    async def read_and_wait(client: TwinklyClient) -> list[LedPosition]:
        places = await read_positions(client)
        reading.set()
        await go_on.wait()
        return places

    monkeypatch.setattr(TwinklyClient, "read_positions", read_and_wait)
    device = lamp()
    device.activate()
    await asyncio.wait_for(reading.wait(), 5)
    device.update_config({"layout": "Strip"})
    go_on.set()
    await settle(device)
    assert device.online
    assert device.matrix_shape is None
    assert device.config.rows == 1
    await device.async_shutdown()


async def test_a_light_that_does_not_answer_is_added(light: FakeTwinkly) -> None:
    light.is_reachable = False
    device = lamp()
    await device.async_initialize()
    assert device.config.pixel_count is None
    await device.async_shutdown()


async def test_at_another_address_it_may_be_another_light(light: FakeTwinkly) -> None:
    device = lamp()
    await device.async_initialize()
    assert device.matrix_shape == MatrixShape(rows=2, columns=2)
    device.update_config({"ip_address": "192.0.2.2"})
    assert device.matrix_shape is None
    await device.async_shutdown()


async def test_an_edit_does_not_change_what_the_light_reported(
    light: FakeTwinkly, frames: Frames
) -> None:
    async with running(lamp()) as device:
        device.update_config({"pixel_count": 99, "rows": 9})
        assert (device.pixel_count, device.config.rows) == (4, 2)


async def test_its_own_virtual_gets_the_rows_only_when_they_change(
    light: FakeTwinkly, frames: Frames
) -> None:
    parts = device_context_parts()
    device = lamp(parts.context)

    def rows_reported() -> list[int]:
        return [
            event.rows
            for event in parts.events.fired
            if isinstance(event, DeviceGeometryChangedEvent) and event.rows is not None
        ]

    async with running(device):
        assert rows_reported() == [2]
        device.deactivate()
        await settle(device)
        device.activate()
        await settle(device)
        assert rows_reported() == [2]  # the user may have changed them
        device.update_config({"layout": "Strip"})
        await settle(device)
        assert rows_reported() == [2, 1]
        assert device.matrix_shape is None


async def test_a_light_in_a_group_is_told_of(
    light: FakeTwinkly, caplog: pytest.LogCaptureFixture
) -> None:
    light.about["group"] = {"mode": "slave", "compat_mode": 0}
    with caplog.at_level(logging.INFO):
        await lamp().async_initialize()
    assert "is in a Twinkly group" in caplog.text


# ---- what it did before


@pytest.mark.parametrize("mode", ["off", "color", "playlist", "movie"])
async def test_the_light_goes_back_to_what_it_did(
    light: FakeTwinkly, frames: Frames, mode: str
) -> None:
    light.mode = mode
    light.brightness = {"mode": "enabled", "value": 30}
    async with running(lamp()):
        assert light.mode == "rt"
        assert light.brightness == {"mode": "enabled", "value": 100}
    assert light.mode == mode
    assert light.brightness == {"mode": "enabled", "value": 30}


async def test_the_light_goes_back_to_the_effect_it_played(
    light: FakeTwinkly, frames: Frames
) -> None:
    light.mode = "effect"
    light.effect_id = 3
    async with running(lamp()):
        light.effect_id = 0
    assert (light.mode, light.effect_id) == ("effect", 3)


async def test_a_brightness_it_refuses_does_not_keep_it_from_going_back(
    light: FakeTwinkly, frames: Frames
) -> None:
    light.mode = "playlist"
    light.brightness = {"mode": "enabled", "value": 30}
    async with running(lamp()):
        light.refuses_with = {"led/out/brightness": 400}
    assert light.mode == "playlist"


@pytest.mark.parametrize("chosen_since", ["playlist", "movie"])
async def test_a_brightness_it_refused_is_put_back_next_time(
    light: FakeTwinkly, frames: Frames, chosen_since: str
) -> None:
    light.mode = "playlist"
    light.brightness = {"mode": "enabled", "value": 30}
    async with running(lamp()) as device:
        light.refuses_with = {"led/out/brightness": 400}
        device.deactivate()
        await settle(device)
        assert light.mode == "playlist"
        assert light.brightness == {"mode": "enabled", "value": 100}
        light.refuses_with = {}
        light.mode = chosen_since
        device.activate()
        await settle(device)
        assert light.brightness == {"mode": "enabled", "value": 100}
    assert light.mode == chosen_since
    assert light.brightness == {"mode": "enabled", "value": 30}


async def test_a_light_turned_off_and_on_again_by_somebody_is_left_alone(
    light: FakeTwinkly, frames: Frames
) -> None:
    """At its button, say: then LedFx's login still counts."""
    light.brightness = {"mode": "enabled", "value": 30}
    async with running(lamp()) as device:
        output = device._supervisor.output
        assert output is not None
        light.turn_off()
        assert await output.sender.ask_for_real_time() is SessionAnswer.GIVEN_AWAY
        light.mode = "playlist"
    assert light.modes_asked == ["rt"]
    assert light.mode == "playlist"


async def test_a_light_that_ledfx_got_back_is_put_back(
    light: FakeTwinkly, frames: Frames
) -> None:
    light.mode = "playlist"
    async with running(lamp()) as device:
        output = device._supervisor.output
        assert output is not None
        light.turn_off()
        assert await output.sender.ask_for_real_time() is SessionAnswer.GIVEN_AWAY
        light.mode = "rt"
        assert await output.sender.ask_for_real_time() is SessionAnswer.STREAMS
    assert light.mode == "playlist"


async def test_a_light_that_may_be_turned_off_is_left_alone_for_now(
    light: FakeTwinkly, frames: Frames
) -> None:
    light.mode = "playlist"
    async with running(lamp()) as device:
        light.turn_off()
        light.leaves_out_the_answer_to = "gestalt"
        device.deactivate()
        await settle(device)
        assert light.mode == "off"
        assert device._before is not None


async def test_dimming_that_was_off_is_off_again(
    light: FakeTwinkly, frames: Frames
) -> None:
    light.brightness = {"mode": "disabled", "value": 40}
    async with running(lamp()):
        pass
    assert light.brightness == {"mode": "disabled", "value": 40}


async def test_real_time_mode_of_an_app_that_crashed_is_not_put_back(
    light: FakeTwinkly, frames: Frames
) -> None:
    light.mode = "rt"
    async with running(lamp()):
        pass
    assert light.mode == "movie"


@pytest.mark.parametrize("taken", ["turned off", "another login"])
async def test_a_light_somebody_took_over_is_left_alone(
    light: FakeTwinkly, frames: Frames, taken: str
) -> None:
    light.brightness = {"mode": "enabled", "value": 30}
    async with running(lamp()):
        if taken == "turned off":
            light.turn_off()
        else:
            light.end_the_token()
        logins = light.logins
    assert light.modes_asked == ["rt"]
    assert light.logins == logins


@pytest.mark.parametrize("falls_back_to", ["movie", "playlist"])
async def test_what_could_not_be_put_back_is_put_back_next_time(
    light: FakeTwinkly,
    frames: Frames,
    caplog: pytest.LogCaptureFixture,
    falls_back_to: str,
) -> None:
    """Whatever it does when the frames stop: that is not the user's choice."""
    light.mode = "playlist"
    light.brightness = {"mode": "enabled", "value": 30}
    async with running(lamp()) as device:
        light.is_reachable = False
        device.deactivate()
        await settle(device)
        assert "may not do what it did before" in caplog.text
        light.is_reachable = True
        light.mode = falls_back_to
        device.activate()
        await settle(device)
        assert light.mode == "rt"
    assert light.mode == "playlist"
    assert light.brightness == {"mode": "enabled", "value": 30}


@pytest.mark.parametrize(
    ("mode", "percent"),
    [
        pytest.param("color", 100, id="another mode"),
        pytest.param("movie", 60, id="another brightness"),
    ],
)
async def test_what_the_user_set_since_wins_over_what_could_not_be_put_back(
    light: FakeTwinkly, frames: Frames, mode: str, percent: int
) -> None:
    light.mode = "playlist"
    async with running(lamp()) as device:
        light.is_reachable = False
        device.deactivate()
        await settle(device)
        light.is_reachable = True
        light.mode = mode
        light.brightness = {"mode": "enabled", "value": percent}
        device.activate()
        await settle(device)
        assert light.mode == "rt"
    assert light.mode == mode
    assert light.brightness == {"mode": "enabled", "value": percent}


async def test_another_effect_chosen_since_wins_over_the_one_not_put_back(
    light: FakeTwinkly, frames: Frames
) -> None:
    light.mode = "effect"
    light.effect_id = 3
    async with running(lamp()) as device:
        light.is_reachable = False
        device.deactivate()
        await settle(device)
        light.is_reachable = True
        light.mode = "effect"
        light.effect_id = 7
        device.activate()
        await settle(device)
        assert light.mode == "rt"
    assert (light.mode, light.effect_id) == ("effect", 7)


async def test_each_time_it_goes_back_to_what_it_did_then(
    light: FakeTwinkly, frames: Frames
) -> None:
    light.mode = "playlist"
    async with running(lamp()) as device:
        device.deactivate()
        await settle(device)
        assert light.mode == "playlist"
        light.mode = "movie"
        device.activate()
        await settle(device)
    assert light.mode == "movie"


async def test_putting_it_back_has_a_time_limit(
    monkeypatch: pytest.MonkeyPatch, light: FakeTwinkly, frames: Frames
) -> None:
    """Each request may take longer than all of them together."""
    monkeypatch.setattr(twinkly, "PUT_BACK_TIMEOUT_S", 0.2)
    async with running(lamp()) as device:
        light.hangs_on = {"led/out/brightness"}
        stops_at = asyncio.get_running_loop().time() + light.HANG_S / 2
        device.deactivate()
        await settle(device)
        assert asyncio.get_running_loop().time() < stops_at


async def test_a_light_that_keeps_its_effect_to_itself_is_driven(
    light: FakeTwinkly, frames: Frames
) -> None:
    light.mode = "effect"
    light.refuses_with = {"led/effects/current": 404}
    async with running(lamp()) as device:
        assert device.online
    assert light.mode == "effect"


async def test_an_open_that_fails_half_way_puts_it_back(light: FakeTwinkly) -> None:
    light.mode = "playlist"
    light.brightness = {"mode": "enabled", "value": 30}
    light.mode_codes = {"rt": 1104}
    async with running(lamp()) as device:
        assert not device.online
    assert light.mode == "playlist"
    assert light.brightness == {"mode": "enabled", "value": 30}


async def test_a_light_that_was_started_too_late_is_put_back(
    monkeypatch: pytest.MonkeyPatch, light: FakeTwinkly
) -> None:
    """LedFx stops while the light switches to real-time mode."""
    light.mode = "playlist"
    switched = asyncio.Event()
    set_mode = TwinklyClient.set_mode

    async def switch_and_wait(
        client: TwinklyClient, mode: str, effect_id: int | None = None
    ) -> None:
        await set_mode(client, mode, effect_id)
        if mode == "rt":
            switched.set()
            await asyncio.sleep(10)

    monkeypatch.setattr(TwinklyClient, "set_mode", switch_and_wait)
    device = lamp()
    device.activate()
    await asyncio.wait_for(switched.wait(), 5)
    opening = asyncio.all_tasks() - {asyncio.current_task()}
    for task in opening:
        task.cancel()
    await asyncio.wait(opening, timeout=5)
    assert light.mode == "playlist"


# ---- its login


async def test_a_login_is_renewed_on_the_open_output(
    light: FakeTwinkly, frames: Frames
) -> None:
    async with running(lamp()) as device:
        output = device._supervisor.output
        assert output is not None
        stream = output.sender
        device.flush(np.zeros((4, 3)))
        first_token = light.frame_token
        assert await device._ask_and_renew(stream) is SessionAnswer.STREAMS
        assert light.frame_token == first_token

        stream.client._login = replace(stream.client.login, renew_at=0.0)
        assert await device._ask_and_renew(stream) is SessionAnswer.STREAMS
        assert light.frame_token != first_token
        assert light.modes_asked == ["rt", "rt"]
        device.flush(np.zeros((4, 3)))
        assert [packet[1:9] for packet in frames.next(2)] == [
            first_token,
            light.frame_token,
        ]
        assert device._supervisor.output is output


async def test_a_login_that_cannot_be_renewed_opens_the_output_anew(
    light: FakeTwinkly, frames: Frames
) -> None:
    async with running(lamp()) as device:
        output = device._supervisor.output
        assert output is not None
        stream = output.sender
        stream.client._login = replace(stream.client.login, renew_at=0.0)
        light.refuses_with = {"login": 400}
        assert await device._ask_and_renew(stream) is SessionAnswer.FORGOT


@pytest.mark.parametrize("lost", ["login", "verify"])
async def test_a_renewal_that_got_no_answer_is_no_other_apps_login(
    monkeypatch: pytest.MonkeyPatch, light: FakeTwinkly, frames: Frames, lost: str
) -> None:
    usual_reply = light.reply

    def log_in_without_a_word(
        path: str, asked: dict[str, str] | None
    ) -> dict[str, object]:
        answer = usual_reply(path, asked)
        return {"code": 1000} if path == "login" else answer

    light.mode = "playlist"
    light.brightness = {"mode": "enabled", "value": 30}
    async with running(lamp()) as device:
        output = device._supervisor.output
        assert output is not None
        stream = output.sender
        stream.client._login = replace(stream.client.login, renew_at=0.0)
        if lost == "login":
            monkeypatch.setattr(light, "reply", log_in_without_a_word)
        else:
            light.refuses_with = {"verify": 503}
        assert await device._ask_and_renew(stream) is SessionAnswer.FORGOT
        monkeypatch.setattr(light, "reply", usual_reply)
        light.refuses_with = {}
    assert light.mode == "playlist"
    assert light.brightness == {"mode": "enabled", "value": 30}


@pytest.mark.parametrize("unit_s", [0.001, 1.0])
async def test_a_restart_is_told_from_the_uptime(
    light: FakeTwinkly, unit_s: float
) -> None:
    light.uptime_unit_s = unit_s
    light.booted_at -= 1000
    async with TwinklyClient(LOOPBACK) as client:
        await client.log_in()
        started_at = light.booted_at + 900

        async def ask() -> SessionAnswer:
            return await client.ask_for_real_time(started_at, uptime_unit_s=unit_s)

        assert await ask() is SessionAnswer.STOPPED
        light.end_the_token()
        assert await ask() is SessionAnswer.GIVEN_AWAY
        light.booted_at += 995
        assert await ask() is SessionAnswer.FORGOT


async def test_a_restart_soon_after_the_login_is_told_later_too(
    light: FakeTwinkly,
) -> None:
    """The light has been up for longer than at the login by then."""
    light.booted_at -= 10
    async with TwinklyClient(LOOPBACK) as client:
        await client.log_in()
        light.end_the_token()
        light.booted_at = time.monotonic() - 60
        answer = await client.ask_for_real_time(
            time.monotonic() - 300, uptime_unit_s=0.001
        )
    assert answer is SessionAnswer.FORGOT


@pytest.mark.parametrize("unit_s", [0.001, 1.0])
async def test_a_token_that_ended_while_the_computer_slept(
    light: FakeTwinkly, unit_s: float
) -> None:
    """This computer's clock may stand still in its sleep, the light's goes on. So
    no other app is taken for the reason."""
    light.uptime_unit_s = unit_s
    light.booted_at -= 100
    light.token_lasts_s = 3600
    async with TwinklyClient(LOOPBACK) as client:
        await client.log_in()
        started_at = time.monotonic()

        async def ask() -> SessionAnswer:
            return await client.ask_for_real_time(started_at, uptime_unit_s=unit_s)

        light.end_the_token()
        light.booted_at -= 3500
        assert await ask() is SessionAnswer.GIVEN_AWAY
        light.booted_at -= 101
        assert await ask() is SessionAnswer.FORGOT
        # It restarted meanwhile, and has been up for longer than LedFx was awake.
        light.booted_at = time.monotonic() - 50
        assert await ask() is SessionAnswer.FORGOT


async def test_the_first_generation_counts_its_uptime_in_seconds(
    light: FakeTwinkly, frames: Frames
) -> None:
    light.about = {"led_profile": "RGB"}
    light.uptime_unit_s = 1.0
    light.booted_at -= 1000
    async with running(lamp()) as device:
        output = device._supervisor.output
        assert output is not None
        output.sender._started_at -= 100
        light.play_its_own_effects()
        # Read as milliseconds, it would have restarted a second ago.
        assert await output.sender.ask_for_real_time() is SessionAnswer.STOPPED


# ---- the client


async def test_a_login_is_verified(light: FakeTwinkly) -> None:
    async with TwinklyClient(LOOPBACK) as client:
        await client.log_in()
        assert light.paths_asked[-2:] == ["login", "verify"]
        assert (await client.read_state()).mode == "movie"


async def test_a_redirect_is_a_refusal_and_not_followed(light: FakeTwinkly) -> None:
    """It could take the token to another host."""
    async with TwinklyClient(LOOPBACK) as client:
        await client.log_in()
        light.redirects = {"led/mode": "elsewhere"}
        with pytest.raises(RequestRefused, match="302"):
            await client.set_mode("rt")
        with pytest.raises(RequestRefused, match="302"):
            await client.read_state()
    assert "elsewhere" not in light.paths_asked


@pytest.mark.parametrize(
    "trouble", ["no answer", "an error that quotes it", "not JSON"]
)
async def test_an_error_does_not_lead_to_the_token(
    monkeypatch: pytest.MonkeyPatch, light: FakeTwinkly, trouble: str
) -> None:
    def quote_the_token(path: str, asked: dict[str, str] | None) -> dict[str, object]:
        return {"code": light._token}

    async with TwinklyClient(LOOPBACK) as client:
        await client.log_in()
        token = client.login.token
        if trouble == "no answer":
            light.is_reachable = False
        elif trouble == "an error that quotes it":
            quoting = aiohttp.ClientError(token)
            monkeypatch.setattr(client._http, "request", Mock(side_effect=quoting))
        else:
            monkeypatch.setattr(light, "reply", quote_the_token)
        with pytest.raises(TwinklyError) as failed:
            await client.read_state()
    # As a log or a crash report would show it, causes included.
    shown = "".join(traceback.format_exception(failed.value))
    assert token not in shown
    assert failed.value.__cause__ is None
    assert failed.value.__suppress_context__


async def test_a_light_that_hangs_is_given_up_on(
    monkeypatch: pytest.MonkeyPatch, light: FakeTwinkly
) -> None:
    monkeypatch.setattr(twinkly_client, "REQUEST_TIMEOUT_S", 0.2)
    light.hangs_on = {"gestalt"}
    async with TwinklyClient(LOOPBACK) as client:
        with pytest.raises(NoAnswer, match="TimeoutError"):
            await client._ask("gestalt", twinkly_client.GESTALT_REPLY, timeout_s=0.2)


async def test_a_refusal_in_a_good_reply_is_one(light: FakeTwinkly) -> None:
    light.mode_codes = {"rt": 1104}
    async with TwinklyClient(LOOPBACK) as client:
        await client.log_in()
        with pytest.raises(RequestRefused, match="1104"):
            await client.set_mode("rt")


async def test_the_token_stands_in_no_error_and_no_log(
    monkeypatch: pytest.MonkeyPatch,
    light: FakeTwinkly,
    frames: Frames,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async with TwinklyClient(LOOPBACK) as client:
        await client.log_in()
        login = client.login
        assert login.token not in repr(login)
        assert repr(login.frame_token) not in repr(login)

    unusable = "SeCrEtToKeN"

    usual_reply = light.reply

    def with_a_bad_token(path: str, asked: dict[str, str] | None) -> dict[str, object]:
        answer = usual_reply(path, asked)
        return (
            answer | {"authentication_token": unusable} if path == "login" else answer
        )

    with caplog.at_level(logging.DEBUG):
        async with running(lamp()) as device:
            token = light._token
            device.flush(np.zeros((4, 3)))
        assert token not in caplog.text
        monkeypatch.setattr(light, "reply", with_a_bad_token)
        async with TwinklyClient(LOOPBACK) as client:
            with pytest.raises(OddAnswer, match="token that can't be used") as refused:
                await client.log_in()
        assert unusable not in repr(refused.value)
        assert refused.value.__suppress_context__
        assert unusable not in caplog.text
