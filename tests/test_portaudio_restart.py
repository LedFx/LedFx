"""PortAudio restarts to look at the devices again, which ends its streams.

The process has one PortAudio, which the cores of in-place restarts share. So
only a core that runs may restart it, nothing opens a stream meanwhile, and
the device list can be read all the time.
"""

import threading
from collections.abc import Callable
from unittest.mock import MagicMock

import pytest

from ledfx.audio_inputs import input_id
from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    AudioInputSource,
    HostApi,
    PortAudioDevice,
)
from tests.test_audio_config_change_stream import a_core, an_effect_callback
from tests.test_audio_restart import short_wait, stop_audio

__all__ = ["short_wait"]  # a fixture

MIC = AudioConfig(audio_device=0, audio_device_name="ALSA: mic")


class FakeStream:
    """A PortAudio stream: open until it is closed or PortAudio restarts."""

    def __init__(self, device_name: str) -> None:
        self.device_name = device_name
        self.is_open = True
        self.on_close: Callable[[], object] | None = None

    def start(self) -> None:
        """It plays from the start."""

    def stop(self) -> None:
        """Nothing to stop."""

    def close(self) -> None:
        if self.on_close is not None:
            self.on_close()
        self.is_open = False


class FakePortAudio:
    """Stands in for sounddevice. PortAudio lists the devices that were
    plugged in when it last started."""

    class PortAudioError(Exception):
        pass

    class default:
        device = {"input": 0, "output": -1}  # noqa: RUF012

    def __init__(self) -> None:
        self.plugged_in = ["mic"]
        self.listed = ["mic"]
        self.streams: list[FakeStream] = []
        self.during_a_restart: Callable[[], object] | None = None
        self.failing_starts = 0
        self.runs = True
        self.refused_opens = 0
        self.busy: dict[str, int] = {}  # how many opens of a device fail yet

    def query_hostapis(self) -> tuple[HostApi, ...]:
        return ({"name": "ALSA"},)

    def query_devices(self) -> tuple[PortAudioDevice, ...]:
        return tuple(
            {
                "name": name,
                "hostapi": 0,
                "max_input_channels": 1,
                "default_samplerate": 48000.0,
            }
            for name in self.listed
        )

    def InputStream(self, *, device: int, **settings: object) -> FakeStream:
        if not self.runs:
            self.refused_opens += 1
            raise self.PortAudioError("PortAudio not initialized")
        name = self.listed[device]
        if self.busy.get(name):
            self.busy[name] -= 1
            raise self.PortAudioError("Device unavailable")
        stream = FakeStream(name)
        self.streams.append(stream)
        return stream

    def _terminate(self) -> None:
        if not self.runs:
            raise self.PortAudioError("PortAudio not initialized")
        self.runs = False
        self.listed = []
        if self.during_a_restart is not None:
            self.during_a_restart()
        for stream in self.streams:
            stream.is_open = False

    def _initialize(self) -> None:
        if self.failing_starts:
            self.failing_starts -= 1
            raise self.PortAudioError("Unanticipated host error")
        self.runs = True
        self.listed = list(self.plugged_in)


@pytest.fixture
def portaudio(monkeypatch: pytest.MonkeyPatch) -> FakePortAudio:
    fake = FakePortAudio()
    monkeypatch.setattr(audio_module, "sd", fake)
    monkeypatch.setattr(
        AudioInputSource, "_portaudio_devices", audio_module._list_portaudio_devices()
    )
    monkeypatch.setattr(AudioInputSource, "_stream", None)
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", False)
    monkeypatch.setattr(AudioInputSource, "_last_active", None)
    monkeypatch.setattr(AudioInputSource, "_last_device_name", None)
    return fake


class Hold:
    """Holds the thread that calls it until let go."""

    def __init__(self) -> None:
        self.began = threading.Event()
        self.let_go = threading.Event()

    def __call__(self) -> None:
        self.began.set()
        self.let_go.wait(timeout=10)


def on_a_thread(work: Callable[[], object]) -> threading.Thread:
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread


def listen(core: MagicMock) -> None:
    core.audio_service.subscribe(an_effect_callback)


def open_devices(portaudio: FakePortAudio) -> list[str]:
    return [stream.device_name for stream in portaudio.streams if stream.is_open]


