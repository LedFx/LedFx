"""PUT and DELETE /api/v2/devices/{device_id}/test-pattern over the real
DeviceManager and VirtualManager: what the device is sent."""

import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import suppress
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.configuration.fields import DeviceIdStr, VirtualIdStr
from ledfx.devices import Device
from ledfx.devices.dummy import NoOutput
from tests.api_v2.virtuals_client import Client, core_of, expect_problem
from tests.test_utilities.device_core import core_on_a_fake_network
from tests.test_utilities.device_output import wait_until
from tests.test_utilities.virtuals_core import cfg

D = "/api/v2/devices"
DESK = "dev_desk000000"
LAMP = "dev_1amp000000"
ATTIC = "dev_att1c00000"
DESK_LIGHT = VirtualIdStr("vrt_desk000000")

BLACK = (0, 0, 0)
RED = (255, 0, 0)
GREEN = (0, 255, 0)
WHITE = (255, 255, 255)
RED_PART = {"start": 1, "end": 2, "color": "#ff0000"}

CONFIG: dict[str, object] = {
    "devices": [
        # Its light runs.
        {"id": DESK, "type": "dummy", "config": {"name": "Desk", "pixel_count": 5}},
        # Nothing runs on it, so it is off.
        {"id": LAMP, "type": "dummy", "config": {"name": "Lamp", "pixel_count": 4}},
        {
            "id": ATTIC,
            "type": "ddp",
            "config": {
                "name": "Attic",
                "ip_address": "gone.invalid",
                "pixel_count": 4,
            },
        },
    ],
    "virtuals": [
        {
            "id": DESK_LIGHT,
            "is_device": DESK,
            "config": {"name": "Desk"},
            "segments": [[DESK, 0, 4, False]],
            "effect": {"type": "single_color", "config": {}},
        },
    ],
}


@pytest.fixture
async def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    async with core_on_a_fake_network(monkeypatch, CONFIG) as core:
        yield core


@pytest.fixture(autouse=True)
def sent(monkeypatch: pytest.MonkeyPatch) -> list[NDArray[np.float64]]:
    """The frames that the dummy devices were sent."""
    frames: list[NDArray[np.float64]] = []

    def record(_output: NoOutput, frame: NDArray[np.float64]) -> None:
        frames.append(frame.copy())

    monkeypatch.setattr(NoOutput, "send", record)
    monkeypatch.setattr("ledfx.device_patterns.RESEND_S", 0.01)
    return frames


def colours(frame: NDArray[np.float64]) -> list[tuple[int, ...]]:
    return [tuple(int(channel) for channel in pixel) for pixel in frame]


def device_of(client: Client, device_id: str) -> Device:
    device = core_of(client).devices.get_or_raise(DeviceIdStr(device_id))
    assert isinstance(device, Device)
    return device


def draw(client: Client, colour: tuple[int, int, int]) -> None:
    """The desk's light draws one frame, as its render thread does."""
    light = core_of(client).virtuals.get_or_raise(DESK_LIGHT)
    light.flush(np.full((light.pixel_count, 3), colour, dtype=float))


async def put(
    client: Client, device_id: str, *parts: object, duration_s: float = 60
) -> None:
    pattern = {"parts": list(parts), "duration_s": duration_s}
    resp = await client.put(f"{D}/{device_id}/test-pattern", json=pattern)
    assert resp.status == 200, await resp.text()
    assert await resp.json() == pattern


async def expect_shown(
    sent: list[NDArray[np.float64]], shown: Sequence[tuple[int, ...]]
) -> None:
    """The device is sent these colours soon: a pattern goes out on another
    thread, again and again."""
    with suppress(TimeoutError):  # then the assert says what it was sent
        await wait_until(lambda: bool(sent) and colours(sent[-1]) == shown)
    assert [colours(frame) for frame in sent[-1:]] == [shown]


async def end(client: Client, device_id: str) -> None:
    resp = await client.delete(f"{D}/{device_id}/test-pattern")
    assert resp.status == 204, await resp.text()


