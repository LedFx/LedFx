"""The Snapcast servers and the open stream: always-on opens it, and a changed or
removed server reaches it. LedFx never opens a local device instead of a
Snapcast server that it can't find.

tests/test_sendspin_server_change.py holds the same for Sendspin.
"""

import asyncio
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx import audio_devices
from ledfx.api.audio_devices import AudioDevicesEndpoint
from ledfx.api.snapcast_server import SnapcastServerEndpoint
from ledfx.api.snapcast_servers import SnapcastServersEndpoint
from ledfx.configuration.models import SnapcastServerConfig
from ledfx.core import LedFxCore
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    SENDSPIN_SERVERS,
    SNAPCAST_SERVERS,
    AudioInputSource,
    PortAudioDevice,
    PortAudioDevices,
)
from ledfx.events import (
    AudioDeviceListChangedEvent,
    AudioSourceErrorEvent,
    BaseConfigUpdateEvent,
)
from ledfx.log_queue import LogQueue
from ledfx.messages import BadValue, message_in
from ledfx.snapcast.config import build_server_config
from ledfx.snapcast_servers import SnapcastServers
from tests.test_utilities import fake_sounddevice
from tests.test_utilities.audio_core import an_effect_callback, no_stream_is_open
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_loop import FakeLoop
from tests.test_utilities.sentences import refused_with
from tests.test_utilities.v1_requests import call_v1

LIVING_ROOM = {"audio_device": 0, "audio_device_name": "SNAPCAST: living-room"}
SERVERS = {"living-room": {"host": "192.0.2.12"}, "kitchen": {"host": "192.0.2.30"}}


def no_portaudio() -> None:
    """Stands in for _load_sounddevice: PortAudio is not started."""


