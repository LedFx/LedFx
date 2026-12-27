"""Changing or removing a Sendspin server reaches the open stream (#2214).

The stream reads its server's settings when it opens, so a change only takes
effect once the stream is closed and opened again. Before #2214 the endpoint
closed the stream and decided whether to reopen it from a class-level
callback list that was always empty, so it never reopened.
"""

import json
import threading
from collections.abc import Iterator
from functools import partial
from unittest.mock import MagicMock

import pytest

from ledfx import audio_devices
from ledfx.api.audio_devices import AudioDevicesEndpoint
from ledfx.api.sendspin_server import SendspinServerEndpoint
from ledfx.api.sendspin_servers import SendspinServersEndpoint
from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    SENDSPIN_SERVERS,
    STREAM_IDLE_SECONDS,
    AudioInputSource,
    PortAudioDevices,
)
from ledfx.events import AudioDeviceChangeEvent
from ledfx.messages import Message
from ledfx.sendspin import SENDSPIN_AVAILABLE
from ledfx.sendspin_servers import SendspinServers
from tests.test_snapcast_server_change import local_inputs
from tests.test_utilities.audio_core import an_effect_callback, no_stream_is_open
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_loop import FakeLoop
from tests.test_utilities.v1_requests import call_v1

__all__ = ["local_inputs"]  # a fixture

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


TOO_OLD = Message("server_too_old", "This server is too old.")


def no_portaudio() -> None:
    """Stands in for _load_sounddevice: PortAudio is not started."""


def load_servers(core: MagicMock) -> None:
    """What SendspinServers.load does to the device list."""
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
    monkeypatch.setattr(audio_devices, "_portaudio_devices", PortAudioDevices())
    no_stream_is_open(monkeypatch)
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
    core.sendspin_servers.load.side_effect = partial(load_servers, core)
    load_servers(core)
    core.audio_service.reconcile_sendspin_always_on()  # as at startup
    return core


def opened_with(streams: MagicMock, key: str) -> list[str]:
    """The given setting of each Sendspin stream opened, in order."""
    return [call.args[0][key] for call in streams.call_args_list]


async def put(core: MagicMock, server_id: str, body: dict[str, str]) -> None:
    _, response = await call_v1(
        SendspinServerEndpoint(core), "PUT", body, server_id=server_id
    )
    assert response["status"] == "success"


