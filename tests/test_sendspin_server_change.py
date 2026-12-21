"""Changing or removing a Sendspin server reaches the open stream (#2214).

The stream reads its server's settings when it opens, so a change only takes
effect once the stream is closed and opened again. Before #2214 the endpoint
closed the stream and decided whether to reopen it from a class-level
callback list that was always empty, so it never reopened.
"""

import threading
from collections.abc import Iterator
from functools import partial
from unittest.mock import MagicMock

import pytest

from ledfx.api.sendspin_server import SendspinServerEndpoint
from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    SENDSPIN_SERVERS,
    STREAM_IDLE_SECONDS,
    AudioInputSource,
    PortAudioDevices,
)
from ledfx.sendspin import SENDSPIN_AVAILABLE
from tests.test_api_validation_responses import _call
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_loop import FakeLoop

pytestmark = pytest.mark.skipif(
    not SENDSPIN_AVAILABLE, reason="Sendspin needs Python 3.12+ and aiosendspin"
)

OLD_URL = "ws://192.0.2.12:8927/sendspin"
NEW_URL = "ws://192.0.2.20:8927/sendspin"
SERVERS = {
    "living-room": {"server_url": OLD_URL, "client_name": "LedFx"},
    "kitchen": {
        "server_url": "ws://192.0.2.30:8927/sendspin",
        "client_name": "LedFx",
    },
}


def an_effect_callback() -> None:
    """A subscriber, as an audio effect's _audio_data_updated."""


def no_portaudio() -> None:
    """Stands in for _load_sounddevice: PortAudio is not started."""


def load_servers(core: MagicMock) -> None:
    """What LedFxCore.load_sendspin_servers does to the device list."""
    SENDSPIN_SERVERS.clear()
    for name, server in core.config.sendspin_servers.items():
        SENDSPIN_SERVERS[name] = server.model_dump()