@pytest.fixture
def streams(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """The Snapcast stream class: each call is a stream opened, with the
    server's settings as they were then."""
    opened = MagicMock()
    monkeypatch.setattr(audio_module, "SnapcastAudioStream", opened)
    monkeypatch.setattr(audio_module, "sd", None)
    monkeypatch.setattr(audio_module, "_load_sounddevice", no_portaudio)
    monkeypatch.setattr(audio_devices, "WEB_AUDIO_CLIENTS", {})
    monkeypatch.setattr(audio_devices, "_portaudio_devices", PortAudioDevices())
    no_stream_is_open(monkeypatch)
    saved = dict(SENDSPIN_SERVERS), dict(SNAPCAST_SERVERS)
    SENDSPIN_SERVERS.clear()
    yield opened
    for servers, before in zip((SENDSPIN_SERVERS, SNAPCAST_SERVERS), saved):
        servers.clear()
        servers.update(before)


@pytest.fixture
def local_inputs(streams: MagicMock, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """PortAudio runs after all, and lists its devices."""
    monkeypatch.setattr(audio_module, "sd", fake_sounddevice)
    monkeypatch.setattr(audio_module, "_load_sounddevice", lambda: fake_sounddevice)
    monkeypatch.setattr(
        audio_devices, "_portaudio_devices", audio_module._list_portaudio_devices()
    )
    yield
    AudioInputSource.deactivate()


def make_core(always_on: bool, audio: dict[str, object] | None = None) -> MagicMock:
    """A core that has started, with both servers and the living room chosen."""
    core = fake_ledfx(
        {
            "snapcast_servers": SERVERS,
            "snapcast_always_on": always_on,
            "audio": LIVING_ROOM if audio is None else audio,
        }
    )
    core.loop = FakeLoop()
    core.stopping = False
    core.snapcast_servers = SnapcastServers(core)
    core.snapcast_servers.load()
    return core


def hosts_opened(streams: MagicMock) -> list[str]:
    """The host of each Snapcast stream opened, in order."""
    return [call.args[0]["host"] for call in streams.call_args_list]


def errors_told(core: MagicMock) -> list[str]:
    events = [call.args[0] for call in core.events.fire_event.call_args_list]
    return [e.error_type for e in events if isinstance(e, AudioSourceErrorEvent)]


async def put(core: MagicMock, body: dict[str, object]) -> None:
    _, response = await call_v1(
        SnapcastServerEndpoint(core), "PUT", body, server_id="living-room"
    )
    assert response["status"] == "success"


async def delete(core: MagicMock) -> None:
    _, response = await call_v1(
        SnapcastServerEndpoint(core), "DELETE", {}, server_id="living-room"
    )
    assert response["status"] == "success"


async def post(core: MagicMock, host: str = "192.0.2.12") -> None:
    """Add the living room through v1."""
    body = {"id": "living-room", "host": host}
    _, response = await call_v1(SnapcastServersEndpoint(core), "POST", body)
    assert response["status"] == "success", response


def test_always_on_opens_the_chosen_server_at_startup(streams: MagicMock) -> None:
    make_core(always_on=True)
    assert hosts_opened(streams) == ["192.0.2.12"]


class ServersAreLoaded(Exception):
    """Ends a core's start at what comes after its network audio servers."""


def test_a_started_core_has_its_saved_servers(
    streams: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    SNAPCAST_SERVERS.clear()
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    for name in (
        "HttpServer",
        "init_image_cache",
        "IntegrationManager",
        "local_players",
        "create_monitor",
        "register_enum_source",  # the sources are shared by every test
    ):
        monkeypatch.setattr(f"ledfx.core.{name}", MagicMock())
    monkeypatch.setattr(
        "ledfx.core.WLEDDiscovery", MagicMock(side_effect=ServersAreLoaded)
    )
    core = LedFxCore(str(tmp_path), offline_mode=True)
    core.config.snapcast_servers["kitchen"] = SnapcastServerConfig(host="192.0.2.30")
    try:
        with pytest.raises(ServersAreLoaded):
            core.loop.run_until_complete(core.async_start())
        assert "SNAPCAST: kitchen" in audio_devices.input_devices().values()
    finally:
        core.thread_executor.shutdown()
        core.loop.close()
        asyncio.set_event_loop(None)


def test_the_list_change_is_said_once(streams: MagicMock) -> None:
    SNAPCAST_SERVERS.clear()
    core = make_core(always_on=False)
    core.snapcast_servers.load()
    told = [call.args[0] for call in core.events.fire_event.call_args_list]
    assert len([e for e in told if isinstance(e, AudioDeviceListChangedEvent)]) == 1


def test_without_always_on_an_effect_opens_it(streams: MagicMock) -> None:
    core = make_core(always_on=False)
    assert hosts_opened(streams) == []
    core.audio_service.subscribe(an_effect_callback)
    assert hosts_opened(streams) == ["192.0.2.12"]


def test_always_on_leaves_another_device_alone(streams: MagicMock) -> None:
    make_core(
        always_on=True,
        audio={"audio_device": 0, "audio_device_name": "ALSA: microphone"},
    )
    assert hosts_opened(streams) == []


def test_turning_always_on_off_and_on_reaches_the_stream(streams: MagicMock) -> None:
    core = make_core(always_on=True)

    core.config.snapcast_always_on = False
    LedFxCore.handle_base_configuration_update(
        core, BaseConfigUpdateEvent({"snapcast_always_on": False})
    )
    assert not AudioInputSource.stream_active()

    core.config.snapcast_always_on = True
    LedFxCore.handle_base_configuration_update(
        core, BaseConfigUpdateEvent({"snapcast_always_on": True})
    )
    assert hosts_opened(streams) == ["192.0.2.12", "192.0.2.12"]


async def test_choosing_a_server_connects_to_it_with_no_effect(
    streams: MagicMock,
) -> None:
    core = make_core(
        always_on=True, audio={"audio_device": None, "audio_device_name": ""}
    )
    assert hosts_opened(streams) == []

    _, response = await call_v1(AudioDevicesEndpoint(core), "PUT", {"audio_device": 1})

    assert response["status"] == "success"
    assert core.config.audio.audio_device_name == "SNAPCAST: kitchen"
    assert hosts_opened(streams) == ["192.0.2.30"]


@pytest.mark.parametrize("always_on", [True, False])
async def test_a_new_host_reopens_the_stream(
    streams: MagicMock, always_on: bool
) -> None:
    core = make_core(always_on)
    if not always_on:
        core.audio_service.subscribe(an_effect_callback)

    await put(core, {"host": "192.0.2.20"})

    assert hosts_opened(streams) == ["192.0.2.12", "192.0.2.20"]
    streams.return_value.close.assert_called_once_with()


async def test_a_new_host_while_the_stream_opens_reopens_it(
    streams: MagicMock,
) -> None:
    """The open under way has read the old host. Only once it is done is it
    known which server the stream is on."""
    core = make_core(always_on=False)

    def change_the_host(*args: object, **kwargs: object) -> MagicMock:
        streams.side_effect = None
        core.snapcast_servers.update("living-room", {"host": "192.0.2.20"})
        return streams.return_value

    streams.side_effect = change_the_host
    core.audio_service.subscribe(an_effect_callback)

    assert hosts_opened(streams) == ["192.0.2.12", "192.0.2.20"]
    streams.return_value.close.assert_called_once_with()


async def test_a_server_removed_while_its_stream_opens_is_closed(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=False)

    def remove_it(*args: object, **kwargs: object) -> MagicMock:
        streams.side_effect = None
        core.snapcast_servers.remove("living-room")
        return streams.return_value

    streams.side_effect = remove_it
    core.audio_service.subscribe(an_effect_callback)

    assert not AudioInputSource.stream_active()
    assert hosts_opened(streams) == ["192.0.2.12"]


def test_a_server_removed_during_the_open_does_not_swap_the_others(
    streams: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The living room goes, and the kitchen moves up to its index, just after
    the open has read the list."""
    core = make_core(
        always_on=False,
        audio={"audio_device": 1, "audio_device_name": "SNAPCAST: kitchen"},
    )
    source = core.audio_service.start_source()
    list_indexes = audio_devices.valid_device_indexes

    def remove_the_living_room() -> tuple[int, ...]:
        SNAPCAST_SERVERS.pop("living-room", None)
        return list_indexes()

    monkeypatch.setattr(
        audio_devices, "valid_device_indexes", staticmethod(remove_the_living_room)
    )
    source.activate()

    assert hosts_opened(streams) == ["192.0.2.30"]
    assert AudioInputSource.active_device_name() == "SNAPCAST: kitchen"


def test_a_server_added_during_the_open_does_not_stop_it(
    streams: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bedroom comes just after the open has read the list."""
    core = make_core(always_on=False)
    source = core.audio_service.start_source()
    list_indexes = audio_devices.valid_device_indexes

    def add_the_bedroom() -> tuple[int, ...]:
        SNAPCAST_SERVERS["bedroom"] = {"host": "192.0.2.50"}
        return list_indexes()

    monkeypatch.setattr(
        audio_devices, "valid_device_indexes", staticmethod(add_the_bedroom)
    )
    source.activate()

    assert hosts_opened(streams) == ["192.0.2.12"]


def test_a_new_name_keeps_the_sound_and_the_beat(streams: MagicMock) -> None:
    core = make_core(always_on=True)
    core.audio_service.subscribe(an_effect_callback)
    source = core.audio_service.source
    beat_tracker = source._tempo

    core.snapcast_servers.update("living-room", {}, name="Lounge")

    assert SNAPCAST_SERVERS["living-room"]["server_name"] == "Lounge"
    assert source._tempo is beat_tracker  # a new one looks for the beat for seconds
    assert hosts_opened(streams) == ["192.0.2.12"]
    streams.return_value.close.assert_not_called()


def test_a_change_to_another_server_leaves_the_stream_alone(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=True)
    core.snapcast_servers.update("kitchen", {"host": "192.0.2.31"})
    core.snapcast_servers.remove("kitchen")
    assert hosts_opened(streams) == ["192.0.2.12"]
    streams.return_value.close.assert_not_called()


def test_a_server_that_comes_back_ends_the_silence_it_left(
    streams: MagicMock,
) -> None:
    """The silence scene goes by the sound again, not by the missing server."""
    core = make_core(always_on=True)
    observer = MagicMock()
    core.audio_service.attach_silence_observer(observer)
    core.snapcast_servers.remove("living-room")
    observer.report_source_unknown.assert_not_called()

    core.snapcast_servers.add("living-room", {"host": "192.0.2.12"})

    assert hosts_opened(streams) == ["192.0.2.12", "192.0.2.12"]
    observer.report_source_unknown.assert_called_once_with("snapcast_opened")


def test_a_server_named_like_an_asio_driver_is_listed(
    streams: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    driver = PortAudioDevice(
        name="ASIO4ALL v2", hostapi=0, max_input_channels=2, default_samplerate=48000
    )
    monkeypatch.setattr(
        audio_devices,
        "_portaudio_devices",
        PortAudioDevices(hostapis=({"name": "ASIO"},), devices=(driver,)),
    )
    core = make_core(always_on=False)
    core.snapcast_servers.add("Casio", {"host": "192.0.2.40"})
    names = audio_devices.input_devices().values()
    assert "SNAPCAST: casio" in names
    assert "ASIO: ASIO4ALL v2" not in names


@pytest.mark.parametrize("change", ["restart_server_stream", "close_server_stream"])
def test_a_sendspin_server_of_the_same_name_is_another_one(
    streams: MagicMock, change: str
) -> None:
    core = make_core(always_on=True)
    getattr(core.audio_service, change)("Sendspin", "living-room")
    assert hosts_opened(streams) == ["192.0.2.12"]
    streams.return_value.close.assert_not_called()


async def test_saving_the_same_settings_leaves_the_stream_alone(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=True)
    await put(core, {"host": " 192.0.2.12 "})
    assert hosts_opened(streams) == ["192.0.2.12"]
    streams.return_value.close.assert_not_called()


async def test_a_removed_server_is_not_replaced_by_another_device(
    streams: MagicMock,
) -> None:
    """The kitchen takes the living room's index, and must not be opened."""
    core = make_core(always_on=True)

    await delete(core)

    assert not AudioInputSource.stream_active()
    assert AudioInputSource.active_device_name() is None
    assert hosts_opened(streams) == ["192.0.2.12"]
    assert core.config.audio.audio_device_name == "SNAPCAST: living-room"
    assert "snapcast_device_not_found" in errors_told(core)


def test_a_server_that_is_missing_when_the_devices_change_is_told(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=True)
    del SNAPCAST_SERVERS["living-room"]

    core.audio_service.source.recover_device_after_list_change()

    assert errors_told(core) == ["snapcast_device_not_found"]
    problem = message_in(core.audio_service.input_problem())
    assert problem is not None
    assert (problem.key, problem.values["id"]) == (
        "audio_server_missing",
        "living-room",
    )
    assert hosts_opened(streams) == ["192.0.2.12"]


def test_a_port_that_is_no_number_is_refused() -> None:
    """True would count as 1."""
    with refused_with(BadValue, "snapcast_port_not_a_number"):
        build_server_config({"host": "192.0.2.12", "port": True})


def test_a_server_whose_name_begins_the_same_is_another_one(
    streams: MagicMock,
) -> None:
    make_core(
        always_on=True, audio={"audio_device": 0, "audio_device_name": "SNAPCAST: kit"}
    )
    assert hosts_opened(streams) == []


def test_sendspin_only_mode_lists_no_snapcast_server(
    streams: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.audio_devices.SENDSPIN_ONLY", True)
    monkeypatch.setattr("ledfx.effects.audio.SENDSPIN_ONLY", True)
    monkeypatch.setattr("ledfx.audio_service.SENDSPIN_ONLY", True)
    make_core(always_on=True)
    assert audio_devices.input_devices() == {}
    assert hosts_opened(streams) == []


def test_a_format_ledfx_cannot_read_is_the_inputs_problem(
    streams: MagicMock,
) -> None:
    """The stream stays open: the server may change its format."""
    core = make_core(always_on=True)
    audio = core.audio_service
    assert audio.input_status().state == "silent"
    told = core.events.fire_event
    told.reset_mock()
    on_problem = streams.call_args.kwargs["on_problem"]

    on_problem("It is opus.")
    on_problem("It is opus.")
    assert [call.args[0].resource for call in told.call_args_list] == ["audio_device"]
    audio.apply_audio_config(core.config.audio)  # another audio setting changed
    status = audio.input_status()
    assert (status.state, status.reason) == ("failed", "It is opus.")

    on_problem(None)
    status = audio.input_status()
    assert (status.state, status.reason) == ("silent", None)

    on_problem("It is opus.")
    core.config.snapcast_always_on = False
    audio.source.close_stream("SNAPCAST: living-room")
    status = audio.input_status()
    assert (status.state, status.reason) == ("idle", None)


async def test_a_server_that_is_added_again_is_the_same_input(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=False)
    before = core.audio_service.input_status()
    await delete(core)
    missing = core.audio_service.input_status()
    assert missing.missing is not None
    assert missing.missing.kind == "snapcast"
    assert missing.chosen_id == before.chosen_id

    core.config.snapcast_servers["living-room"] = SnapcastServerConfig(
        host="192.0.2.99"
    )
    core.snapcast_servers.load()
    after = core.audio_service.input_status()
    assert (after.chosen_id, after.missing) == (before.chosen_id, None)


def test_a_new_stream_starts_without_the_last_ones_problem(
    streams: MagicMock,
) -> None:
    """Its server may not answer, and then nothing else would clear it."""
    core = make_core(always_on=True)
    audio = core.audio_service
    streams.call_args.kwargs["on_problem"]("It is opus.")
    told = core.events.fire_event
    told.reset_mock()

    core.config.snapcast_servers["living-room"] = SnapcastServerConfig(
        host="192.0.2.20"
    )
    audio.source.reopen_stream_on("SNAPCAST: living-room")

    status = audio.input_status()
    assert (status.state, status.reason) == ("silent", None)
    assert "audio_device" in [
        getattr(call.args[0], "resource", None) for call in told.call_args_list
    ]


def test_a_problem_found_while_the_stream_starts_is_kept(streams: MagicMock) -> None:
    streams.return_value.start.side_effect = lambda: streams.call_args.kwargs[
        "on_problem"
    ]("It is opus.")
    core = make_core(always_on=True)
    assert core.audio_service.input_status().reason == "It is opus."


async def test_the_chosen_server_added_again_opens_for_the_effect(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=False)
    core.audio_service.subscribe(an_effect_callback)
    await delete(core)
    assert core.audio_service.input_status().state == "idle"

    await post(core)

    assert hosts_opened(streams) == ["192.0.2.12", "192.0.2.12"]
    status = core.audio_service.input_status()
    assert (status.state, status.reason) == ("silent", None)
    assert status.active_id == status.chosen_id


async def test_the_chosen_server_added_after_an_effect_failed_on_it_opens(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=False)
    await delete(core)
    core.audio_service.subscribe(an_effect_callback)
    assert core.audio_service.input_status().state == "failed"

    core.snapcast_servers.add("living-room", {"host": "192.0.2.12"})

    assert hosts_opened(streams) == ["192.0.2.12"]
    status = core.audio_service.input_status()
    assert (status.state, status.reason) == ("silent", None)


async def test_the_chosen_server_added_with_nothing_listening_stays_closed(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=False)
    await delete(core)

    await post(core)

    assert hosts_opened(streams) == []
    assert core.audio_service.input_status().state == "idle"


async def test_the_chosen_server_added_with_always_on_opens_once(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=True)
    core.audio_service.subscribe(an_effect_callback)
    await delete(core)

    await post(core)

    assert hosts_opened(streams) == ["192.0.2.12", "192.0.2.12"]


async def test_a_server_added_after_another_was_chosen_leaves_that_one_open(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=False)
    core.audio_service.subscribe(an_effect_callback)
    await delete(core)
    kitchen = core.config.audio.model_copy(
        update={"audio_device": 0, "audio_device_name": "SNAPCAST: kitchen"}
    )
    core.audio_service.apply_audio_config(kitchen)

    await post(core)

    assert hosts_opened(streams) == ["192.0.2.12", "192.0.2.30"]
    assert AudioInputSource.active_device_name() == "SNAPCAST: kitchen"


async def test_a_new_host_opens_the_chosen_server_that_failed_to_open(
    streams: MagicMock,
) -> None:
    """Its stream never opened, so there was none on it to reopen."""
    streams.side_effect = [OSError("no route to host"), streams.return_value]
    core = make_core(always_on=False)
    core.audio_service.subscribe(an_effect_callback)
    assert core.audio_service.input_status().state == "failed"

    core.snapcast_servers.update("living-room", {"host": "192.0.2.20"})

    assert hosts_opened(streams) == ["192.0.2.12", "192.0.2.20"]
    status = core.audio_service.input_status()
    assert (status.state, status.reason) == ("silent", None)


@pytest.mark.usefixtures("local_inputs")
async def test_no_local_input_replaces_the_chosen_server_that_failed_to_open(
    streams: MagicMock,
) -> None:
    """An open local input would also keep the server closed when its address is
    put right."""
    streams.side_effect = OSError("no route to host")
    core = make_core(always_on=False)
    core.audio_service.subscribe(an_effect_callback)
    assert AudioInputSource.active_device_name() is None
    assert core.audio_service.input_status().state == "failed"
    assert errors_told(core) == ["snapcast_device_unavailable"]

    streams.side_effect = None
    core.snapcast_servers.update("living-room", {"host": "192.0.2.20"})

    assert hosts_opened(streams) == ["192.0.2.12", "192.0.2.20"]
    status = core.audio_service.input_status()
    assert (status.state, status.reason) == ("silent", None)
    assert status.active_id == status.chosen_id


def test_a_server_stream_that_fails_to_start_is_closed(streams: MagicMock) -> None:
    streams.return_value.start.side_effect = OSError("no route to host")
    make_core(always_on=True)
    streams.return_value.close.assert_called_once_with()
    assert not AudioInputSource.stream_active()


def test_a_server_that_fails_to_open_as_ledfx_stops_is_no_news(
    streams: MagicMock,
) -> None:
    core = make_core(always_on=False)

    def stop_and_fail(*args: object, **kwargs: object) -> None:
        core.stopping = True
        raise OSError("no route to host")

    streams.side_effect = stop_and_fail
    core.audio_service.subscribe(an_effect_callback)

    assert hosts_opened(streams) == ["192.0.2.12"]
    assert errors_told(core) == []
