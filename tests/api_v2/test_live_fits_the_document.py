"""Everything that LedFx sends and takes over the v2 websocket fits its AsyncAPI
document: a client's types are made from that."""

import json
import logging
import struct
from collections.abc import AsyncIterator, Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass
from typing import Literal
from unittest.mock import MagicMock

import numpy as np
import pytest
from aiohttp import WSMsgType
from jsonschema import Draft7Validator

from ledfx.api.v2.core.live import (
    BoundHandler,
    LiveMessages,
    LiveRouter,
    discover_live_routers,
)
from ledfx.api.v2.core.registry import build_standalone_asyncapi
from ledfx.api.v2.models.live import ClientMessage, Ok
from ledfx.api.websocket import WebsocketConnection
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.jsonshape import as_dict, as_list
from ledfx.configuration.models import IntegrationEntry
from ledfx.devices.wled import WLEDDevice
from ledfx.devices.wled_reports import WledReports
from ledfx.effect_builder.description import read_description
from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.screen import Shape
from ledfx.events import (
    ClientBroadcastEvent,
    LedFxShutdownEvent,
    Resource,
    ResourceChangedEvent,
)
from ledfx.frame_times import FrameTimer
from ledfx.integrations import IntegrationManager
from ledfx.integrations.dmx_input import DMXInput
from ledfx.integrations.osc_control import OSCControl
from ledfx.log_queue import LogQueue
from ledfx.osc_messages import OscMessage
from ledfx.preview import PreviewKind, PreviewSampler
from ledfx.signals import SignalWatchers
from ledfx.song_parts import SongParts
from ledfx.spectrum import Spectrum
from ledfx.utils import WLED
from tests.api_v2.live_client import Json, LiveClient
from tests.api_v2.test_live_diagnostics import ROOM, WALL, draw_a_second
from tests.api_v2.virtuals_client import IDS, NO_VIRTUAL, Client
from tests.test_utilities.device_context import device_context
from tests.test_utilities.virtuals_core import (
    add_virtual,
    deliver_events,
    running_core,
)

DESK = "int_desk000000"
PHONE = "int_ph0ne00000"
DRAFT = "drf_0000000001"
DOCUMENT = build_standalone_asyncapi()
MESSAGES = as_dict(as_dict(DOCUMENT["components"])["messages"])
OPERATIONS = as_dict(DOCUMENT["operations"])
HANDLERS = LiveMessages(discover_live_routers()).handlers
STRUCT_CODES = {"uint8": "B", "uint16": "H", "uint32": "I", "float32": "f"}


def nothing(core: MagicMock) -> None:
    pass


@dataclass(frozen=True)
class Case:
    """A message that a client can send, without its type and id, and what
    makes LedFx send all that the message opens."""

    fields: Json
    happens: Callable[[MagicMock], None] = nothing
    # A message that LedFx takes before this one, if it needs one.
    first: Json | None = None


def a_virtual_changes(core: MagicMock) -> None:
    core.events.fire_event(ResourceChangedEvent(Resource.VIRTUAL, VirtualId("a")))


def a_virtual_is_drawn(core: MagicMock) -> None:
    frame = np.full((50, 3), 9.0)
    core.preview_sampler.submit(PreviewKind.VIRTUAL, IDS.bird, frame, 5)


def a_device_is_sent_to(core: MagicMock) -> None:
    core.preview_sampler.submit_device(IDS.matrix_device, np.full((64, 3), 9.0))


def a_second_is_drawn(core: MagicMock) -> None:
    draw_a_second(core, ROOM, sends_frames=True)


def the_sound_is_read(core: MagicMock) -> None:
    levels, frequencies = np.array([0.0, 0.5, 1.5]), np.array([20, 400, 15000])
    core.spectrum.send(core.spectrum.take_due(), levels, frequencies)


def what_can_be_followed_is_heard(core: MagicMock) -> None:
    [watcher] = core.signals._watchers
    watcher.on_signals(Signals({"bass": 0.5}, {"kick": 3}, np.zeros(0, np.float32)))