async def test_the_parts_show_and_the_rest_is_black(
    v2_client: Client, sent: list[NDArray[np.float64]]
) -> None:
    """start and end are inclusive, and a later part covers an earlier one."""
    await put(
        v2_client,
        DESK,
        {"start": 0, "end": 2, "color": "#ff0000"},
        {"start": 2, "end": 2, "color": "#00ff00"},
    )
    await expect_shown(sent, [RED, RED, GREEN, BLACK, BLACK])

    await put(v2_client, DESK)
    await expect_shown(sent, [BLACK] * 5)


async def test_pixels_are_numbered_as_in_segments(
    v2_client: Client, sent: list[NDArray[np.float64]]
) -> None:
    """The device's center_offset turns the strip for both."""
    resp = await v2_client.patch(f"{D}/{DESK}", json={"config": {"center_offset": 1}})
    assert resp.status == 200, await resp.text()
    await put(v2_client, DESK, {"start": 0, "end": 0, "color": "#ff0000"})
    await expect_shown(sent, [BLACK, RED, BLACK, BLACK, BLACK])


async def test_it_covers_what_runs_on_the_device(
    v2_client: Client, sent: list[NDArray[np.float64]]
) -> None:
    await put(v2_client, DESK, RED_PART)
    sent.clear()

    draw(v2_client, WHITE)
    assert colours(sent[-1]) == [BLACK, RED, RED, BLACK, BLACK]

    # What was drawn last shows at once: while LedFx is paused nothing draws.
    await end(v2_client, DESK)
    assert colours(sent[-1]) == [WHITE] * 5
    draw(v2_client, GREEN)
    assert colours(sent[-1]) == [GREEN] * 5


@pytest.mark.parametrize("paused", [False, True])
async def test_it_is_sent_again_and_again(
    v2_client: Client, sent: list[NDArray[np.float64]], paused: bool
) -> None:
    """A WLED goes back to its own effect when nothing comes. The lamp has no
    light that would send, nor does a light while LedFx is paused."""
    core_of(v2_client).virtuals.set_paused(paused)
    for device_id in (LAMP, DESK):
        await put(v2_client, device_id, RED_PART)
        sent.clear()
        await wait_until(lambda: len(sent) > 2)
        assert colours(sent[-1])[:3] == [BLACK, RED, RED]
        await end(v2_client, device_id)


async def test_a_device_nothing_runs_on_is_on_for_as_long(
    v2_client: Client, sent: list[NDArray[np.float64]]
) -> None:
    lamp = device_of(v2_client, LAMP)
    assert not lamp.is_active()
    await put(v2_client, LAMP, RED_PART)
    # Something else stops: the devices in no use turn off then.
    core_of(v2_client).virtuals.set_runtime_active(DESK_LIGHT, False)
    assert lamp.is_active()

    await end(v2_client, LAMP)

    assert colours(sent[-1]) == [BLACK] * 4
    assert not lamp.is_active()
    await end(v2_client, LAMP)  # nothing shows: still a 204


async def test_a_light_that_stops_under_it_leaves_it(
    v2_client: Client, sent: list[NDArray[np.float64]]
) -> None:
    await put(v2_client, DESK, RED_PART)
    core_of(v2_client).virtuals.set_runtime_active(DESK_LIGHT, False)
    sent.clear()
    await expect_shown(sent, [BLACK, RED, RED, BLACK, BLACK])

    await end(v2_client, DESK)
    assert colours(sent[-1]) == [BLACK] * 5
    assert not device_of(v2_client, DESK).is_active()


async def test_a_light_that_starts_under_it_shows_after_it(
    v2_client: Client, sent: list[NDArray[np.float64]]
) -> None:
    core_of(v2_client).virtuals.set_runtime_active(DESK_LIGHT, False)
    await put(v2_client, DESK, RED_PART)
    core_of(v2_client).virtuals.set_effect(DESK_LIGHT, "single_color", cfg({}))
    draw(v2_client, WHITE)
    assert colours(sent[-1]) == [BLACK, RED, RED, BLACK, BLACK]

    await end(v2_client, DESK)
    assert device_of(v2_client, DESK).is_active()
    assert colours(sent[-1]) == [WHITE] * 5


