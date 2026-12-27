"""The chosen audio input is stored with its id, and found again by it."""

import json
from collections.abc import Iterator, Mapping
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from typing_extensions import override

from ledfx import audio_devices
from ledfx.api import web_audio
from ledfx.api.audio_devices import AudioDevicesEndpoint
from ledfx.api.config import ConfigEndpoint
from ledfx.audio_inputs import AudioInput, input_id
from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    AudioAnalysisSource,
    AudioInputSource,
    PortAudioDevice,
    PortAudioDevices,
)
from ledfx.errors import Invalid
from ledfx.events import (
    BaseConfigUpdateEvent,
    Event,
    Resource,
    ResourceChangedEvent,
)
from tests.test_utilities.audio_core import (
    a_core,
    an_effect_callback,
    wait_out_the_idle_window,
)
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_portaudio import (
    FakePortAudio,
    listen,
    open_devices,
    portaudio,
)

__all__ = ["portaudio"]  # a fixture

MIC = "Windows WASAPI: USB Microphone"
LINE = "Windows WASAPI: Line in"
CARD = "ALSA: HDA Intel PCH: ALC257 Analog"
USB = "ALSA: USB Audio Device: - "


@pytest.fixture(autouse=True)
def stream_closed_after() -> Iterator[None]:
    """Choosing a Sendspin server opens a stream when always-on is set."""
    yield
    AudioInputSource.deactivate()


def list_devices(monkeypatch: pytest.MonkeyPatch, names: Mapping[int, str]) -> None:
    def input_devices() -> dict[int, str]:
        return dict(names)

    monkeypatch.setattr(audio_devices, "input_devices", staticmethod(input_devices))


def first() -> int:
    """The default device's index."""
    return 0


def core_with(audio: Mapping[str, object]) -> MagicMock:
    core = fake_ledfx({})
    core.config.audio = AudioConfig.model_validate(dict(audio))
    return core


def started_source(core: MagicMock) -> AudioAnalysisSource:
    """The core's source, started as a first audio effect does."""
    source = core.audio_service.start_source()
    assert isinstance(source, AudioAnalysisSource)
    return source


def test_choosing_an_input_in_v1_stores_its_id(monkeypatch: pytest.MonkeyPatch) -> None:
    list_devices(monkeypatch, {0: MIC, 1: LINE, 4: MIC})
    core = core_with({})
    core.audio_service.select_device(4)
    assert core.config.audio.audio_device_name == MIC
    assert core.config.audio.audio_device_id == input_id(MIC, 2)
    assert core.audio_service.chosen_input_id() == input_id(MIC, 2)


