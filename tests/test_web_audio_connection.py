"""A browser's sound input goes with the connection that it came with."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from aiohttp import ClientWebSocketResponse, web
from aiohttp.test_utils import TestClient, TestServer

from ledfx.api import websocket
from ledfx.api.websocket import WebsocketConnection, websocket_handlers
from ledfx.configuration.models import AudioConfig
from ledfx.effects.audio import AudioInputSource
from ledfx.events import Event, Events
from tests.test_audio_config_change_stream import a_core
from tests.test_portaudio_restart import (
    FakePortAudio,
    listen,
    open_devices,
    portaudio,
)

__all__ = ["portaudio"]  # a fixture


class Party:
    """A LedFx that browsers connect to, and how often it told of its inputs."""

    def __init__(self) -> None:
        self.core = SimpleNamespace(
            loop=asyncio.get_running_loop(), stopping=False, audio_service=MagicMock()
        )
        self.core.events = Events(self.core)
        self.notices: list[Event] = []
        self._ended = asyncio.Event()  # a connection
        self.core.events.add_listener(
            self.notices.append, Event.AUDIO_DEVICE_LIST_CHANGED
        )
        app = web.Application()
        app.router.add_get("/websocket", self._handle)
        self.client = TestClient(TestServer(app))

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        try:
            return await WebsocketConnection(self.core).handle(request)
        finally:
            self._ended.set()

    async def browser(
        self, *sounds: str, sample_rate: int = 48000
    ) -> ClientWebSocketResponse:
        """Connect a browser that sends these sounds."""
        socket = await self.client.ws_connect("/websocket")
        await self.announce(socket, *sounds, sample_rate=sample_rate)
        return socket

    async def announce(
        self, socket: ClientWebSocketResponse, *sounds: str, sample_rate: int
    ) -> None:
        """Send a config for each sound, and wait until LedFx has taken them."""
        for sound in sounds:
            data = {"sampleRate": sample_rate}
            await socket.send_json(
                {"id": 8, "type": "audio_stream_config", "client": sound, "data": data}
            )
        await socket.send_json({"id": 1, "type": "no_such_command"})
        while (await socket.receive_json()).get("id") != 1:
            pass

    async def close(self, socket: ClientWebSocketResponse) -> None:
        self._ended.clear()
        self.notices.clear()
        await socket.close()
        await asyncio.wait_for(self._ended.wait(), 5)
        await asyncio.sleep(0)  # the notices


@pytest.fixture(autouse=True)
def inputs() -> Iterator[dict[str, int | None]]:
    with patch.dict(websocket.WEB_AUDIO_CLIENTS, clear=True):
        yield websocket.WEB_AUDIO_CLIENTS


@pytest.fixture
async def party() -> AsyncIterator[Party]:
    party = Party()
    async with party.client:
        yield party


async def test_a_browser_that_vanishes_is_no_input_any_more(
    party: Party, inputs: dict[str, int | None]
) -> None:
    desk = await party.browser("desk")
    phone = await party.browser("phone")
    assert list(inputs) == ["desk", "phone"]
    await party.close(phone)
    assert list(inputs) == ["desk"]
    assert len(party.notices) == 1
    await party.close(desk)
    assert list(inputs) == []


async def test_a_browser_that_sent_no_sound_changes_nothing(
    party: Party, inputs: dict[str, int | None]
) -> None:
    await party.browser("desk")
    await party.close(await party.browser())
    assert list(inputs) == ["desk"]
    assert party.notices == []


async def test_a_browser_that_is_back_before_its_old_connection_ends_stays(
    party: Party, inputs: dict[str, int | None]
) -> None:
    old = await party.browser("desk")
    new = await party.browser("desk")
    await party.close(old)
    assert list(inputs) == ["desk"]
    assert party.notices == []
    await party.close(new)
    assert list(inputs) == []


async def test_of_two_browsers_with_one_name_the_other_stays(
    party: Party, inputs: dict[str, int | None]
) -> None:
    """The name is empty until somebody types one."""
    first = await party.browser("", sample_rate=44100)
    second = await party.browser("", sample_rate=48000)
    assert inputs == {"": 48000}
    await party.close(second)
    assert inputs == {"": 44100}
    assert party.notices == []
    await party.close(first)
    assert inputs == {}
    assert len(party.notices) == 1


async def test_of_two_browsers_with_one_name_the_last_to_announce_counts(
    party: Party, inputs: dict[str, int | None]
) -> None:
    first = await party.browser("", sample_rate=44100)
    second = await party.browser("", sample_rate=48000)
    third = await party.browser("", sample_rate=96000)
    await party.announce(first, "", sample_rate=22050)
    await party.close(third)
    assert inputs == {"": 22050}
    await party.close(first)
    assert inputs == {"": 48000}
    await party.close(second)


async def test_an_input_that_was_stopped_does_not_come_back_with_an_end(
    party: Party, inputs: dict[str, int | None]
) -> None:
    await party.browser("")
    second = await party.browser("")
    await second.send_json({"id": 9, "type": "audio_stream_stop", "client": ""})
    await party.close(second)
    assert inputs == {}


async def test_an_input_stays_while_ledfx_stops(
    party: Party, inputs: dict[str, int | None]
) -> None:
    """A restart in the same process opens the chosen input before its browser
    has connected again. From then on it goes with the new connection."""
    desk = await party.browser("desk")
    party.core.stopping = True
    await party.close(desk)
    assert list(inputs) == ["desk"]
    party.core.stopping = False
    await party.close(await party.browser("desk"))
    assert list(inputs) == []


DESK = AudioConfig(audio_device_name="WEB AUDIO: desk")


def announce(core: MagicMock, client: str) -> None:
    message = {"type": "audio_stream_config", "client": client, "data": None}
    websocket_handlers["audio_stream_config"](MagicMock(_ledfx=core), message)


@pytest.fixture
def closed(portaudio: FakePortAudio) -> Iterator[None]:
    yield
    AudioInputSource.deactivate()


@pytest.mark.usefixtures("closed")
def test_the_chosen_browser_is_heard_again_when_it_is_back(
    portaudio: FakePortAudio,
) -> None:
    """An effect started while it was away, and LedFx took another input."""
    core = a_core(always_on=False, audio=DESK)
    listen(core)
    assert open_devices(portaudio) == ["mic"]
    announce(core, "phone")
    assert len(portaudio.streams) == 1  # the same one
    assert open_devices(portaudio) == ["mic"]
    announce(core, "desk")
    assert open_devices(portaudio) == []
    assert AudioInputSource.stream_active()
    assert AudioInputSource.active_device_name() == "WEB AUDIO: desk"


@pytest.mark.usefixtures("closed")
def test_the_stream_of_a_browser_that_is_soon_back_goes_on(
    portaudio: FakePortAudio, inputs: dict[str, int | None]
) -> None:
    core = a_core(always_on=False, audio=DESK)
    announce(core, "desk")
    listen(core)
    stream = websocket.ACTIVE_AUDIO_STREAM
    assert stream is not None
    inputs.clear()
    announce(core, "desk")
    assert websocket.ACTIVE_AUDIO_STREAM is stream
    assert portaudio.streams == []


@pytest.mark.usefixtures("closed")
def test_a_browser_that_nobody_listens_to_opens_nothing(
    portaudio: FakePortAudio,
) -> None:
    core = a_core(always_on=False, audio=DESK)
    core.audio_service.start_source()
    announce(core, "desk")
    assert not AudioInputSource.stream_active()
