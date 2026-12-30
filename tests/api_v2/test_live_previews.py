"""The previews of virtuals, devices and drafts over the websocket."""

import asyncio
import struct
from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import numpy as np
import pytest
from aiohttp import WSMsgType

from ledfx.configuration.fields import DeviceId, VirtualId
from ledfx.effect_builder.description import read_description
from ledfx.effect_builder.screen import Shape
from ledfx.events import LedFxShutdownEvent
from ledfx.preview import PreviewKind, PreviewSampler
from ledfx.virtuals import Virtual
from tests.api_v2.live_client import LiveClient, greeted
from tests.api_v2.virtuals_client import IDS, NO_DEVICE, NO_VIRTUAL, Client
from tests.test_utilities.virtuals_core import deliver_events, running_core
from tests.test_utilities.waiting import until

PATH = "/api/v2/websocket"
HEADER = struct.Struct("<BBHHHI")


@pytest.fixture
async def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    for core in running_core(monkeypatch, IDS):
        deliver_events(core)
        core.preview_sampler = PreviewSampler(core)
        yield core
        for draft in core.drafts.all():
            core.drafts.end(draft.id)


@pytest.fixture
async def live(v2_client: Client, v2_ledfx: MagicMock) -> AsyncIterator[LiveClient]:
    client = await greeted(await v2_client.ws_connect(PATH))
    yield client
    v2_ledfx.events.fire_event(LedFxShutdownEvent())


def render(ledfx: MagicMock, color: int, rows: int = 1, count: int = 50) -> None:
    """What dj bird's render thread does with a frame it made."""
    ledfx.preview_sampler.submit(
        PreviewKind.VIRTUAL, IDS.bird, np.full((count, 3), color, float), rows
    )


async def receive_frame(live: LiveClient) -> tuple[tuple[int, ...], bytes]:
    """The header and the data of a binary message."""
    message = await live.socket.receive(timeout=5)
    assert message.type is WSMsgType.BINARY, message
    return HEADER.unpack_from(message.data), message.data[HEADER.size :]


