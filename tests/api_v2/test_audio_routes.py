"""GET /api/v2/audio/devices: the inputs, the choice and what LedFx hears."""

from collections.abc import Iterator, Mapping
from typing import NotRequired, TypedDict
from unittest.mock import MagicMock

import pytest

from ledfx import audio_devices
from ledfx.audio_inputs import AudioInput, input_id
from ledfx.configuration.models import AudioConfig
from ledfx.effects.audio import AudioInputSource, RefusedInput
from ledfx.messages import Message
from tests.api_v2.virtuals_client import Client, MessageJson, core_of
from tests.test_audio_input_choice import list_devices

URL = "/api/v2/audio/devices"
MIC = "Windows WASAPI: USB Microphone"
LINE = "Windows WASAPI: Line in"
PHONE = "WEB AUDIO: phone"
KITCHEN = "SENDSPIN: kitchen"
HALL = "SNAPCAST: hall"


class DeviceJson(TypedDict):
    id: str
    name: str
    kind: str
    host_api: str | None
    available: bool


class DevicesJson(TypedDict):
    message: NotRequired[MessageJson]
    items: list[DeviceJson]
    chosen_id: str | None
    active_id: str | None
    state: str
    reason: str | None
    beat_reason: str | None
    beat_reason_message: MessageJson | None


async def read(client: Client) -> DevicesJson:
    resp = await client.get(URL)
    assert resp.status == 200, await resp.text()
    body: DevicesJson = await resp.json()
    return body


def choose(core: MagicMock, audio: Mapping[str, object]) -> None:
    core.config.audio = AudioConfig.model_validate(dict(audio))


class FakeSource:
    """What the audio service asks its source for the status."""

    def __init__(self) -> None:
        self.problem: str | None = None
        self.refused_input: RefusedInput | None = None
        self.beat: Message | None = None

    def input_problem(self) -> str | None:
        return self.problem

    def beat_problem(self) -> Message | None:
        return self.beat

    def find_chosen_by(self, audio: AudioConfig) -> AudioInput | None:
        return audio_devices.find_stored_input(
            audio.audio_device_name, audio.audio_device_id, audio.audio_device
        )


@pytest.fixture
def source(v2_ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch) -> FakeSource:
    fake = FakeSource()
    monkeypatch.setattr(v2_ledfx.audio_service, "_source", fake)
    return fake