def test_what_the_stream_says_of_its_server_is_the_inputs_problem(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=True)
    said = streams.call_args.kwargs
    assert said["name"] == "living-room"

    said["on_problem"](TOO_OLD)
    assert core.audio_service.input_problem() == TOO_OLD

    said["on_problem"](None)
    assert core.audio_service.input_problem() is None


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

    _, response = await call_v1(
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
    stopping = threading.Thread(
        target=core.loop.advance, args=(STREAM_IDLE_SECONDS,), daemon=True
    )
    stopping.start()
    assert slow.closing.wait(timeout=5)

    core.audio_service.subscribe(an_effect_callback)
    core.audio_service.apply_audio_config(
        AudioConfig(audio_device=1, audio_device_name="SENDSPIN: kitchen")
    )
    _, response = await call_v1(
        SendspinServerEndpoint(core), "DELETE", {}, server_id="living-room"
    )
    assert stopping.is_alive()  # the close still blocks: all three wait
    slow.let_go.set()
    stopping.join(timeout=5)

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
    stopping = threading.Thread(
        target=core.loop.advance, args=(STREAM_IDLE_SECONDS,), daemon=True
    )
    stopping.start()
    assert slow.closing.wait(timeout=5)

    core.audio_service.subscribe(an_effect_callback)
    living_room = core.config.audio
    core.audio_service.apply_audio_config(
        AudioConfig(audio_device=1, audio_device_name="SENDSPIN: kitchen")
    )
    core.audio_service.apply_audio_config(living_room)
    _, response = await call_v1(
        SendspinServerEndpoint(core), "DELETE", {}, server_id="living-room"
    )
    assert stopping.is_alive()  # the close still blocks: all four wait
    slow.let_go.set()
    stopping.join(timeout=5)

    assert response["status"] == "success", response
    assert core.config.audio.audio_device_name == "SENDSPIN: living-room"
    assert not AudioInputSource.stream_active()


async def test_the_stream_reports_to_the_audio_service(streams: MagicMock) -> None:
    """Not to the core's silence scene, which it used to look up itself."""
    core = make_core(always_on=True)

    assert streams.call_args.kwargs["silence_observer"] is core.audio_service


async def delete(core: MagicMock, server_id: str = "living-room") -> None:
    _, response = await call_v1(
        SendspinServerEndpoint(core), "DELETE", {}, server_id=server_id
    )
    assert response["status"] == "success", response


async def post(core: MagicMock, url: str = OLD_URL) -> None:
    """Add the living room through v1."""
    body = {"id": "living-room", "server_url": url}
    _, response = await call_v1(SendspinServersEndpoint(core), "POST", body)
    assert response["status"] == "success", response


async def test_the_chosen_server_added_again_opens_for_the_effect(
    streams: MagicMock,
) -> None:
    """The UI's test bed: an effect runs, the server is removed and added
    again with the same name."""
    core = make_core(always_on=False)
    core.audio_service.subscribe(an_effect_callback)
    await delete(core)
    assert core.audio_service.input_status().state == "idle"

    await post(core)

    assert opened_with(streams, "server_url") == [OLD_URL, OLD_URL]
    status = core.audio_service.input_status()
    assert status.reason is None
    assert status.active_id == status.chosen_id


async def test_the_chosen_server_added_after_an_effect_failed_on_it_opens(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=False)
    await delete(core)
    core.audio_service.subscribe(an_effect_callback)
    assert core.audio_service.input_status().state == "failed"

    core.sendspin_servers.add("living-room", NEW_URL)

    assert opened_with(streams, "server_url") == [NEW_URL]
    status = core.audio_service.input_status()
    assert status.state != "failed"
    assert status.reason is None


async def test_the_chosen_server_added_with_nothing_listening_stays_closed(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=False)
    await delete(core)

    await post(core)

    assert opened_with(streams, "server_url") == []


@pytest.mark.parametrize("with_effect", [True, False])
async def test_the_chosen_server_added_with_always_on_opens_once(
    streams: MagicMock, with_effect: bool
) -> None:
    core = make_core(always_on=True)
    if with_effect:
        core.audio_service.subscribe(an_effect_callback)
    await delete(core)

    await post(core)

    assert opened_with(streams, "server_url") == [OLD_URL, OLD_URL]


async def test_a_new_url_opens_the_chosen_server_that_failed_to_open(
    streams: MagicMock,
) -> None:
    """Its stream never opened, so there was none on it to reopen."""
    streams.side_effect = [OSError("refused"), streams.return_value]
    core = make_core(always_on=False)
    core.audio_service.subscribe(an_effect_callback)
    assert core.audio_service.input_status().state == "failed"

    core.sendspin_servers.update("living-room", {"server_url": NEW_URL})

    assert opened_with(streams, "server_url") == [OLD_URL, NEW_URL]
    assert core.audio_service.input_status().reason is None


async def test_choosing_another_server_while_the_chosen_one_is_added_wins(
    streams: MagicMock,
) -> None:
    """While the idle stop closes living-room's stream, an effect listens
    again, living-room is removed and added again, and kitchen is chosen.
    Each change waits for the close. Living-room's addition finds kitchen
    chosen already, so it opens nothing, and kitchen's choice opens kitchen."""
    core = make_core(always_on=False)
    core.audio_service.subscribe(an_effect_callback)
    core.audio_service.unsubscribe(an_effect_callback)
    core.loop.run_ready()
    slow = SlowClose()
    streams.return_value.close.side_effect = slow
    stopping = threading.Thread(
        target=core.loop.advance, args=(STREAM_IDLE_SECONDS,), daemon=True
    )
    stopping.start()
    assert slow.closing.wait(timeout=5)

    core.audio_service.subscribe(an_effect_callback)
    await delete(core)
    await post(core)
    core.audio_service.apply_audio_config(
        AudioConfig(audio_device=1, audio_device_name="SENDSPIN: kitchen")
    )
    assert stopping.is_alive()  # the close still blocks: the rest wait
    slow.let_go.set()
    stopping.join(timeout=5)

    kitchen_url = SERVERS["kitchen"]["server_url"]
    # Opened at the start, then by the effect that listens again
    assert opened_with(streams, "server_url") == [OLD_URL, OLD_URL, kitchen_url]
    assert AudioInputSource.active_device_name() == "SENDSPIN: kitchen"


@pytest.mark.usefixtures("local_inputs")
async def test_no_local_input_replaces_the_chosen_server_that_failed_to_open(
    streams: MagicMock,
) -> None:
    """An open local input would also keep the server closed when its address is
    put right."""
    streams.side_effect = OSError("refused")
    core = make_core(always_on=False)
    core.audio_service.subscribe(an_effect_callback)
    assert AudioInputSource.active_device_name() is None
    assert core.audio_service.input_status().state == "failed"

    streams.side_effect = None
    core.sendspin_servers.update("living-room", {"server_url": NEW_URL})

    assert opened_with(streams, "server_url") == [OLD_URL, NEW_URL]
    status = core.audio_service.input_status()
    assert status.reason is None
    assert status.active_id == status.chosen_id


async def test_a_server_added_and_then_chosen_does_not_open_the_input_before_it(
    streams: MagicMock,
) -> None:
    """While the idle stop closes living-room's stream, kitchen is added and
    chosen, and an effect listens again. At kitchen's addition the choice still
    waits its turn: the source would open living-room."""
    core = make_core(always_on=False)
    core.sendspin_servers.remove("kitchen")
    core.audio_service.subscribe(an_effect_callback)
    core.audio_service.unsubscribe(an_effect_callback)
    core.loop.run_ready()
    slow = SlowClose()
    streams.return_value.close.side_effect = slow
    stopping = threading.Thread(
        target=core.loop.advance, args=(STREAM_IDLE_SECONDS,), daemon=True
    )
    stopping.start()
    assert slow.closing.wait(timeout=5)

    kitchen_url = SERVERS["kitchen"]["server_url"]
    core.sendspin_servers.add("kitchen", kitchen_url)
    core.audio_service.apply_audio_config(
        AudioConfig(audio_device=1, audio_device_name="SENDSPIN: kitchen")
    )
    core.audio_service.subscribe(an_effect_callback)
    assert stopping.is_alive()  # the close still blocks: the rest wait
    slow.let_go.set()
    stopping.join(timeout=5)

    assert opened_with(streams, "server_url") == [OLD_URL, kitchen_url]
    assert AudioInputSource.active_device_name() == "SENDSPIN: kitchen"


def listening_to(streams: MagicMock, server_id: str, *, always_on: bool) -> MagicMock:
    """A core that has local inputs too and listens to this server."""
    core = make_core(always_on=False)
    core.sendspin_servers = SendspinServers(core)
    index = audio_devices.get_device_index_by_name(f"SENDSPIN: {server_id}")
    core.audio_service.select_device(index)
    core.config.sendspin_always_on = always_on
    core.audio_service.subscribe(an_effect_callback)
    assert opened_with(streams, "server_url") == [SERVERS[server_id]["server_url"]]
    return core


async def shown_by_v1(core: MagicMock) -> tuple[int, str]:
    """The index and the name of the chosen input."""
    response = await AudioDevicesEndpoint(core).get()
    assert response.text is not None
    shown = json.loads(response.text)
    return shown["active_device_index"], shown["active_device_name"]


@pytest.mark.usefixtures("local_inputs")
@pytest.mark.parametrize("always_on", [True, False])
async def test_the_chosen_server_plays_on_and_is_shown_when_another_is_removed(
    streams: MagicMock, always_on: bool
) -> None:
    """Kitchen moves up to living-room's index, and den to kitchen's."""
    core = listening_to(streams, "kitchen", always_on=always_on)
    core.sendspin_servers.add("den", NEW_URL)
    assert await shown_by_v1(core) == (6, "SENDSPIN: kitchen")

    await delete(core, "living-room")

    assert await shown_by_v1(core) == (5, "SENDSPIN: kitchen")
    streams.return_value.close.assert_not_called()


@pytest.mark.usefixtures("local_inputs")
@pytest.mark.parametrize("always_on", [True, False])
async def test_a_setting_changed_after_another_server_was_removed_leaves_the_stream_alone(
    streams: MagicMock, always_on: bool
) -> None:
    """No input has kitchen's old index any more."""
    core = listening_to(streams, "kitchen", always_on=always_on)
    await delete(core, "living-room")

    core.settings.update({"audio": {"min_volume": 0.4}})

    streams.return_value.close.assert_not_called()
    assert core.config.audio.audio_device_name == "SENDSPIN: kitchen"


@pytest.mark.usefixtures("local_inputs")
async def test_choosing_the_server_that_plays_again_leaves_the_stream_alone(
    streams: MagicMock,
) -> None:
    core = listening_to(streams, "kitchen", always_on=False)
    core.audio_service.select_device(6)
    await delete(core, "living-room")
    core.audio_service.select_device(5)

    streams.return_value.close.assert_not_called()


@pytest.mark.usefixtures("local_inputs")
@pytest.mark.parametrize("always_on", [True, False])
async def test_the_chosen_server_removed_while_it_plays_stays_the_choice(
    streams: MagicMock, always_on: bool
) -> None:
    """It plays again once it is added again. Until then kitchen has its index, but
    nobody chose kitchen: v1 shows the default input, as for any input that is gone."""
    core = listening_to(streams, "living-room", always_on=always_on)

    await delete(core, "living-room")
    core.settings.update({"audio": {"min_volume": 0.4}})

    assert not AudioInputSource.stream_active()
    status = core.audio_service.input_status()
    assert status.missing is not None
    assert status.missing.full_name == "SENDSPIN: living-room"
    assert status.chosen_id == status.missing.id
    default = audio_devices.default_device_index()
    assert await shown_by_v1(core) == (default, "SENDSPIN: living-room")


@pytest.mark.usefixtures("local_inputs")
@pytest.mark.parametrize("always_on", [True, False])
async def test_a_removed_server_is_not_said_to_be_replaced(
    streams: MagicMock, always_on: bool
) -> None:
    """Kitchen is the last in the list, so no input gets its index."""
    core = listening_to(streams, "kitchen", always_on=always_on)
    core.events.fire_event.reset_mock()

    await delete(core, "kitchen")
    core.settings.update({"audio": {"min_volume": 0.4}})

    told = [call.args[0] for call in core.events.fire_event.call_args_list]
    assert not [e for e in told if isinstance(e, AudioDeviceChangeEvent)]
    assert not AudioInputSource.stream_active()
