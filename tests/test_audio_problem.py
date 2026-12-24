"""LedFx keeps why an audio input could not be opened, until one opens."""

from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import AudioConfig
from ledfx.effects.audio import AudioInputSource
from ledfx.events import AudioSourceErrorEvent, Event, ResourceChangedEvent
from ledfx.messages import Message
from tests.test_utilities.audio_core import MICROPHONE, a_core, an_effect_callback
from tests.test_utilities.fake_portaudio import FakePortAudio, listen, portaudio

__all__ = ["portaudio"]  # a fixture

KITCHEN = AudioConfig(audio_device=0, audio_device_name="SENDSPIN: kitchen")
CANNOT_OPEN = (
    "LedFx could not open mic. Another program may be using it, or it is unplugged."
)


class Heard:
    """The events of these types that a core fired, in order."""

    def __init__(self, core: MagicMock, *types: str) -> None:
        self.events: list[Event] = []
        for event_type in types:
            core.events.add_listener(self.events.append, event_type)


def busy(portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every open fails from now on."""
    error = portaudio.PortAudioError("Device unavailable [PaErrorCode -9985]")
    monkeypatch.setattr(portaudio, "InputStream", MagicMock(side_effect=error))


def test_no_problem_without_a_source() -> None:
    assert (
        a_core(always_on=False, audio=MICROPHONE).audio_service.input_problem() is None
    )


def test_an_input_that_does_not_open(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = a_core(always_on=False, audio=MICROPHONE)
    busy(portaudio, monkeypatch)
    listen(core)
    # The driver's own words are for the log.
    assert core.audio_service.input_problem() == CANNOT_OPEN


def test_an_input_that_opens_after_all_ends_the_problem(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = a_core(always_on=False, audio=MICROPHONE)
    with monkeypatch.context() as patched:
        busy(portaudio, patched)
        listen(core)
    assert core.audio_service.input_problem() is not None

    core.audio_service.source.reopen_stream()

    assert AudioInputSource.stream_active()
    assert core.audio_service.input_problem() is None


def test_an_open_that_fails_in_an_unknown_way(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = a_core(always_on=False, audio=MICROPHONE)
    monkeypatch.setattr(portaudio, "InputStream", MagicMock(side_effect=ValueError))
    listen(core)
    assert core.audio_service.input_problem() == CANNOT_OPEN


def test_no_input_at_all(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = a_core(always_on=False, audio=AudioConfig())
    portaudio.plugged_in = []
    assert AudioInputSource.restart_portaudio(core)
    monkeypatch.setattr("ledfx.effects.audio.WEB_AUDIO_CLIENTS", {})
    monkeypatch.setattr("ledfx.effects.audio.SENDSPIN_SERVERS", {})
    listen(core)
    assert core.audio_service.input_problem() == Message(
        "audio_inputs_missing", "LedFx found no audio input."
    )


@pytest.mark.usefixtures("portaudio")
def test_a_sendspin_server_that_is_gone(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("ledfx.effects.audio.SENDSPIN_SERVERS", {})
    core = a_core(always_on=False, audio=KITCHEN)
    heard = Heard(core, Event.AUDIO_SOURCE_ERROR)
    listen(core)
    core.loop.run_ready()

    last = heard.events[-1]
    assert isinstance(last, AudioSourceErrorEvent)
    assert last.device_name == "SENDSPIN: kitchen"
    problem = core.audio_service.input_problem()
    assert problem == Message(
        "audio_server_not_available",
        "{kind} audio source '{name}' is not available. Check your {kind} server "
        "configuration or select a different audio source.",
        kind="Sendspin",
        name="kitchen",
    )
    assert str(problem) == last.message
    assert "audio device 'SENDSPIN: kitchen' is not available. Not" in caplog.text


@pytest.mark.usefixtures("portaudio")
def test_a_server_that_does_not_open_is_called_by_its_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = {"host": "192.0.2.7", "server_name": "Bath Room"}
    monkeypatch.setattr("ledfx.effects.audio.SNAPCAST_SERVERS", {"kitchen": server})
    monkeypatch.setattr(
        "ledfx.effects.audio.SnapcastAudioStream", MagicMock(side_effect=OSError)
    )
    kitchen = AudioConfig(audio_device=0, audio_device_name="SNAPCAST: kitchen")
    core = a_core(always_on=False, audio=kitchen)
    listen(core)
    assert "'Bath Room' is not available" in str(core.audio_service.input_problem())


def test_choosing_another_input_ends_the_problem(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    portaudio.plugged_in = ["mic", "usb"]
    core = a_core(always_on=False, audio=MICROPHONE)
    assert AudioInputSource.restart_portaudio(core)
    busy(portaudio, monkeypatch)
    listen(core)
    core.audio_service.unsubscribe(an_effect_callback)

    core.audio_service.select_device(1)

    assert core.audio_service.input_problem() is None


def test_a_hotplug_that_finds_the_chosen_input_ends_the_problem(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing wants audio by now, so nothing opens it."""
    core = a_core(always_on=False, audio=MICROPHONE)
    busy(portaudio, monkeypatch)
    listen(core)
    core.audio_service.unsubscribe(an_effect_callback)
    portaudio.plugged_in = ["usb"]
    core.audio_service.handle_device_list_change()
    assert core.audio_service.input_problem() == CANNOT_OPEN

    portaudio.plugged_in = ["usb", "mic"]
    core.audio_service.handle_device_list_change()

    assert core.audio_service.input_problem() is None
    assert not AudioInputSource.stream_active()


def test_clients_hear_of_an_input_that_opens_closes_or_fails(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = a_core(always_on=False, audio=MICROPHONE)
    heard = Heard(core, Event.RESOURCE_CHANGED)
    listen(core)
    core.loop.run_ready()
    assert len(heard.events) == 1
    source = core.audio_service.source
    source.reopen_stream()
    core.loop.run_ready()
    assert len(heard.events) == 1  # as it was

    busy(portaudio, monkeypatch)
    source.reopen_stream()
    core.loop.run_ready()
    assert len(heard.events) == 2
    for event in heard.events:
        assert isinstance(event, ResourceChangedEvent)
        assert (event.resource, event.id) == ("audio_device", None)


def test_a_core_that_stops_keeps_no_problem(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = a_core(always_on=False, audio=MICROPHONE)
    listen(core)
    core.stopping = True
    busy(portaudio, monkeypatch)
    core.audio_service.source.reopen_stream()
    assert core.audio_service.input_problem() is None


@pytest.mark.usefixtures("portaudio")
def test_a_local_input_with_only_sendspin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ledfx.effects.audio.SENDSPIN_ONLY", True)
    monkeypatch.setattr("ledfx.effects.audio.SENDSPIN_SERVERS", {"kitchen": {}})
    core = a_core(always_on=False, audio=MICROPHONE)
    listen(core)
    assert str(core.audio_service.input_problem()) == (
        "LedFx uses only Sendspin inputs here. Choose one of them."
    )