@pytest.fixture(autouse=True)
def closed(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """No stream is open before a test, nor after it."""
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", False)
    yield
    AudioInputSource.deactivate()


def open_on(monkeypatch: pytest.MonkeyPatch, index: int, full_name: str) -> None:
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
    monkeypatch.setattr(AudioInputSource, "_last_active", index)
    monkeypatch.setattr(AudioInputSource, "_last_device_name", full_name)


async def test_the_inputs_with_nothing_chosen(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    list_devices(monkeypatch, {1: MIC, 4: PHONE, 5: KITCHEN, 6: HALL})
    assert await read(v2_client) == {
        "items": [
            {
                "id": input_id(MIC),
                "name": "USB Microphone",
                "kind": "system",
                "host_api": "Windows WASAPI",
                "available": True,
            },
            {
                "id": input_id(PHONE),
                "name": "phone",
                "kind": "web",
                "host_api": None,
                "available": True,
            },
            {
                "id": input_id(KITCHEN),
                "name": "kitchen",
                "kind": "sendspin",
                "host_api": None,
                "available": True,
            },
            {
                "id": input_id(HALL),
                "name": "hall",
                "kind": "snapcast",
                "host_api": None,
                "available": True,
            },
        ],
        "chosen_id": None,
        "active_id": None,
        "state": "idle",
        "reason": None,
        "message": None,
        "beat_reason": None,
        "beat_reason_message": None,
    }


async def test_no_inputs(v2_client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    list_devices(monkeypatch, {})
    body = await read(v2_client)
    assert body["items"] == []
    assert body["state"] == "idle"


@pytest.mark.parametrize(
    ("volume", "state"),
    [(0.21, "running"), (0.2, "silent"), (0.0, "silent"), (None, "silent")],
)
async def test_an_open_input(
    v2_client: Client,
    monkeypatch: pytest.MonkeyPatch,
    volume: float | None,
    state: str,
) -> None:
    """As loud as min_volume still counts as silence, as for the effects."""
    list_devices(monkeypatch, {0: LINE, 1: MIC})
    choose(core_of(v2_client), {"audio_device": 1, "audio_device_name": MIC})
    open_on(monkeypatch, 1, MIC)
    core_of(v2_client).audio_service.report_volume(volume)

    body = await read(v2_client)

    assert body["state"] == state
    assert body["chosen_id"] == body["active_id"] == input_id(MIC)
    assert body["reason"] is None


async def test_an_input_that_could_not_be_opened(
    v2_client: Client, source: FakeSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    list_devices(monkeypatch, {1: MIC})
    choose(core_of(v2_client), {"audio_device": 1, "audio_device_name": MIC})
    source.problem = "It makes strange noises."

    body = await read(v2_client)

    assert (body["state"], body["reason"]) == ("failed", source.problem)
    assert body["active_id"] is None


@pytest.mark.parametrize(("volume", "state"), [(0.0, "failed"), (0.5, "running")])
async def test_an_open_input_that_ledfx_cannot_read(
    v2_client: Client,
    source: FakeSource,
    monkeypatch: pytest.MonkeyPatch,
    volume: float,
    state: str,
) -> None:
    """What was played before the format changed can still be heard."""
    list_devices(monkeypatch, {1: HALL})
    choose(core_of(v2_client), {"audio_device": 1, "audio_device_name": HALL})
    open_on(monkeypatch, 1, HALL)
    core_of(v2_client).audio_service.report_volume(volume)
    source.problem = "It makes strange noises."

    body = await read(v2_client)

    assert (body["state"], body["reason"]) == (state, source.problem)
    assert body["active_id"] == input_id(HALL)


async def test_a_substitute_for_an_unplugged_input(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the chosen one stays in the list."""
    list_devices(monkeypatch, {0: LINE})
    choose(core_of(v2_client), {"audio_device": 0, "audio_device_name": MIC})
    open_on(monkeypatch, 0, LINE)
    core_of(v2_client).audio_service.report_volume(0.5)

    body = await read(v2_client)

    assert [(i["name"], i["available"]) for i in body["items"]] == [
        ("Line in", True),
        ("USB Microphone", False),
    ]
    assert body["chosen_id"] == input_id(MIC) == body["items"][1]["id"]
    assert body["active_id"] == input_id(LINE)
    assert body["state"] == "running"
    assert body["message"] == {
        "key": "audio_input_missing_uses_another",
        "params": {"name": "USB Microphone", "other": "Line in"},
    }


@pytest.mark.parametrize(
    ("refused", "key"),
    [
        (
            RefusedInput(input_id(MIC), in_use=False),
            "audio_input_refused_uses_another",
        ),
        (
            RefusedInput(input_id(MIC), in_use=True),
            "audio_input_in_use_uses_another",
        ),
        # It came back, and LedFx hasn't tried it yet.
        (None, "audio_input_not_used_uses_another"),
        (
            RefusedInput(input_id(PHONE), in_use=True),
            "audio_input_not_used_uses_another",
        ),
    ],
)
async def test_a_substitute_for_an_input_that_is_there(
    v2_client: Client,
    monkeypatch: pytest.MonkeyPatch,
    source: FakeSource,
    refused: RefusedInput | None,
    key: str,
) -> None:
    source.refused_input = refused
    list_devices(monkeypatch, {0: LINE, 1: MIC})
    choose(core_of(v2_client), {"audio_device": 0, "audio_device_name": MIC})
    open_on(monkeypatch, 0, LINE)
    body = await read(v2_client)
    assert body["message"]["key"] == key
    assert body["state"] == "silent"


@pytest.mark.usefixtures("source")
async def test_a_browser_that_left(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its stream stays open and hears nothing."""
    list_devices(monkeypatch, {0: LINE})
    choose(core_of(v2_client), {"audio_device": 4, "audio_device_name": PHONE})
    open_on(monkeypatch, 4, PHONE)
    body = await read(v2_client)
    assert (body["state"], body["active_id"]) == ("silent", None)
    assert body["message"] == {
        "key": "audio_input_missing",
        "params": {"name": "phone"},
    }


@pytest.mark.parametrize("new", ["two", "one more"])
async def test_a_new_sendspin_server_with_the_index_of_the_chosen_one(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch, new: str
) -> None:
    """The chosen one was removed. It stays the chosen one, and is absent."""
    chosen = "SENDSPIN: one"
    list_devices(monkeypatch, {0: LINE, 2: chosen})
    core_of(v2_client).audio_service.select_device(2)
    list_devices(monkeypatch, {0: LINE, 2: f"SENDSPIN: {new}"})

    body = await read(v2_client)

    assert [(i["id"], i["name"], i["available"]) for i in body["items"]] == [
        (input_id(LINE), "Line in", True),
        (input_id(f"SENDSPIN: {new}"), new, True),
        (input_id(chosen), "one", False),
    ]
    assert body["chosen_id"] == input_id(chosen)
    assert body["active_id"] is None


async def test_a_name_with_half_an_emoji(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A name cut in the middle of one can't be sent as it is."""
    cut = "WEB AUDIO: phone \ud83d"
    list_devices(monkeypatch, {0: LINE, 1: cut})
    choose(core_of(v2_client), {"audio_device": 1, "audio_device_name": cut})
    open_on(monkeypatch, 0, LINE)
    body = await read(v2_client)
    assert body["items"][1]["name"] == "phone ?"
    assert body["chosen_id"] == input_id(cut)
    assert body["message"]["params"]["name"] == "phone ?"


async def test_reading_changes_nothing(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    list_devices(monkeypatch, {0: LINE})
    restart = MagicMock()
    monkeypatch.setattr(AudioInputSource, "restart_portaudio", restart)
    core = core_of(v2_client)
    choose(core, {"audio_device": 3, "audio_device_name": MIC})
    before = core.config.audio

    await read(v2_client)

    assert core.config.audio is before
    assert core.audio_service.source is None
    restart.assert_not_called()
    core.config_store.request_save.assert_not_called()


async def test_a_beat_found_in_another_way_than_chosen(
    v2_client: Client, source: FakeSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    list_devices(monkeypatch, {1: MIC})
    before = await read(v2_client)
    assert (before["beat_reason"], before["beat_reason_message"]) == (None, None)
    source.beat = Message("live_beat_too_slow", "It is too slow.")
    after = await read(v2_client)
    # No fault of the input.
    assert (after["reason"], after["state"]) == (before["reason"], before["state"])
    assert after["beat_reason"] == "It is too slow."
    assert after["beat_reason_message"] is not None
    assert after["beat_reason_message"]["key"] == "live_beat_too_slow"