async def test_it_ends_by_itself_unless_it_is_sent_again(
    v2_client: Client, sent: list[NDArray[np.float64]]
) -> None:
    await put(v2_client, LAMP, RED_PART, duration_s=1)
    await put(v2_client, LAMP, RED_PART, duration_s=60)
    sent.clear()
    await asyncio.sleep(1.1)  # past the end of the first
    await expect_shown(sent, [BLACK, RED, RED, BLACK])
    assert {tuple(colours(frame)) for frame in sent} == {(BLACK, RED, RED, BLACK)}

    await put(v2_client, LAMP, RED_PART, duration_s=1)

    await expect_shown(sent, [BLACK] * 4)
    assert not device_of(v2_client, LAMP).is_active()


async def test_it_follows_the_global_brightness(
    v2_client: Client, sent: list[NDArray[np.float64]]
) -> None:
    core = core_of(v2_client)
    core.config.global_brightness = 0.2
    await put(v2_client, LAMP, RED_PART)
    await expect_shown(sent, [BLACK, (51, 0, 0), (51, 0, 0), BLACK])
    core.config.global_brightness = 0
    await expect_shown(sent, [BLACK] * 4)


async def test_it_follows_the_number_of_pixels(
    v2_client: Client, sent: list[NDArray[np.float64]]
) -> None:
    await put(v2_client, DESK, RED_PART)
    for count, shown in ((2, [BLACK, RED]), (4, [BLACK, RED, RED, BLACK])):
        resp = await v2_client.patch(
            f"{D}/{DESK}", json={"config": {"pixel_count": count}}
        )
        assert resp.status == 200, await resp.text()
        await expect_shown(sent, shown)


async def test_no_frame_has_the_old_number_of_pixels(
    v2_client: Client,
    sent: list[NDArray[np.float64]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The light draws at once, and the pattern is made anew a moment later."""
    monkeypatch.setattr("ledfx.device_patterns.RESEND_S", 60)
    await put(v2_client, DESK, RED_PART)
    await expect_shown(sent, [BLACK, RED, RED, BLACK, BLACK])
    sent.clear()
    resp = await v2_client.patch(f"{D}/{DESK}", json={"config": {"pixel_count": 3}})
    assert resp.status == 200, await resp.text()
    draw(v2_client, WHITE)
    assert colours(sent[-1]) == [WHITE] * 3


@pytest.mark.parametrize(
    ("part", "loc"),
    [
        ({"start": 1, "end": 4, "color": "red"}, "end"),
        ({"start": 4, "end": 4, "color": "red"}, "start"),
        ({"start": 2, "end": 1, "color": "red"}, "start"),
        ({"start": -1, "end": 1, "color": "red"}, "start"),
        ({"start": 0, "end": 1, "color": "reddish"}, "color"),
        ({"start": 0, "end": 1}, "color"),
    ],
)
async def test_a_part_it_can_not_show_is_a_422(
    v2_client: Client,
    sent: list[NDArray[np.float64]],
    part: dict[str, object],
    loc: str,
) -> None:
    resp = await v2_client.put(
        f"{D}/{LAMP}/test-pattern", json={"parts": [RED_PART, part]}
    )
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "parts", 1, loc]
    assert not device_of(v2_client, LAMP).is_active()
    assert not sent


@pytest.mark.parametrize("duration_s", [0, 0.5, 3601])
async def test_a_duration_out_of_range_is_a_422(
    v2_client: Client, duration_s: float
) -> None:
    resp = await v2_client.put(
        f"{D}/{LAMP}/test-pattern", json={"parts": [], "duration_s": duration_s}
    )
    body = await expect_problem(resp, 422, "validation")
    assert body["errors"][0]["loc"] == ["body", "duration_s"]


async def test_an_offline_device_is_a_503(v2_client: Client) -> None:
    resp = await v2_client.put(f"{D}/{ATTIC}/test-pattern", json={"parts": []})
    body = await expect_problem(resp, 503, "unavailable")
    assert body["message"] == {
        "key": "address_not_found",
        "params": {"address": "gone.invalid"},
    }
    assert not device_of(v2_client, ATTIC).is_active()


async def test_it_ends_with_its_device(
    v2_client: Client, sent: list[NDArray[np.float64]]
) -> None:
    await put(v2_client, LAMP, RED_PART)
    assert (await v2_client.delete(f"{D}/{LAMP}")).status == 204
    assert colours(sent[-1]) == [BLACK] * 4
    sent.clear()
    await asyncio.sleep(0.05)
    assert not sent