def something_is_logged(core: MagicMock) -> None:
    core.log_queue.handle(
        logging.LogRecord("ledfx", logging.INFO, __file__, 1, "Hi", None, None)
    )


def another_client_writes(core: MagicMock) -> None:
    [(client_id, _)] = WebsocketConnection.client_metadata.items()
    core.events.fire_event(
        ClientBroadcastEvent(
            broadcast_type="custom",
            broadcast_id="b-1",
            sender_uuid="another",
            sender_name="Wall",
            sender_type="display",
            target_uuids=[client_id],
            payload={"scene": "Sunset"},
        )
    )


def somebody_moves_a_fader(core: MagicMock) -> None:
    phone = core.integrations.get_of_type(PHONE, OSCControl)
    phone.take(OscMessage("/1/fader2", 0.5))


TABLET: Json = {"name": "Tablet", "client_type": "display"}


# One for each message type of a client. A new one needs a case here, which
# makes LedFx send everything that its handler names in ``sends``.
CASES = {
    "close": Case({}),
    "join_clients": Case(TABLET, another_client_writes),
    "open_sound_stream": Case({"name": "Tablet", "sample_rate": 48000}),
    "open_picture_stream": Case({"name": "Visualizer"}),
    "send_client_message": Case(
        {
            "topic": "custom",
            "to": {"mode": "names", "names": ["Tablet"]},
            "payload": {"scene": "Sunset"},
        },
        first={"type": "join_clients", "id": 1, **TABLET},
    ),
    "subscribe_audio_level": Case({}),  # LedFx answers at once
    "subscribe_changes": Case({"resources": ["virtual"]}, a_virtual_changes),
    "subscribe_controls": Case({}, somebody_moves_a_fader),
    "subscribe_device_preview": Case(
        {"device_id": IDS.matrix_device}, a_device_is_sent_to
    ),
    "subscribe_dmx": Case({"integration_id": DESK}),  # LedFx answers at once
    "subscribe_draft_preview": Case({"draft_id": DRAFT}),  # it is drawn at once
    "subscribe_log": Case({}, something_is_logged),
    "subscribe_osc": Case({"integration_id": PHONE}),  # LedFx answers at once
    "subscribe_signals": Case({"fps": 60}, what_can_be_followed_is_heard),
    "subscribe_song_part": Case({}),  # LedFx answers at once
    "subscribe_spectrum": Case({"fps": 60}, the_sound_is_read),
    "subscribe_virtual_diagnostics": Case({"virtual_id": ROOM}, a_second_is_drawn),
    "subscribe_virtual_preview": Case(
        {"virtual_id": IDS.bird, "max_pixels": 20, "fps": 60}, a_virtual_is_drawn
    ),
}


def without_a_case(handlers: Iterable[BoundHandler]) -> set[str]:
    return {handler.message_type for handler in handlers} - set(CASES)


@pytest.fixture
async def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    async def get_info(wled: WLED) -> object:
        wifi = {"rssi": -61, "signal": 78}
        return {"ver": "0.15.3", "leds": {"fps": 55, "count": 30}, "wifi": wifi}

    monkeypatch.setattr(WLED, "get_info", get_info)
    for core in running_core(monkeypatch, IDS):
        deliver_events(core)
        core.preview_sampler = PreviewSampler(core)
        core.frame_timer = FrameTimer(core.loop)
        core.wled_reports = WledReports(core.loop)
        core.spectrum = Spectrum(core)
        core.signals = SignalWatchers(core)
        core.song_parts = SongParts(core)
        core.log_queue = LogQueue(core.loop)
        wall = WLEDDevice(
            device_context(),
            WLEDDevice.Config.model_validate(
                {"name": "wall", "ip_address": "192.0.2.1", "pixel_count": 30}
            ),
        )
        wall._id = WALL
        core.devices._objects[WALL] = wall
        add_virtual(core, ROOM, "Room", [[WALL, 0, 9, False]])
        core.config.integrations += [
            IntegrationEntry(id=DESK, type="dmx_input"),
            IntegrationEntry(id=PHONE, type="osc_control"),
        ]
        core.integrations = IntegrationManager(core)
        core.integrations.create_from_config(core.config.integrations)
        desk = core.integrations.get_of_type(DESK, DMXInput)
        desk._on_dmx("192.0.2.9", 1, bytes([10, 20]))
        phone = core.integrations.get_of_type(PHONE, OSCControl)
        phone.take(OscMessage("/1/fader1", 0.5))
        monkeypatch.setattr("ledfx.drafts.new_id", MagicMock(return_value=DRAFT))
        nothing_drawn = read_description({"version": 1, "nodes": [], "output": None})
        shape = Shape(pixel_count=10, rows=1)
        await core.drafts.create(nothing_drawn, duration_s=60, shape=shape)
        yield core
        core.drafts.end(DRAFT)