def test_the_index_that_json_gives_as_a_float_is_stored_as_an_int(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    list_devices(monkeypatch, {0: MIC, 2: LINE})
    core = core_with({})
    core.audio_service.select_device(2.0)
    stored = core.config.audio.audio_device
    assert (stored, type(stored)) == (2, int)
    assert core.config.audio.audio_device_name == LINE


def test_changing_the_input_in_the_settings_stores_its_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    list_devices(monkeypatch, {0: MIC, 1: LINE, 4: MIC})
    core = core_with({})
    core.settings.update({"audio": {"audio_device": 4}})
    assert core.config.audio.audio_device_id == input_id(MIC, 2)

    core.settings.update({"audio": {"min_volume": 0.3}})
    assert core.config.audio.audio_device_id == input_id(MIC, 2)


def test_v1s_event_of_a_change_does_not_show_the_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    list_devices(monkeypatch, {0: MIC})
    core = core_with({})
    core.events = MagicMock()
    core.settings.update({"audio": {"audio_device": 0}})
    (event,) = [
        call.args[0]
        for call in core.events.fire_event.call_args_list
        if isinstance(call.args[0], BaseConfigUpdateEvent)
    ]
    assert event.config == {"audio": {"audio_device": 0, "audio_device_name": MIC}}


def test_choosing_by_index_is_said_without_a_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """v1's PUT /api/audio/devices. The source says it when it opens one."""
    list_devices(monkeypatch, {0: MIC, 1: LINE})
    core = core_with({})
    core.events = MagicMock()
    core.audio_service.select_device(1)
    said = [call.args[0] for call in core.events.fire_event.call_args_list]
    assert [
        event.resource for event in said if isinstance(event, ResourceChangedEvent)
    ] == [Resource.CONFIG, Resource.AUDIO_DEVICE]


@pytest.mark.parametrize(
    ("change", "said"), [({"audio_device": 1}, True), ({"min_volume": 0.5}, False)]
)
def test_a_change_of_the_config_says_the_input_when_it_chooses_another(
    monkeypatch: pytest.MonkeyPatch, change: dict[str, object], said: bool
) -> None:
    """Whether a new min_volume makes the input silent, it says itself."""
    list_devices(monkeypatch, {0: MIC, 1: LINE})
    core = core_with({})
    core.events = MagicMock()
    core.settings.update({"audio": change})
    told = [call.args[0] for call in core.events.fire_event.call_args_list]
    resources = [
        event.resource for event in told if isinstance(event, ResourceChangedEvent)
    ]
    assert resources.count(Resource.AUDIO_DEVICE) == (1 if said else 0)


@pytest.mark.parametrize(
    ("inputs_now", "index"),
    [({0: LINE}, 0), ({0: LINE, 1: MIC}, 1)],
    ids=["another input at the same index", "the same input at another index"],
)
def test_a_choice_after_the_list_changed_is_said(
    monkeypatch: pytest.MonkeyPatch, inputs_now: dict[int, str], index: int
) -> None:
    """Only the id differs from the choice before, or only the index."""
    list_devices(monkeypatch, {0: MIC})
    core = core_with({})
    core.settings.update({"audio": {"audio_device": 0}})
    list_devices(monkeypatch, inputs_now)
    core.events = MagicMock()

    core.settings.update({"audio": {"audio_device": index}})

    told = [call.args[0] for call in core.events.fire_event.call_args_list]
    resources = [
        event.resource for event in told if isinstance(event, ResourceChangedEvent)
    ]
    assert resources.count(Resource.AUDIO_DEVICE) == 1


def test_a_client_of_v1_cannot_set_the_id(monkeypatch: pytest.MonkeyPatch) -> None:
    list_devices(monkeypatch, {0: MIC})
    with pytest.raises(Invalid):
        core_with({}).settings.update({"audio": {"audio_device_id": input_id(MIC)}})


def test_the_second_of_two_equal_inputs_is_found_after_a_shift(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The index it had now belongs to the first."""
    list_devices(monkeypatch, {0: LINE, 1: MIC, 2: MIC, 3: "MME: Other"})
    core = core_with({})
    core.audio_service.select_device(2)
    list_devices(monkeypatch, {1: LINE, 2: MIC, 3: MIC})
    assert started_source(core)._config.audio_device == 3


def test_a_card_is_found_when_another_took_its_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    list_devices(monkeypatch, {0: f"{CARD} (hw:0,0)", 1: f"{USB}(hw:1,0)"})
    core = core_with({})
    core.audio_service.select_device(1)
    list_devices(monkeypatch, {0: f"{USB}(hw:0,0)", 1: f"{CARD} (hw:1,0)"})
    assert started_source(core)._config.audio_device == 0


def plug_in(portaudio: FakePortAudio, core: MagicMock, *names: str) -> None:
    """These are the devices now, and LedFx hears of it."""
    portaudio.plugged_in = list(names)
    core.audio_service.handle_device_list_change()


def listening_to(portaudio: FakePortAudio, index: int, *names: str) -> MagicMock:
    """A core that listens to the input with this index, chosen in v1."""
    core = a_core(always_on=False, audio=AudioConfig())
    portaudio.plugged_in = list(names)
    assert AudioInputSource.restart_portaudio(core)
    core.audio_service.select_device(index)
    listen(core)
    assert open_devices(portaudio) == [names[index]]
    return core


def with_a_stand_in(portaudio: FakePortAudio) -> MagicMock:
    """A core that listens to line, as mic was busy when it was chosen. Mic is free
    again now."""
    core = listening_to(portaudio, 0, "line", "mic")
    portaudio.busy["mic"] = 2  # each of LedFx's tries
    core.audio_service.select_device(1)
    assert open_devices(portaudio) == ["line"]
    assert core.config.audio.audio_device_name == "ALSA: mic"
    return core


@pytest.mark.parametrize("change", [None, {"min_volume": 0.4}, {"delay_ms": 10}])
def test_choosing_the_wanted_input_again_leaves_the_stand_in(
    portaudio: FakePortAudio, change: dict[str, object] | None
) -> None:
    core = with_a_stand_in(portaudio)
    if change is not None:
        core.settings.update({"audio": change})

    core.audio_service.select_device(1)

    assert open_devices(portaudio) == ["mic"]
    assert core.config.audio.audio_device == 1


def reason(core: MagicMock) -> str | None:
    """What the page says of the chosen input."""
    status = core.audio_service.input_status()
    assert status.state != "failed"  # there is sound, of another input
    return None if status.reason is None else str(status.reason)


REFUSED = "LedFx couldn't open mic, so it listens to line."


WASAPI = 13
IN_USE = (WASAPI, 0x8889000A - 2**32, b"AUDCLNT_E_DEVICE_IN_USE")
GONE = (WASAPI, 0x8889000F - 2**32, b"AUDCLNT_E_ENDPOINT_CREATE_FAILED")


def refused_by_windows(
    portaudio: FakePortAudio,
    monkeypatch: pytest.MonkeyPatch,
    kept: tuple[int, int, bytes],
    code: int = -9996,
    host_api: str = "Windows WASAPI",
) -> MagicMock:
    """A core that listens to line. Mic was refused with this code, and PortAudio
    keeps Windows' own error: the host API it is of, its number and its name."""
    monkeypatch.setattr(portaudio, "query_hostapis", lambda: ({"name": host_api},))
    core = listening_to(portaudio, 0, "line", "mic")

    class Refused(portaudio.PortAudioError):
        def __init__(self, *_: object) -> None:
            super().__init__("Invalid device", code)

        @override
        def __str__(self) -> str:
            return f"{self.args[0]} [PaErrorCode {code}]"

    monkeypatch.setattr(portaudio, "PortAudioError", Refused)
    lib = MagicMock(paWASAPI=WASAPI)
    info = lib.Pa_GetLastHostErrorInfo.return_value
    info.hostApiType, info.errorCode, info.errorText = kept
    ffi = MagicMock(string=bytes)
    monkeypatch.setattr(portaudio, "_lib", lib, raising=False)
    monkeypatch.setattr(portaudio, "_ffi", ffi, raising=False)
    portaudio.busy["mic"] = 2
    core.audio_service.select_device(1)
    assert open_devices(portaudio) == ["line"]
    return core


def test_an_input_that_another_program_has_to_itself(
    portaudio: FakePortAudio,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    core = refused_by_windows(portaudio, monkeypatch, IN_USE)
    assert "-9996] (Windows: 0x8889000a AUDCLNT_E_DEVICE_IN_USE)" in caplog.text
    assert reason(core) == (
        "Another program has mic to itself, so LedFx listens to line."
    )

    core.audio_service.select_device(1)

    assert open_devices(portaudio) == ["mic"]
    assert reason(core) is None


def test_an_input_that_windows_refuses_for_another_reason(
    portaudio: FakePortAudio,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    core = refused_by_windows(portaudio, monkeypatch, GONE, code=-9992)
    assert "(Windows: 0x8889000f AUDCLNT_E_ENDPOINT_CREATE_FAILED)" in caplog.text
    assert reason(core) == REFUSED


@pytest.mark.parametrize(
    ("kept", "code", "host_api"),
    [
        (IN_USE, -9997, "Windows WASAPI"),
        (IN_USE, -9996, "MME"),
        # Of WDM-KS, from when PortAudio listed the devices.
        ((11, *IN_USE[1:]), -9996, "Windows WASAPI"),
    ],
)
def test_an_error_of_windows_that_is_left_over_is_not_said(
    portaudio: FakePortAudio,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    kept: tuple[int, int, bytes],
    code: int,
    host_api: str,
) -> None:
    core = refused_by_windows(portaudio, monkeypatch, kept, code, host_api)
    assert "[PaErrorCode" in caplog.text
    assert "Windows:" not in caplog.text
    assert reason(core) == REFUSED


def test_a_sounddevice_that_does_not_give_windows_error(
    portaudio: FakePortAudio,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    core = refused_by_windows(portaudio, monkeypatch, IN_USE)
    monkeypatch.delattr(portaudio, "_lib")
    caplog.clear()
    portaudio.busy["mic"] = 2

    core.audio_service.select_device(1)

    assert open_devices(portaudio) == ["line"]
    assert "Invalid device [PaErrorCode -9996]" in caplog.text
    assert reason(core) == REFUSED


def test_a_refused_input_is_said_until_it_opens(portaudio: FakePortAudio) -> None:
    core = with_a_stand_in(portaudio)
    assert reason(core) == REFUSED

    core.audio_service.select_device(1)

    assert open_devices(portaudio) == ["mic"]
    assert reason(core) is None


def test_a_refused_input_is_said_when_the_stand_in_opens_again(
    portaudio: FakePortAudio,
) -> None:
    """An effect stops, and a later one opens the stream without a new try."""
    core = with_a_stand_in(portaudio)
    core.audio_service.unsubscribe(an_effect_callback)
    wait_out_the_idle_window(core)
    assert open_devices(portaudio) == []

    listen(core)

    assert open_devices(portaudio) == ["line"]
    assert reason(core) == REFUSED


def test_a_refused_input_is_said_until_another_is_chosen(
    portaudio: FakePortAudio,
) -> None:
    core = with_a_stand_in(portaudio)
    core.audio_service.select_device(0)
    assert reason(core) is None


def test_clients_hear_that_an_input_was_refused(portaudio: FakePortAudio) -> None:
    """The input that is open is the same one before and after."""
    core = listening_to(portaudio, 0, "line", "mic")
    core.loop.run_ready()
    said: list[Event] = []
    core.events.add_listener(said.append, Event.RESOURCE_CHANGED)
    portaudio.busy["mic"] = 2

    core.audio_service.source.update_config_in_turn(
        {"audio_device": 1, "audio_device_name": "ALSA: mic"}
    )
    core.loop.run_ready()

    assert open_devices(portaudio) == ["line"]
    assert said


def test_an_input_that_came_back_was_not_refused(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = with_a_stand_in(portaudio)
    plug_in(portaudio, core, "line")
    assert reason(core) == "mic isn't available, so LedFx listens to line."

    # It is listed again, and LedFx hasn't tried it yet.
    portaudio.listed = ["line", "mic"]
    monkeypatch.setattr(
        audio_devices, "_portaudio_devices", audio_module._list_portaudio_devices()
    )
    assert reason(core) == "mic is available, but LedFx listens to line."


@pytest.mark.parametrize(
    ("audio", "refused"),
    [(AudioConfig(), "line"), (AudioConfig(audio_device=1), "mic")],
)
def test_without_a_chosen_name_nothing_is_said_of_a_stand_in(
    portaudio: FakePortAudio, audio: AudioConfig, refused: str
) -> None:
    """A new install, or a config from before the names."""
    portaudio.plugged_in = ["line", "mic"]
    core = a_core(always_on=False, audio=audio)
    assert AudioInputSource.restart_portaudio(core)
    portaudio.busy[refused] = 2

    listen(core)

    assert open_devices(portaudio) == ["line"]
    assert reason(core) is None


def test_a_new_min_volume_leaves_the_stand_in_open_and_shown(
    portaudio: FakePortAudio,
) -> None:
    core = with_a_stand_in(portaudio)
    opened = len(portaudio.streams)

    for min_volume in (0.4, 0.5):
        core.settings.update({"audio": {"min_volume": min_volume}})

    assert len(portaudio.streams) == opened
    assert open_devices(portaudio) == ["line"]
    assert core.config.audio.audio_device == 0
    assert core.config.audio.audio_device_name == "ALSA: mic"


def test_choosing_the_input_that_is_open_again_does_not_open_it_again(
    portaudio: FakePortAudio,
) -> None:
    core = listening_to(portaudio, 1, "line", "mic")
    core.settings.update({"audio": {"min_volume": 0.4}})
    core.audio_service.select_device(1)
    assert len(portaudio.streams) == 1


def test_choosing_the_stand_in_itself_does_not_open_it_again(
    portaudio: FakePortAudio,
) -> None:
    core = with_a_stand_in(portaudio)
    core.settings.update({"audio": {"min_volume": 0.4}})
    opened = len(portaudio.streams)

    core.audio_service.select_device(0)

    assert len(portaudio.streams) == opened
    assert open_devices(portaudio) == ["line"]
    assert core.config.audio.audio_device_name == "ALSA: line"


def test_an_equal_card_that_comes_does_not_replace_the_chosen_one(
    portaudio: FakePortAudio,
) -> None:
    """It gets the lower card number, and with it the first id."""
    usb_a, usb_b = "USB Audio: - (hw:1,0)", "USB Audio: - (hw:2,0)"
    core = listening_to(portaudio, 0, usb_b)

    plug_in(portaudio, core, usb_a, usb_b)
    assert open_devices(portaudio) == [usb_b]
    assert core.audio_service.chosen_input_id() == input_id(f"ALSA: {usb_b}", 2)

    plug_in(portaudio, core, usb_b)
    assert open_devices(portaudio) == [usb_b]
    assert core.audio_service.chosen_input_id() == input_id(f"ALSA: {usb_b}")


def test_the_second_of_three_equal_cards_stays_when_the_first_goes(
    portaudio: FakePortAudio,
) -> None:
    cards = [f"USB Audio: - (hw:{number},0)" for number in (1, 2, 3)]
    core = listening_to(portaudio, 1, *cards)
    plug_in(portaudio, core, *cards[1:])
    assert open_devices(portaudio) == [cards[1]]


def test_a_card_that_took_the_stored_number_does_not_replace_the_chosen_one(
    portaudio: FakePortAudio,
) -> None:
    """The card had number 2 when it was chosen, and has number 1 since LedFx
    started."""
    first, second = "USB Audio: - (hw:1,0)", "USB Audio: - (hw:2,0)"
    portaudio.plugged_in = [first]
    chosen = AudioConfig(
        audio_device=0,
        audio_device_name=f"ALSA: {second}",
        audio_device_id=input_id(f"ALSA: {second}"),
    )
    core = a_core(always_on=False, audio=chosen)
    assert AudioInputSource.restart_portaudio(core)
    listen(core)

    plug_in(portaudio, core, first, second)

    assert open_devices(portaudio) == [first]


def test_the_second_of_two_equal_inputs_is_found_after_a_hotplug(
    portaudio: FakePortAudio,
) -> None:
    core = listening_to(portaudio, 1, "mic", "mic")
    plug_in(portaudio, core, "line", "mic", "mic")
    assert core.config.audio.audio_device == 2


async def test_v1s_config_does_not_show_the_id(monkeypatch: pytest.MonkeyPatch) -> None:
    list_devices(monkeypatch, {0: MIC})
    core = core_with({})
    core.audio_service.select_device(0)
    request = MagicMock(json=AsyncMock(return_value="audio"))
    response = await ConfigEndpoint(core).get(request)
    assert response.text is not None
    audio = json.loads(response.text)["audio"]
    assert audio["audio_device_name"] == MIC
    assert "audio_device_id" not in audio


def test_a_config_from_before_the_ids_gets_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its index tells equal names apart."""
    list_devices(monkeypatch, {0: MIC, 1: MIC})
    core = core_with({"audio_device": 1, "audio_device_name": MIC})
    assert core.audio_service.chosen_input_id() == input_id(MIC, 2)
    started_source(core)
    assert core.config.audio.audio_device == 1
    assert core.config.audio.audio_device_id == input_id(MIC, 2)


def test_a_config_with_only_an_index_has_a_chosen_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    list_devices(monkeypatch, {0: LINE, 1: MIC})
    service = core_with({"audio_device": 1}).audio_service
    assert service.chosen_input_id() == input_id(MIC)


def test_a_substitute_does_not_replace_the_choice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    list_devices(monkeypatch, {0: LINE, 1: MIC})
    core = core_with({})
    core.audio_service.select_device(1)
    list_devices(monkeypatch, {0: LINE})
    monkeypatch.setattr(audio_devices, "default_device_index", staticmethod(first))
    source = started_source(core)
    assert source._config.audio_device == 0
    assert core.config.audio.audio_device_name == MIC
    assert core.config.audio.audio_device_id == input_id(MIC)
    assert core.audio_service.chosen_input_id() == input_id(MIC)


@pytest.mark.parametrize("new", ["SENDSPIN: two", "SENDSPIN: one more"])
def test_a_new_sendspin_server_does_not_replace_the_chosen_one(
    monkeypatch: pytest.MonkeyPatch, new: str
) -> None:
    """It gets the index of the chosen one, which was removed."""
    chosen = "SENDSPIN: one"
    list_devices(monkeypatch, {0: LINE, 2: chosen})
    core = core_with({})
    core.audio_service.select_device(2)
    list_devices(monkeypatch, {0: LINE, 2: new})
    assert core.audio_service.chosen_input_id() == input_id(chosen)

    started_source(core)

    assert audio_devices.get_device_index_by_name(chosen) == -1
    assert core.config.audio.audio_device_name == chosen
    assert core.config.audio.audio_device_id == input_id(chosen)
    assert core.audio_service.chosen_input_id() == input_id(chosen)


def test_an_index_alone_chooses_nothing_with_only_sendspin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("ledfx.audio_service.SENDSPIN_ONLY", True)
    list_devices(monkeypatch, {0: "SENDSPIN: one"})
    assert core_with({"audio_device": 0}).audio_service.chosen_input_id() is None


def test_nothing_chosen(monkeypatch: pytest.MonkeyPatch) -> None:
    list_devices(monkeypatch, {0: MIC})
    assert core_with({}).audio_service.chosen_input_id() is None
    assert audio_devices.find_stored_input("", None, 0) is None


def test_an_input_by_its_id(monkeypatch: pytest.MonkeyPatch) -> None:
    list_devices(monkeypatch, {0: LINE, 3: MIC})
    service = core_with({}).audio_service
    assert service.input_by_id(input_id(MIC)).index == 3
    with pytest.raises(Invalid) as refused:
        service.input_by_id("inp_0000000000", loc=("body", "audio"))
    assert refused.value.loc == ("body", "audio")


def test_the_input_found_by_its_id_is_stored_as_it_was_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The list changed between finding the input and storing the choice: its
    index now names another input."""
    list_devices(monkeypatch, {0: LINE})
    core = core_with({})
    host_api, name = MIC.split(": ", 1)
    mic = AudioInput(id=input_id(MIC), host_api=host_api, name=name, index=0)
    core.settings.update({"audio": {"audio_device": 0}}, audio_input=mic)
    assert core.config.audio.audio_device_name == MIC
    assert core.config.audio.audio_device_id == input_id(MIC)


class _ReplacedAfterTheFirstRead:
    """A device list that a refresh off the loop replaces right after it is
    read once."""

    def __init__(self, first: PortAudioDevices, then: PortAudioDevices) -> None:
        self._lists = [first, then]

    def __call__(self) -> PortAudioDevices:
        return self._lists.pop(0) if len(self._lists) > 1 else self._lists[0]


def test_the_inputs_come_from_one_device_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """A device's hostapi is an index into the list it came with."""
    mic: PortAudioDevice = {
        "name": "Mic",
        "hostapi": 1,
        "max_input_channels": 2,
        "default_samplerate": 48000.0,
    }
    before = PortAudioDevices(({"name": "ALSA"}, {"name": "JACK"}), (mic,))
    after = PortAudioDevices(({"name": "ALSA"},), ())
    monkeypatch.setattr(audio_devices, "_portaudio_devices", before)
    expected = audio_devices.input_devices()
    monkeypatch.setattr(
        audio_devices,
        "portaudio_devices",
        _ReplacedAfterTheFirstRead(before, after),
    )
    assert audio_devices.input_devices() == expected
    assert expected[0] == "JACK: Mic"


def test_the_default_input_comes_from_one_device_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The default indexes are into the list they came with."""
    speakers: PortAudioDevice = {
        "name": "Speakers",
        "hostapi": 0,
        "max_input_channels": 0,
        "default_samplerate": 48000.0,
    }
    mic: PortAudioDevice = {
        "name": "Mic",
        "hostapi": 0,
        "max_input_channels": 2,
        "default_samplerate": 48000.0,
    }
    before = PortAudioDevices(({"name": "ALSA"},), (speakers, mic), 1, 0)
    monkeypatch.setattr(
        audio_devices,
        "portaudio_devices",
        _ReplacedAfterTheFirstRead(before, PortAudioDevices()),
    )
    assert audio_devices.default_device_index() == 1


class _ReplacedAtEveryRead:
    """Device lists that take turns: a refresh replaces the list each time
    it is read."""

    def __init__(self, *lists: PortAudioDevices) -> None:
        self._lists = list(lists)

    def __call__(self) -> PortAudioDevices:
        current = self._lists[0]
        self._lists.reverse()
        return current


def test_an_activation_reads_one_device_list(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refresh off the loop replaces the device list at every read, and
    moves the host APIs: the input is still found by its host API's name."""
    mic: PortAudioDevice = {
        "name": "mic",
        "hostapi": 1,
        "max_input_channels": 1,
        "default_samplerate": 48000.0,
    }
    monkeypatch.setattr(
        audio_devices,
        "portaudio_devices",
        _ReplacedAtEveryRead(
            PortAudioDevices(({"name": "ALSA"}, {"name": "JACK"}), (mic,)),
            PortAudioDevices(({"name": "JACK"},), ({**mic, "hostapi": 0},)),
        ),
    )
    chosen = AudioConfig(
        audio_device=0,
        audio_device_name="JACK: mic",
        audio_device_id=input_id("JACK: mic"),
    )
    core = a_core(always_on=False, audio=chosen)
    listen(core)
    assert open_devices(portaudio) == ["mic"]
    assert AudioInputSource.active_device_name() == "JACK: mic"


async def _v1_devices_shown(core: MagicMock) -> tuple[int | None, str, dict[str, str]]:
    response = await AudioDevicesEndpoint(core).get()
    assert response.text is not None
    shown = json.loads(response.text)
    return shown["active_device_index"], shown["active_device_name"], shown["devices"]


async def _v1_config_audio(core: MagicMock) -> dict[str, object]:
    request = MagicMock(json=AsyncMock(return_value="audio"))
    response = await ConfigEndpoint(core).get(request)
    assert response.text is not None
    return json.loads(response.text)["audio"]


async def test_v1_shows_the_chosen_browser_after_another_stops(
    portaudio: FakePortAudio,
) -> None:
    """When an earlier browser stops, the chosen one moves up in the list."""
    with patch.dict(
        web_audio.WEB_AUDIO_CLIENTS,
        {"phone": 48000, "tablet": 48000, "third": 48000},
        clear=True,
    ):
        core = a_core(always_on=False, audio=AudioConfig())
        core.audio_service.select_device(2)
        listen(core)

        index, name, devices = await _v1_devices_shown(core)
        assert (index, name) == (2, "WEB AUDIO: tablet")
        assert devices["2"] == "WEB AUDIO: tablet"
        audio = await _v1_config_audio(core)
        assert (audio["audio_device"], audio["audio_device_name"]) == (
            2,
            "WEB AUDIO: tablet",
        )

        web_audio.unlist_web_audio(core.events, "phone")

        index, name, devices = await _v1_devices_shown(core)
        assert (index, name) == (1, "WEB AUDIO: tablet")
        assert devices["1"] == "WEB AUDIO: tablet"
        assert devices["2"] == "WEB AUDIO: third"
        audio = await _v1_config_audio(core)
        assert (audio["audio_device"], audio["audio_device_name"]) == (
            1,
            "WEB AUDIO: tablet",
        )
        assert AudioInputSource.stream_active()
        assert AudioInputSource.active_device_name() == "WEB AUDIO: tablet"


async def test_v1_shows_the_default_input_when_the_chosen_browser_stops(
    portaudio: FakePortAudio,
) -> None:
    """A chosen browser that is gone is answered as a server that is gone,
    even when another browser with a similar name takes its old index."""
    with patch.dict(
        web_audio.WEB_AUDIO_CLIENTS,
        {"tablet": 48000, "tablet2": 48000},
        clear=True,
    ):
        core = a_core(always_on=False, audio=AudioConfig())
        core.audio_service.select_device(1)

        web_audio.unlist_web_audio(core.events, "tablet")

        default = audio_devices.default_device_index()
        assert audio_devices.index_now(core.config.audio) is None
        index, name, _devices = await _v1_devices_shown(core)
        assert (index, name) == (default, "WEB AUDIO: tablet")
        audio = await _v1_config_audio(core)
        assert (audio["audio_device"], audio["audio_device_name"]) == (
            default,
            "WEB AUDIO: tablet",
        )


async def test_v1_keeps_a_sound_cards_stored_index_when_a_stand_in_is_open(
    portaudio: FakePortAudio,
) -> None:
    """A sound card keeps its stored index (here the stand-in's), as before."""
    core = with_a_stand_in(portaudio)

    assert audio_devices.index_now(core.config.audio) == 0
    index, name, _devices = await _v1_devices_shown(core)
    assert (index, name) == (0, "ALSA: mic")
    audio = await _v1_config_audio(core)
    assert (audio["audio_device"], audio["audio_device_name"]) == (0, "ALSA: mic")