async def test_a_virtuals_frames_come_as_binary_messages(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    answer = await live.ask("subscribe_virtual_preview", 2**32 - 1, virtual_id=IDS.bird)
    assert answer == {"type": "ok", "id": 2**32 - 1, "fps": 30}

    render(v2_ledfx, 9, rows=5)

    header, rgb = await receive_frame(live)
    assert header == (1, 0, 5, 10, 0, 2**32 - 1)
    assert rgb == bytes([9]) * 150


async def test_the_bytes_of_kind_1_never_change(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    """If this fails, don't change what it expects: clients read these bytes.
    Another layout needs a kind of its own."""
    await live.ask("subscribe_virtual_preview", 0x01020304, virtual_id=IDS.bird)
    pixels = np.arange(10.0, 28.0).reshape(6, 3)
    v2_ledfx.preview_sampler.submit(PreviewKind.VIRTUAL, IDS.bird, pixels, 2)

    message = await live.socket.receive(timeout=5)

    assert message.data == bytes(
        [
            *(1, 0),  # the kind, and a reserved byte
            *(2, 0),  # rows
            *(3, 0),  # columns
            *(0, 0),  # reserved
            *(4, 3, 2, 1),  # the id
            *(10, 11, 12, 13, 14, 15, 16, 17, 18),  # a row: red, green, blue, red ...
            *(19, 20, 21, 22, 23, 24, 25, 26, 27),
        ]
    )


async def test_a_device_shows_what_it_sent(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    await live.ask(
        "subscribe_device_preview", 1, device_id=IDS.matrix_device, max_pixels=16
    )
    v2_ledfx.virtuals.set_device_rows(DeviceId(IDS.matrix_device), 8)

    v2_ledfx.preview_sampler.submit_device(IDS.matrix_device, np.full((64, 3), 7.0))

    header, rgb = await receive_frame(live)
    assert header == (1, 0, 4, 4, 0, 1)
    assert rgb == bytes([7]) * 48


async def test_a_device_comes_in_the_rows_that_are_asked_for(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    """In one row it has every pixel, also those that don't fill the rows of its
    own virtual."""
    v2_ledfx.virtuals.set_device_rows(DeviceId(IDS.matrix_device), 5)
    for message_id, rows in enumerate((None, 1, 8)):
        await live.ask(
            "subscribe_device_preview",
            message_id,
            device_id=IDS.matrix_device,
            rows=rows,
        )
    pixels = np.repeat(np.arange(64.0), 3).reshape(64, 3)

    v2_ledfx.preview_sampler.submit_device(IDS.matrix_device, pixels)

    shapes = {}
    for _ in range(3):
        header, rgb = await receive_frame(live)
        shapes[header[-1]] = (header[2], header[3], rgb[-1])
    assert shapes == {0: (5, 12, 59), 1: (1, 64, 63), 2: (8, 8, 63)}


async def test_two_previews_of_one_light_each_have_their_size(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    await live.ask("subscribe_virtual_preview", 1, virtual_id=IDS.bird)
    await live.ask("subscribe_virtual_preview", 2, virtual_id=IDS.bird, max_pixels=10)
    render(v2_ledfx, 1)
    sizes = {}
    for _ in range(2):
        header, rgb = await receive_frame(live)
        sizes[header[-1]] = (header[2], header[3], len(rgb))
    assert sizes == {1: (1, 50, 150), 2: (1, 10, 30)}


async def test_the_same_id_again_changes_the_size(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    await live.ask("subscribe_virtual_preview", 1, virtual_id=IDS.bird)
    await live.ask("subscribe_virtual_preview", 1, virtual_id=IDS.bird, max_pixels=5)
    render(v2_ledfx, 1)
    header, _ = await receive_frame(live)
    assert header[3] == 5
    await live.expect_nothing_more()


@pytest.mark.parametrize(
    ("message_type", "message", "status", "loc"),
    [
        ("subscribe_virtual_preview", {"virtual_id": NO_VIRTUAL}, 404, None),
        ("subscribe_draft_preview", {"draft_id": "drf_0000000000"}, 404, None),
        ("subscribe_device_preview", {"device_id": NO_DEVICE}, 404, None),
        ("subscribe_virtual_preview", {}, 422, ["virtual_id"]),
        (
            "subscribe_device_preview",
            {"device_id": IDS.matrix_device, "rows": 0},
            422,
            ["rows"],
        ),
        *(
            (
                "subscribe_virtual_preview",
                {"virtual_id": IDS.bird, field: value},
                422,
                [field],
            )
            for field, value in [
                ("fps", 0),
                ("fps", 121),
                ("fps", 29.5),
                ("max_pixels", 0),
                ("max_pixels", 2**24 + 1),
            ]
        ),
    ],
)
async def test_a_wrong_preview_is_refused(
    live: LiveClient,
    v2_ledfx: MagicMock,
    message_type: str,
    message: dict[str, object],
    status: int,
    loc: list[str] | None,
) -> None:
    answer = await live.ask(message_type, 1, **message)
    problem = answer["problem"]
    assert isinstance(problem, dict)
    assert problem["status"] == status
    assert loc is None or problem["errors"][0]["loc"] == loc
    assert not v2_ledfx.preview_sampler.wants_virtual(IDS.bird)


async def test_the_settings_cap_is_in_the_answer_and_holds_at_once(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    v2_ledfx.config.preview_max_fps = 20
    answer = await live.ask("subscribe_virtual_preview", 1, virtual_id=IDS.bird, fps=60)
    assert answer["fps"] == 20
    answer = await live.ask("subscribe_virtual_preview", 1, virtual_id=IDS.bird, fps=5)
    assert answer["fps"] == 5
    await live.ask("subscribe_virtual_preview", 1, virtual_id=IDS.bird, fps=60)

    v2_ledfx.config.preview_max_fps = 1
    for color in (1, 2):
        render(v2_ledfx, color)
        await asyncio.sleep(0.1)
    _, rgb = await receive_frame(live)
    assert rgb[0] == 1
    await live.expect_nothing_more()  # the second waits for its turn


async def test_the_answer_says_no_more_than_the_light_is_drawn_at(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    v2_ledfx.config.preview_max_fps = 120
    strip = v2_ledfx.devices.get(IDS.strip)
    answers = {}
    for refresh_rate in (125, 62):
        strip.max_refresh_rate = refresh_rate
        v2_ledfx.virtuals.get(IDS.bird).invalidate_cached_props()
        for name, light in [
            ("subscribe_virtual_preview", {"virtual_id": IDS.bird}),
            ("subscribe_device_preview", {"device_id": IDS.strip}),
        ]:
            answer = await live.ask(name, 1, **light, fps=120)
            answers[name, refresh_rate] = answer["fps"]
    assert answers == {
        ("subscribe_virtual_preview", 125): 120,
        ("subscribe_device_preview", 125): 120,
        ("subscribe_virtual_preview", 62): 60,
        ("subscribe_device_preview", 62): 60,
    }


async def test_a_large_matrix_comes_whole_or_at_the_size_asked_for(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    await live.ask("subscribe_virtual_preview", 1, virtual_id=IDS.bird)
    await live.ask(
        "subscribe_virtual_preview", 2, virtual_id=IDS.bird, max_pixels=300 * 300
    )
    render(v2_ledfx, 1, rows=512, count=512 * 512)
    sizes = {}
    for _ in range(2):
        header, rgb = await receive_frame(live)
        sizes[header[-1]] = (header[2], header[3], len(rgb))
    # v1 has at most 64 on a side.
    assert sizes == {1: (512, 512, 786432), 2: (300, 300, 270000)}


@pytest.mark.parametrize("ends", ["close", "gone"])
async def test_an_ended_preview_costs_nothing_more(
    live: LiveClient, v2_ledfx: MagicMock, ends: str
) -> None:
    await live.ask("subscribe_virtual_preview", 1, virtual_id=IDS.bird)
    assert v2_ledfx.preview_sampler.wants_virtual(IDS.bird)
    if ends == "close":
        await live.ask("close", 1)
    else:
        await live.socket.close()
    await until(lambda: not v2_ledfx.preview_sampler.wants_virtual(IDS.bird))


def shown(ledfx: MagicMock, color: int) -> Virtual:
    """dj bird, which showed this color with the last frame it sent."""
    virtual: Virtual = ledfx.virtuals.get_or_raise(VirtualId(IDS.bird))
    virtual._fire_update_event(np.full((virtual.pixel_count, 3), color, float))
    return virtual


async def test_a_new_preview_starts_with_what_the_virtual_shows(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    virtual = shown(v2_ledfx, 9)
    # A paused virtual is still drawn, but these frames go nowhere.
    v2_ledfx.virtuals.set_paused(True)
    virtual.assembled_frame = np.full((virtual.pixel_count, 3), 200.0)

    answer = await live.ask(
        "subscribe_virtual_preview", 1, virtual_id=IDS.bird, max_pixels=10
    )
    header, rgb = await receive_frame(live)

    assert answer["type"] == "ok"
    assert header == (1, 0, 1, 10, 0, 1)
    assert rgb == bytes([9]) * 30
    await live.expect_nothing_more()


async def test_a_new_preview_starts_with_what_the_device_shows(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    v2_ledfx.devices.get(IDS.matrix_device).shown = np.full((64, 3), 7.0)
    v2_ledfx.virtuals.set_device_rows(DeviceId(IDS.matrix_device), 8)

    await live.ask("subscribe_device_preview", 1, device_id=IDS.matrix_device)

    header, rgb = await receive_frame(live)
    assert header == (1, 0, 8, 8, 0, 1)
    assert rgb == bytes([7]) * 192


async def test_a_new_preview_shows_black_when_the_light_went_dark(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    virtual = shown(v2_ledfx, 9)
    v2_ledfx.config.flush_on_deactivate = True
    virtual.active = False

    await live.ask("subscribe_virtual_preview", 1, virtual_id=IDS.bird)

    _, rgb = await receive_frame(live)
    assert not any(rgb)


async def test_a_new_preview_of_what_was_never_drawn_waits(live: LiveClient) -> None:
    await live.ask("subscribe_virtual_preview", 1, virtual_id=IDS.bird)
    await live.ask("subscribe_device_preview", 2, device_id=IDS.matrix_device)
    await live.expect_nothing_more()


async def test_a_draft_shows_without_a_light_until_it_ends(
    live: LiveClient, v2_ledfx: MagicMock
) -> None:
    red = {"id": "a", "type": "solid", "params": {"color": "#ff0000"}}
    description = read_description({"version": 1, "nodes": [red], "output": "a"})
    drafts = v2_ledfx.drafts
    shape = Shape(pixel_count=400, rows=20)
    draft = await drafts.create(description, duration_s=60, shape=shape)

    answer = await live.ask(
        "subscribe_draft_preview", 7, draft_id=draft.id, max_pixels=100, fps=120
    )
    assert answer == {"type": "ok", "id": 7, "fps": 60}
    header, rgb = await receive_frame(live)
    assert header == (1, 0, 10, 10, 0, 7)
    assert rgb == bytes([255, 0, 0]) * 100

    drafts.end(draft.id)
    assert not v2_ledfx.preview_sampler.wants_draft(draft.id)
    # The thread that draws can hand in a last frame late.
    late = np.full((400, 3), (0.0, 0.0, 255.0))
    v2_ledfx.preview_sampler.submit(PreviewKind.DRAFT, draft.id, late, 20)
    # What it drew before may have been on its way when the draft ended.
    await live.send("nonsense", 8)
    while (message := await live.socket.receive(timeout=5)).type is WSMsgType.BINARY:
        assert message.data[HEADER.size :] == rgb
    assert message.type is WSMsgType.TEXT, message
    await asyncio.sleep(0.1)  # it would draw six more
    assert await live.ask("close", 7) == {"type": "ok", "id": 7, "fps": None}