@pytest.fixture
async def live(v2_client: Client, v2_ledfx: MagicMock) -> AsyncIterator[LiveClient]:
    yield LiveClient(await v2_client.ws_connect("/api/v2/websocket"))
    v2_ledfx.events.fire_event(LedFxShutdownEvent())


def closed(document: dict[str, object]) -> dict[str, object]:
    """document, but no object may have a field that its schema does not name.
    The real one leaves that open, for the fields of a later LedFx."""
    document = deepcopy(document)
    schemas = as_dict(as_dict(document["components"])["schemas"])
    for schema in schemas.values():
        if "properties" in as_dict(schema):
            as_dict(schema).setdefault("additionalProperties", False)
    return document


CLOSED_DOCUMENT = closed(DOCUMENT)


def problems(message: str, value: object) -> list[str]:
    """How value differs from what the document says of this message."""
    payload = as_dict(as_dict(MESSAGES[message])["payload"])
    validator = Draft7Validator({**CLOSED_DOCUMENT, **payload})
    return [f"{e.json_path}: {e.message}" for e in validator.iter_errors(value)]


def named(operation: object) -> set[str]:
    """The keys of the messages of an operation, or of its reply."""
    refs = as_list(as_dict(operation).get("messages"))
    return {str(as_dict(ref)["$ref"]).rpartition("/")[2] for ref in refs}


async def receive(live: LiveClient, expected: set[str]) -> tuple[str, int | None]:
    """The next message from LedFx: its key in the document, and its id. It is
    one of those expected, and is as the document says."""
    received = await live.socket.receive(timeout=5)
    if received.type is WSMsgType.BINARY:
        return _read_binary(received.data, expected)
    assert received.type is WSMsgType.TEXT, received
    value = json.loads(received.data)
    [key] = [k for k in MESSAGES if as_dict(MESSAGES[k])["name"] == value["type"]]
    assert key in expected
    assert problems(key, value) == []
    return key, value.get("id")


def _read_binary(data: bytes, expected: set[str]) -> tuple[str, int]:
    """Read data as a client would that knows only the document."""
    kinds = {
        as_dict(message)["x-ledfx-binary-kind"]: key
        for key, message in MESSAGES.items()
        if "x-ledfx-binary-kind" in as_dict(message)
    }
    key = kinds[data[0]]
    assert key in expected
    message = as_dict(MESSAGES[key])
    header = as_dict(message["x-ledfx-binary-header"])
    assert header["byte_order"] == "little"
    length = header["length"]
    assert isinstance(length, int)
    rest = bytearray(data[:length])
    fields: dict[str, int] = {}
    for field in map(as_dict, as_list(header["fields"])):
        code, offset = "<" + STRUCT_CODES[str(field["type"])], field["offset"]
        assert isinstance(offset, int)
        [fields[str(field["name"])]] = struct.unpack_from(code, data, offset)
        rest[offset : offset + struct.calcsize(code)] = bytes(struct.calcsize(code))
    assert not any(rest), "a byte that no field has is not 0"

    content = as_dict(message["x-ledfx-binary-data"])
    values = content["values_per_cell"]
    assert isinstance(values, int)
    size = struct.calcsize(STRUCT_CODES[str(content["type"])])
    cells = fields["rows"] * fields["columns"]
    assert cells > 0
    assert len(data) == length + cells * values * size
    return key, fields["id"]