@pytest.fixture
def streams(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """The Sendspin stream class: each call is a stream opened, with the
    server's settings as they were then. No PortAudio, and the class-wide
    stream state is put back afterwards."""
    opened = MagicMock()
    monkeypatch.setattr("ledfx.sendspin.stream.SendspinAudioStream", opened)
    monkeypatch.setattr(audio_module, "sd", None)
    monkeypatch.setattr(audio_module, "_load_sounddevice", no_portaudio)
    monkeypatch.setattr(AudioInputSource, "_portaudio_devices", PortAudioDevices())
    monkeypatch.setattr(AudioInputSource, "_stream", None)
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", False)
    monkeypatch.setattr(AudioInputSource, "_last_active", None)
    monkeypatch.setattr(AudioInputSource, "_last_device_name", None)
    saved_servers = dict(SENDSPIN_SERVERS)
    yield opened
    SENDSPIN_SERVERS.clear()
    SENDSPIN_SERVERS.update(saved_servers)


def make_core(always_on: bool) -> MagicMock:
    core = fake_ledfx(
        {
            "sendspin_servers": SERVERS,
            "sendspin_always_on": always_on,
            "audio": {"audio_device": 0, "audio_device_name": "SENDSPIN: living-room"},
        }
    )
    core.loop = FakeLoop()
    core.stopping = False
    core.load_sendspin_servers.side_effect = partial(load_servers, core)
    load_servers(core)
    core.audio_service.reconcile_sendspin_always_on()  # as at startup
    return core


def opened_with(streams: MagicMock, key: str) -> list[str]:
    """The given setting of each Sendspin stream opened, in order."""
    return [call.args[0][key] for call in streams.call_args_list]


async def put(core: MagicMock, server_id: str, body: dict[str, str]) -> None:
    _, response = await _call(
        SendspinServerEndpoint(core), "PUT", body, server_id=server_id
    )
    assert response["status"] == "success"


async def test_a_new_url_reopens_the_stream_an_effect_listens_to(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=False)
    core.audio_service.subscribe(an_effect_callback)
    assert opened_with(streams, "server_url") == [OLD_URL]

    await put(core, "living-room", {"server_url": NEW_URL})

    assert opened_with(streams, "server_url") == [OLD_URL, NEW_URL]
    streams.return_value.close.assert_called_once_with()
    assert AudioInputSource.stream_active()


async def test_a_new_url_reopens_an_always_on_stream_with_no_effect(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=True)
    assert opened_with(streams, "server_url") == [OLD_URL]

    await put(core, "living-room", {"server_url": NEW_URL})

    assert opened_with(streams, "server_url") == [OLD_URL, NEW_URL]
    assert AudioInputSource.stream_active()


async def test_a_new_client_name_reopens_the_stream_under_that_name(
    streams: MagicMock,
) -> None:
    """The name goes to the server when the stream connects."""
    core = make_core(always_on=False)
    core.audio_service.subscribe(an_effect_callback)

    await put(core, "living-room", {"client_name": "Lounge LEDs"})

    assert opened_with(streams, "client_name") == ["LedFx", "Lounge LEDs"]
    assert AudioInputSource.stream_active()


async def test_saving_the_same_settings_leaves_the_stream_alone(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=False)
    core.audio_service.subscribe(an_effect_callback)

    await put(core, "living-room", {"server_url": OLD_URL, "client_name": "LedFx"})

    assert opened_with(streams, "server_url") == [OLD_URL]
    streams.return_value.close.assert_not_called()
    assert AudioInputSource.stream_active()


async def test_changing_another_server_leaves_the_stream_alone(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=False)
    core.audio_service.subscribe(an_effect_callback)

    await put(core, "kitchen", {"server_url": NEW_URL})

    assert opened_with(streams, "server_url") == [OLD_URL]
    streams.return_value.close.assert_not_called()


async def test_removing_the_server_closes_its_stream_for_good(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=True)
    core.audio_service.subscribe(an_effect_callback)

    _, response = await _call(
        SendspinServerEndpoint(core), "DELETE", {}, server_id="living-room"
    )

    assert response["status"] == "success", response
    assert opened_with(streams, "server_url") == [OLD_URL]
    streams.return_value.close.assert_called_once_with()
    assert not AudioInputSource.stream_active()


class SlowClose:
    """Stands in for a Sendspin stream's close: blocks until let go."""

    def __init__(self) -> None:
        self.closing = threading.Event()
        self.let_go = threading.Event()

    def __call__(self) -> None:
        self.closing.set()
        self.let_go.wait(timeout=5)


async def test_removing_the_old_server_leaves_the_newly_chosen_one_open(
    streams: MagicMock,
) -> None:
    """While the idle stop closes living-room's stream, an effect listens
    again, the user chooses kitchen and removes living-room. The removal
    finds living-room in use, but runs after the choice has opened
    kitchen's stream."""
    core = make_core(always_on=False)
    core.audio_service.subscribe(an_effect_callback)
    core.audio_service.unsubscribe(an_effect_callback)
    core.loop.run_ready()
    slow = SlowClose()
    streams.return_value.close.side_effect = slow
    core.loop.advance(STREAM_IDLE_SECONDS)
    executor = threading.Thread(target=core.loop.run_executor_jobs, daemon=True)
    executor.start()
    assert slow.closing.wait(timeout=5)

    core.audio_service.subscribe(an_effect_callback)
    core.audio_service.apply_audio_config(
        AudioConfig(audio_device=1, audio_device_name="SENDSPIN: kitchen")
    )
    _, response = await _call(
        SendspinServerEndpoint(core), "DELETE", {}, server_id="living-room"
    )
    assert executor.is_alive()  # the close still blocks: all three wait
    slow.let_go.set()
    executor.join(timeout=5)

    assert response["status"] == "success", response
    kitchen_url = SERVERS["kitchen"]["server_url"]
    assert opened_with(streams, "server_url")[-1] == kitchen_url
    assert AudioInputSource.stream_active()


async def test_choosing_a_server_and_removing_it_during_a_close_leaves_no_stream(
    streams: MagicMock,
) -> None:
    """While the idle stop closes living-room's stream, an effect listens
    again, and the user chooses kitchen, then living-room again, and removes
    living-room. Kitchen's stream takes living-room's index in the list, so
    the second choice looked like no change and left kitchen's stream open."""
    core = make_core(always_on=False)
    core.audio_service.subscribe(an_effect_callback)
    core.audio_service.unsubscribe(an_effect_callback)
    core.loop.run_ready()
    slow = SlowClose()
    streams.return_value.close.side_effect = slow
    core.loop.advance(STREAM_IDLE_SECONDS)
    executor = threading.Thread(target=core.loop.run_executor_jobs, daemon=True)
    executor.start()
    assert slow.closing.wait(timeout=5)

    core.audio_service.subscribe(an_effect_callback)
    living_room = core.config.audio
    core.audio_service.apply_audio_config(
        AudioConfig(audio_device=1, audio_device_name="SENDSPIN: kitchen")
    )
    core.audio_service.apply_audio_config(living_room)
    _, response = await _call(
        SendspinServerEndpoint(core), "DELETE", {}, server_id="living-room"
    )
    assert executor.is_alive()  # the close still blocks: all four wait
    slow.let_go.set()
    executor.join(timeout=5)

    assert response["status"] == "success", response
    assert core.config.audio.audio_device_name == "SENDSPIN: living-room"
    assert not AudioInputSource.stream_active()


async def test_the_stream_reports_to_the_audio_service(streams: MagicMock) -> None:
    """Not to the core's silence scene, which it used to look up itself."""
    core = make_core(always_on=True)

    assert streams.call_args.kwargs["silence_observer"] is core.audio_service
