"""PortAudio restarts to look at the devices again, which ends its streams.

The process has one PortAudio, which the cores of in-place restarts share. So
only a core that runs may restart it, nothing opens a stream meanwhile, and
the device list can be read all the time.
"""

import ctypes
import sys
import threading
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ledfx import audio_devices
from ledfx.audio_inputs import input_id
from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    AudioInputSource,
)
from tests.test_utilities.audio_core import (
    MICROPHONE,
    a_core,
    an_effect_callback,
    short_wait,
    stop_audio,
)
from tests.test_utilities.fake_portaudio import (
    FakePortAudio,
    FakeStream,
    listen,
    open_devices,
    portaudio,
)

__all__ = ["portaudio", "short_wait"]  # fixtures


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


class FakeCom:
    """Windows' COM, which a thread has once it asked for it."""

    def __init__(self) -> None:
        self.asked_by: list[int] = []

    def CoInitializeEx(self, _reserved: None, _kind: int) -> int:
        is_first = threading.get_ident() not in self.asked_by
        self.asked_by.append(threading.get_ident())
        return 0 if is_first else 1

    def CoUninitialize(self) -> None:
        self.asked_by.remove(threading.get_ident())


def test_an_input_opens_at_the_first_try_on_any_thread(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Windows, PortAudio starts a stream only on a thread that has COM."""
    com = FakeCom()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(ole32=com), raising=False)

    def start(_: FakeStream) -> None:
        if threading.get_ident() not in com.asked_by:
            raise portaudio.PortAudioError("Unanticipated host error")

    monkeypatch.setattr(FakeStream, "start", start)
    core = a_core(always_on=False, audio=MICROPHONE)

    on_a_thread(lambda: listen(core)).join(timeout=10)

    assert open_devices(portaudio) == ["mic"]
    assert len(portaudio.streams) == 1
    assert com.asked_by == []


@pytest.mark.skipif(sys.platform != "win32", reason="COM is Windows'")
def test_windows_gives_com_to_the_thread() -> None:
    ole32 = ctypes.windll.ole32 if sys.platform == "win32" else FakeCom()
    already_there: list[bool] = []

    def ask() -> None:
        already_there.append(ole32.CoInitializeEx(None, 2) == 1)
        ole32.CoUninitialize()

    def work() -> None:
        ask()
        with audio_module.com_on_this_thread():
            ask()
        ask()

    on_a_thread(work).join(timeout=10)
    assert already_there == [False, True, False]


def test_the_devices_can_be_read_while_portaudio_restarts(
    portaudio: FakePortAudio,
) -> None:
    core = a_core(always_on=False, audio=MICROPHONE)
    hold = Hold()
    portaudio.during_a_restart = hold
    portaudio.plugged_in = ["usb", "mic"]
    restarting = threading.Thread(
        target=AudioInputSource.restart_portaudio, args=(core,), daemon=True
    )
    restarting.start()
    assert hold.began.wait(timeout=5)

    assert audio_devices.input_devices() == {0: "ALSA: mic"}
    assert audio_devices.default_device_index() == 0
    hold.let_go.set()
    restarting.join(timeout=5)
    assert audio_devices.input_devices() == {0: "ALSA: usb", 1: "ALSA: mic"}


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
    core = a_core(always_on=False, audio=MICROPHONE)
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
    core = a_core(always_on=False, audio=MICROPHONE)
    late = FakeStream("mic")
    monkeypatch.setattr(late, "start", lambda: setattr(core, "stopping", True))
    stop = MagicMock()
    monkeypatch.setattr(late, "stop", stop)
    monkeypatch.setattr(portaudio, "InputStream", MagicMock(return_value=late))

    listen(core)

    assert not late.is_open
    stop.assert_not_called()


@pytest.mark.parametrize("chosen", [AudioConfig(), MICROPHONE])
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
    old_core = a_core(always_on=False, audio=MICROPHONE)
    listen(old_core)
    hold = Hold()
    portaudio.streams[0].on_close = hold
    refreshing = on_a_thread(old_core.audio_service.handle_device_list_change)
    assert hold.began.wait(timeout=5)
    stop_audio(old_core)

    new_core = a_core(always_on=False, audio=MICROPHONE)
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
    old_core = a_core(always_on=False, audio=MICROPHONE)
    listen(old_core)
    stop_audio(old_core)
    new_core = a_core(always_on=False, audio=MICROPHONE)
    listen(new_core)

    old_core.audio_service.handle_device_list_change()

    assert open_devices(portaudio) == ["mic"]
    assert AudioInputSource.stream_active()


def test_a_portaudio_that_did_not_come_back_is_started_again(
    portaudio: FakePortAudio,
) -> None:
    """A restart ends PortAudio and starts it. If the start failed, the next
    restart had nothing to end, gave up there, and so did all after it."""
    core = a_core(always_on=False, audio=MICROPHONE)
    listen(core)
    portaudio.failing_starts = 1

    core.audio_service.handle_device_list_change()

    assert open_devices(portaudio) == ["mic"]


@pytest.mark.usefixtures("short_wait")
def test_the_next_core_opens_its_stream_after_a_restart_under_way(
    portaudio: FakePortAudio,
) -> None:
    """PortAudio itself hangs as it restarts for the old core."""
    old_core = a_core(always_on=False, audio=MICROPHONE)
    listen(old_core)
    hold = Hold()
    portaudio.during_a_restart = hold
    refreshing = on_a_thread(old_core.audio_service.handle_device_list_change)
    assert hold.began.wait(timeout=5)
    stop_audio(old_core)

    new_core = a_core(always_on=False, audio=MICROPHONE)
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
    core = a_core(always_on=False, audio=MICROPHONE)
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
    core = a_core(always_on=False, audio=MICROPHONE)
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
    core = a_core(always_on=False, audio=MICROPHONE)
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
    core = a_core(always_on=False, audio=MICROPHONE)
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
    core = a_core(always_on=False, audio=MICROPHONE)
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
    core = a_core(always_on=False, audio=MICROPHONE)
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