def test_the_devices_can_be_read_while_portaudio_restarts(
    portaudio: FakePortAudio,
) -> None:
    core = a_core(always_on=False, audio=MIC)
    hold = Hold()
    portaudio.during_a_restart = hold
    portaudio.plugged_in = ["usb", "mic"]
    restarting = threading.Thread(
        target=AudioInputSource.restart_portaudio, args=(core,), daemon=True
    )
    restarting.start()
    assert hold.began.wait(timeout=5)

    assert AudioInputSource.input_devices() == {0: "ALSA: mic"}
    assert AudioInputSource.default_device_index() == 0
    hold.let_go.set()
    restarting.join(timeout=5)
    assert AudioInputSource.input_devices() == {0: "ALSA: usb", 1: "ALSA: mic"}


def test_a_device_that_cannot_be_described_does_not_stop_ledfx(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx lists the devices as it imports its audio module."""
    monkeypatch.setattr(portaudio, "query_devices", MagicMock(side_effect=ValueError))

    assert audio_module._list_portaudio_devices().devices == ()


def test_a_stream_is_closed_without_waiting_for_it_to_stop(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After PipeWire has restarted, PortAudio waits for ever in a stop (#1712)."""
    core = a_core(always_on=False, audio=MIC)
    listen(core)
    [first] = portaudio.streams
    stop = MagicMock()
    monkeypatch.setattr(first, "stop", stop)
    source = core.audio_service.source
    assert source is not None

    source.reopen_stream()

    stop.assert_not_called()
    assert not first.is_open
    assert open_devices(portaudio) == ["mic"]


def test_a_stream_that_opened_as_ledfx_stopped_is_closed_without_a_stop(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same, for the stream that nobody wants any more once it plays."""
    core = a_core(always_on=False, audio=MIC)
    late = FakeStream("mic")
    monkeypatch.setattr(late, "start", lambda: setattr(core, "stopping", True))
    stop = MagicMock()
    monkeypatch.setattr(late, "stop", stop)
    monkeypatch.setattr(portaudio, "InputStream", MagicMock(return_value=late))

    listen(core)

    assert not late.is_open
    stop.assert_not_called()


@pytest.mark.parametrize("chosen", [AudioConfig(), MIC])
def test_an_input_that_comes_after_ledfx_started_is_opened_for_an_effect(
    portaudio: FakePortAudio, chosen: AudioConfig
) -> None:
    """PipeWire was down as LedFx started, so there was no input to open."""
    portaudio.plugged_in = []
    core = a_core(always_on=False, audio=chosen)
    assert AudioInputSource.restart_portaudio(core)
    listen(core)
    core.audio_service.handle_device_list_change()
    assert core.audio_service.input_status().reason is not None

    portaudio.plugged_in = ["mic"]
    core.audio_service.handle_device_list_change()

    assert open_devices(portaudio) == ["mic"]
    assert core.audio_service.input_status().reason is None


def test_an_input_that_never_opened_is_not_mistaken_for_the_one_with_its_index(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx took the default input as it started, but that was busy, so only
    its index is known. By then another input has that index."""
    portaudio.plugged_in = ["wanted"]
    core = a_core(always_on=False, audio=AudioConfig())
    assert AudioInputSource.restart_portaudio(core)
    portaudio.busy["wanted"] = 3  # each of LedFx's tries
    listen(core)
    assert portaudio.streams == []
    assert core.config.audio.audio_device_name == ""

    portaudio.plugged_in = ["other", "wanted"]
    monkeypatch.setitem(portaudio.default.device, "input", 1)
    core.audio_service.handle_device_list_change()

    assert open_devices(portaudio) == ["wanted"]
    assert core.config.audio.audio_device_name == "ALSA: wanted"
    assert core.config.audio.audio_device == 1


def test_an_input_that_comes_stays_closed_while_nobody_listens(
    portaudio: FakePortAudio,
) -> None:
    portaudio.plugged_in = []
    core = a_core(always_on=False, audio=AudioConfig())
    assert AudioInputSource.restart_portaudio(core)
    listen(core)
    core.audio_service.unsubscribe(an_effect_callback)

    portaudio.plugged_in = ["mic"]
    core.audio_service.handle_device_list_change()

    assert portaudio.streams == []


@pytest.mark.usefixtures("short_wait")
def test_a_refresh_that_outlives_its_core_leaves_the_next_cores_stream_alone(
    portaudio: FakePortAudio,
) -> None:
    """The driver hangs as the refresh closes the stream, for longer than the
    stop waits. Before, the refresh then restarted PortAudio, which ended the
    next core's stream, while LedFx went on saying it was open."""
    old_core = a_core(always_on=False, audio=MIC)
    listen(old_core)
    hold = Hold()
    portaudio.streams[0].on_close = hold
    refreshing = on_a_thread(old_core.audio_service.handle_device_list_change)
    assert hold.began.wait(timeout=5)
    stop_audio(old_core)

    new_core = a_core(always_on=False, audio=MIC)
    listen(new_core)
    assert len(portaudio.streams) == 2
    old_core.config_store.request_save.reset_mock()
    hold.let_go.set()
    refreshing.join(timeout=5)

    assert open_devices(portaudio) == ["mic"]
    assert AudioInputSource.stream_active()
    # Its config is the old one: a save would replace the next core's.
    old_core.config_store.request_save.assert_not_called()


def test_a_refresh_asked_of_a_stopped_core_leaves_the_next_cores_stream_alone(
    portaudio: FakePortAudio,
) -> None:
    old_core = a_core(always_on=False, audio=MIC)
    listen(old_core)
    stop_audio(old_core)
    new_core = a_core(always_on=False, audio=MIC)
    listen(new_core)

    old_core.audio_service.handle_device_list_change()

    assert open_devices(portaudio) == ["mic"]
    assert AudioInputSource.stream_active()


def test_a_portaudio_that_did_not_come_back_is_started_again(
    portaudio: FakePortAudio,
) -> None:
    """A restart ends PortAudio and starts it. If the start failed, the next
    restart had nothing to end, gave up there, and so did all after it."""
    core = a_core(always_on=False, audio=MIC)
    listen(core)
    portaudio.failing_starts = 1

    core.audio_service.handle_device_list_change()

    assert open_devices(portaudio) == ["mic"]


@pytest.mark.usefixtures("short_wait")
def test_the_next_core_opens_its_stream_after_a_restart_under_way(
    portaudio: FakePortAudio,
) -> None:
    """PortAudio itself hangs as it restarts for the old core."""
    old_core = a_core(always_on=False, audio=MIC)
    listen(old_core)
    hold = Hold()
    portaudio.during_a_restart = hold
    refreshing = on_a_thread(old_core.audio_service.handle_device_list_change)
    assert hold.began.wait(timeout=5)
    stop_audio(old_core)

    new_core = a_core(always_on=False, audio=MIC)
    opening = threading.Thread(target=listen, args=(new_core,), daemon=True)
    opening.start()
    opening.join(timeout=0.2)
    hold.let_go.set()
    refreshing.join(timeout=5)
    opening.join(timeout=5)

    # It waited: it did not fail and try again.
    assert portaudio.refused_opens == 0
    assert open_devices(portaudio) == ["mic"]
    assert AudioInputSource.stream_active()


def test_a_first_source_made_during_a_refresh_opens_its_device(
    portaudio: FakePortAudio,
) -> None:
    """The source finds its device by its index in the old list, and the
    refresh gives that index to another device."""
    core = a_core(always_on=False, audio=MIC)
    hold = Hold()
    portaudio.during_a_restart = hold
    portaudio.plugged_in = ["usb", "mic"]
    refreshing = on_a_thread(core.audio_service.handle_device_list_change)
    assert hold.began.wait(timeout=5)
    subscribing = threading.Thread(target=listen, args=(core,), daemon=True)
    subscribing.start()
    subscribing.join(timeout=0.2)

    hold.let_go.set()
    subscribing.join(timeout=5)
    refreshing.join(timeout=5)

    assert open_devices(portaudio) == ["mic"]
    assert AudioInputSource.stream_active()
    assert core.config.audio.audio_device == 1


def test_an_input_that_moved_is_opened_again_after_the_restart(
    portaudio: FakePortAudio,
) -> None:
    """The open fails, and PortAudio restarts to try again. By then the
    microphone's index belongs to another input."""
    core = a_core(always_on=False, audio=MIC)
    portaudio.busy["mic"] = 1
    portaudio.plugged_in = ["usb", "mic"]

    listen(core)

    assert open_devices(portaudio) == ["mic"]
    assert AudioInputSource.active_device_name() == "ALSA: mic"
    assert core.config.audio.audio_device == 1


def test_an_equal_card_plugged_in_during_the_restart_does_not_become_the_choice(
    portaudio: FakePortAudio,
) -> None:
    """It gets the lower card number, and with it the id that the other had. The
    chosen card keeps its index, as another input went."""
    card, new_card = "USB Audio: - (hw:2,0)", "USB Audio: - (hw:1,0)"
    portaudio.plugged_in = ["line", card]
    core = a_core(always_on=False, audio=AudioConfig())
    assert AudioInputSource.restart_portaudio(core)
    core.audio_service.select_device(1)
    portaudio.busy[card] = 1
    portaudio.plugged_in = [new_card, card]

    listen(core)
    assert open_devices(portaudio) == [card]
    status = core.audio_service.input_status()
    assert (status.active_id, status.reason) == (status.chosen_id, None)

    later = core.config.audio.model_copy(update={"delay_ms": 5})
    core.audio_service.apply_audio_config(later)
    assert open_devices(portaudio) == [card]


def test_a_stand_in_that_opens_after_the_restart_does_not_become_the_choice(
    portaudio: FakePortAudio,
) -> None:
    card = "USB Audio: - (hw:1,0)"
    portaudio.plugged_in = [card]
    chosen = AudioConfig(
        audio_device=0,
        audio_device_name="ALSA: mic",
        audio_device_id=input_id("ALSA: mic"),
    )
    core = a_core(always_on=False, audio=chosen)
    assert AudioInputSource.restart_portaudio(core)
    portaudio.busy[card] = 1

    listen(core)

    assert open_devices(portaudio) == [card]
    assert core.config.audio.audio_device_id == chosen.audio_device_id


def test_an_input_that_went_is_replaced_by_the_default_after_the_restart(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sound system changes with it: the inputs have another host API."""
    core = a_core(always_on=False, audio=MIC)
    portaudio.busy["mic"] = 1
    portaudio.plugged_in = ["usb", "line"]
    monkeypatch.setitem(portaudio.default.device, "input", 1)
    portaudio.during_a_restart = lambda: monkeypatch.setattr(
        portaudio, "query_hostapis", lambda: ({"name": "JACK"},)
    )

    listen(core)

    assert open_devices(portaudio) == ["line"]
    assert AudioInputSource.active_device_name() == "JACK: line"
    assert core.config.audio.audio_device == 1
    assert core.config.audio.audio_device_name == "ALSA: mic"  # still chosen


def test_the_default_input_is_found_in_the_list_after_the_restart(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The microphone stays busy. The default input has an index that the list
    before the restart didn't have."""
    core = a_core(always_on=False, audio=MIC)
    portaudio.busy["mic"] = 2
    portaudio.plugged_in = ["usb", "mic", "line"]
    monkeypatch.setitem(portaudio.default.device, "input", 2)

    listen(core)

    assert open_devices(portaudio) == ["line"]
    assert AudioInputSource.active_device_name() == "ALSA: line"


def test_inputs_that_change_between_the_restarts_do_not_mislead_the_fallback(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another input is plugged in between the first restart and the second."""
    core = a_core(always_on=False, audio=MIC)
    portaudio.busy["mic"] = 2
    lists = [["mic", "line"], ["usb", "mic", "line"]]

    def plug_in() -> None:
        portaudio.plugged_in = lists.pop(0)
        portaudio.default.device["input"] = portaudio.plugged_in.index("line")

    monkeypatch.setitem(portaudio.default.device, "input", 0)  # put back after
    portaudio.during_a_restart = plug_in

    listen(core)

    assert lists == []
    assert open_devices(portaudio) == ["line"]
    assert AudioInputSource.active_device_name() == "ALSA: line"


def test_a_stream_that_does_not_start_is_closed_before_the_restart(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A restart ends every stream of the process, so LedFx closes its own."""
    core = a_core(always_on=False, audio=MIC)
    stuck = FakeStream("mic")
    start = MagicMock(side_effect=portaudio.PortAudioError("Device unavailable"))
    monkeypatch.setattr(stuck, "start", start)
    opens = MagicMock(side_effect=[stuck, FakeStream("mic")])
    monkeypatch.setattr(portaudio, "InputStream", opens)
    open_at_restart: list[bool] = []
    portaudio.during_a_restart = lambda: open_at_restart.append(stuck.is_open)

    listen(core)

    assert open_at_restart == [False]
    assert AudioInputSource.active_device_name() == "ALSA: mic"