async def test_the_first_message_is_a_hello(live: LiveClient) -> None:
    assert await receive(live, named(OPERATIONS["hello"])) == ("Hello", None)


@pytest.mark.parametrize("handler", HANDLERS, ids=lambda h: h.message_type)
async def test_a_message_and_all_it_brings_fit(
    live: LiveClient, v2_ledfx: MagicMock, handler: BoundHandler
) -> None:
    await receive(live, {"Hello"})
    operation = as_dict(OPERATIONS[handler.message_type])
    case = CASES[handler.message_type]
    message = {"type": handler.message_type, "id": 7, **case.fields}
    [key] = named(operation)

    if case.first is not None:
        await live.socket.send_json(case.first)
        assert await receive(live, {"Ok"}) == ("Ok", 1)
    assert problems(key, message) == []
    await live.socket.send_json(message)
    answer = await receive(live, named(operation["reply"]))
    assert answer == ("Ok", 7)

    case.happens(v2_ledfx)
    to_come = named(OPERATIONS.get(f"{handler.message_type}.sends"))
    while to_come:
        key, id = await receive(live, to_come)
        assert id == 7
        to_come.remove(key)


@pytest.mark.parametrize("handler", HANDLERS, ids=lambda h: h.message_type)
@pytest.mark.parametrize("wrong", [{"surprise": 1}, {"id": -1}, {"id": "7"}])
async def test_what_the_document_does_not_allow_is_refused(
    live: LiveClient, handler: BoundHandler, wrong: Json
) -> None:
    await receive(live, {"Hello"})
    operation = as_dict(OPERATIONS[handler.message_type])
    fields = CASES[handler.message_type].fields
    message = {"type": handler.message_type, "id": 7, **fields, **wrong}
    [key] = named(operation)

    assert problems(key, message)
    await live.socket.send_json(message)
    assert (await receive(live, named(operation["reply"])))[0] == "Refused"


@pytest.mark.parametrize(
    ("sent", "id"),
    [
        ("{", None),
        ("[]", None),
        ('{"type": "nonsense", "id": 7}', 7),
        ('{"type": "close", "id": 7, "word": "' + "x" * 65_536 + '"}', 7),
        (
            json.dumps(
                {"type": "subscribe_virtual_preview", "id": 7, "virtual_id": NO_VIRTUAL}
            ),
            7,
        ),
        (b"binary", None),
    ],
    ids=["not JSON", "no object", "unknown type", "too large", "unknown id", "binary"],
)
async def test_every_kind_of_error_fits(
    live: LiveClient, sent: str | bytes, id: int | None
) -> None:
    await receive(live, {"Hello"})
    if isinstance(sent, bytes):
        await live.socket.send_bytes(sent)
    else:
        await live.socket.send_str(sent)
    assert await receive(live, {"Refused"}) == ("Refused", id)


def test_every_message_has_a_case() -> None:
    assert without_a_case(HANDLERS) == set(), "add what is missing to CASES"
    assert set(CASES) == {handler.message_type for handler in HANDLERS}


def test_a_new_message_without_a_case_is_found() -> None:
    class Sing(ClientMessage):
        """Sing."""

        type: Literal["sing"]

    router = LiveRouter(tag="songs")

    @router.on()
    def sing(message: Sing) -> Ok:
        return Ok(id=message.id)

    assert without_a_case(LiveMessages([router]).handlers) == {"sing"}


def test_a_field_that_the_document_does_not_name_is_found() -> None:
    assert problems("Ok", {"type": "ok", "id": 7, "fps": None}) == []
    assert problems("Ok", {"type": "ok", "id": 7, "fps": None, "speed": 1})
    assert problems("Ok", {"type": "ok", "id": 7})
