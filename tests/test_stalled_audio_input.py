"""LedFx opens its audio input again when PortAudio's stream ends or sends no more
blocks, as when a PulseAudio server went away. Before, the lights stayed dark
until somebody restarted LedFx.

The loop's clock is a fake one: advance moves it and fires the watch's checks.
"""

import logging
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from ledfx import audio_devices, pipewire_route
from ledfx.api import websocket
from ledfx.api.v2.models.audio import AudioDevices
from ledfx.audio_inputs import input_id
from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    AudioAnalysisSource,
    AudioInputSource,
    PortAudioDevices,
)
from ledfx.events import Event
from ledfx.pipewire_route import is_stalled_when_quiet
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
from tests.test_utilities.logged import logged

__all__ = ["portaudio", "short_wait"]  # fixtures

HOUR = 3600.0
MINUTES = 180.0  # LedFx hears silence all the while, which takes the test time
LOOPBACK = "Speakers [Loopback]"


@pytest.fixture(autouse=True)
def not_linux(monkeypatch: pytest.MonkeyPatch) -> None:
    """There a quiet stream has always stalled, but for a loopback. The tests about
    Linux say so (Linux)."""
    monkeypatch.setattr(pipewire_route, "sys", SimpleNamespace(platform="darwin"))


@pytest.fixture
def core(portaudio: FakePortAudio) -> MagicMock:
    """A LedFx whose effect listens to the microphone."""
    core = a_core(always_on=False, audio=MICROPHONE)
    listen(core)
    core.loop.run_ready()
    return core


@pytest.fixture
def loopback_core(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> MagicMock:
    """One that listens to what a Windows computer plays."""
    monkeypatch.setattr(
        portaudio, "query_hostapis", lambda: ({"name": "Windows WASAPI"},)
    )
    portaudio.plugged_in = [LOOPBACK]
    chosen = AudioConfig(
        audio_device=0, audio_device_name=f"Windows WASAPI: {LOOPBACK}"
    )
    core = a_core(always_on=False, audio=chosen)
    assert AudioInputSource.restart_portaudio(core)
    listen(core)
    core.loop.run_ready()
    assert open_devices(portaudio) == [LOOPBACK]
    return core


def source_of(core: MagicMock) -> AudioAnalysisSource:
    source = core.audio_service.source
    assert isinstance(source, AudioAnalysisSource)
    return source


def play(core: MagicMock, stream: FakeStream, seconds: float) -> None:
    """The stream sends blocks for this long, all silent."""
    for _ in range(int(seconds / 0.5)):
        stream.send_silence()
        core.loop.advance(0.5)


class Opens:
    """When LedFx opened a stream, or tried to, in seconds from now."""

    def __init__(self, core: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
        start = core.loop.time()
        self.times: list[float] = []
        activate = AudioInputSource.activate

        def open_and_note(source: AudioInputSource, list_again: bool = True) -> None:
            self.times.append(core.loop.time() - start)
            activate(source, list_again)

        monkeypatch.setattr(AudioInputSource, "activate", open_and_note)


def test_a_stream_that_sends_no_more_blocks_is_opened_again_once(
    core: MagicMock, portaudio: FakePortAudio
) -> None:
    [dead] = portaudio.streams
    play(core, dead, 10)

    core.loop.advance(2.4)  # one check without a block
    assert dead.is_open
    core.loop.advance(5.0)

    assert not dead.is_open
    [_, new] = portaudio.streams
    play(core, new, 60)
    assert len(portaudio.streams) == 2
    assert open_devices(portaudio) == ["mic"]


def test_a_silent_room_is_not_a_stall(
    core: MagicMock, portaudio: FakePortAudio
) -> None:
    [stream] = portaudio.streams
    play(core, stream, 600)
    assert portaudio.streams == [stream]
    assert stream.is_open


def test_a_stream_that_ended_is_opened_again(
    core: MagicMock, portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PortAudio ends a stream whose callback raised."""
    [ended] = portaudio.streams
    play(core, ended, 10)
    with monkeypatch.context() as broken:
        broken.setattr(
            source_of(core), "pre_process_audio", MagicMock(side_effect=ValueError)
        )
        ended.send_silence()
    assert not ended.active

    core.loop.advance(5.0)

    assert not ended.is_open
    assert open_devices(portaudio) == ["mic"]


def test_a_loopback_that_ended_is_opened_again(
    loopback_core: MagicMock, portaudio: FakePortAudio
) -> None:
    ended = portaudio.streams[-1]
    ended.active = False

    loopback_core.loop.advance(5.0)

    assert not ended.is_open
    assert open_devices(portaudio) == [LOOPBACK]


def test_a_loopback_of_a_computer_that_plays_nothing_is_left_alone(
    loopback_core: MagicMock,
    portaudio: FakePortAudio,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    streams = list(portaudio.streams)
    caplog.clear()

    loopback_core.loop.advance(MINUTES)

    assert portaudio.streams == streams
    assert open_devices(portaudio) == [LOOPBACK]
    assert caplog.records == []


@pytest.fixture
def browser() -> Iterator[None]:
    with patch.dict(websocket.WEB_AUDIO_CLIENTS, {"desk": 48000}, clear=True):
        yield


@pytest.mark.usefixtures("browser")
def test_a_browser_that_sends_nothing_is_left_alone(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = a_core(
        always_on=False,
        audio=AudioConfig(audio_device=1, audio_device_name="WEB AUDIO: desk"),
    )
    listen(core)
    opened = AudioInputSource._stream
    assert isinstance(opened, websocket.WebAudioStream)
    opens = Opens(core, monkeypatch)

    # Not an hour: LedFx hears 60 blocks of silence a second meanwhile. A microphone
    # is tried again after 5 seconds.
    core.loop.advance(60.0)

    assert opens.times == []
    assert AudioInputSource._stream is opened
    assert portaudio.streams == []


@pytest.mark.usefixtures("browser")
def test_a_microphone_chosen_again_after_a_browser_starts_over(
    core: MagicMock, portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.loop.advance(35.0)  # three tries
    core.audio_service.select_device(1)
    core.loop.run_ready()
    assert open_devices(portaudio) == []
    core.audio_service.select_device(0)
    opens = Opens(core, monkeypatch)

    core.loop.advance(15.0)

    assert opens.times == [5, 15]


class Linux:
    """A Linux with these sound servers, as LedFx can see them."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self._folder = folder
        self._monkeypatch = monkeypatch
        self.pipewire_is_away = False
        monkeypatch.setattr(pipewire_route, "sys", SimpleNamespace(platform="linux"))
        monkeypatch.setattr(pipewire_route, "PROC", folder / "proc")
        monkeypatch.setattr(
            pipewire_route, "SYSTEM_CLIENT_CONF", str(folder / "etc" / "client.conf")
        )
        for name in ("PULSE_SERVER", "PULSE_RUNTIME_PATH", "PULSE_CLIENTCONFIG"):
            monkeypatch.delenv(name, raising=False)
        for name in ("HOME", "USERPROFILE"):  # the second on Windows
            monkeypatch.setenv(name, str(folder / "home"))
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(folder))

    def run_pulse_server(self, process: str) -> None:
        command = self._folder / "proc" / "42" / "comm"
        command.parent.mkdir(parents=True)
        command.write_text(f"{process}\n")
        (self._folder / "pulse").mkdir()
        (self._folder / "pulse" / "pid").write_text("42\n")

    def listen_to(
        self, portaudio: FakePortAudio, full_name: str, *others: str
    ) -> MagicMock:
        host_api, name = full_name.split(": ", 1)
        self._monkeypatch.setattr(
            portaudio, "query_hostapis", lambda: ({"name": host_api},)
        )
        portaudio.plugged_in = [name, *others]
        chosen = AudioConfig(audio_device=0, audio_device_name=full_name)
        core = a_core(always_on=False, audio=chosen)
        self._monkeypatch.setattr(
            core.audio_service, "pipewire_is_away", lambda: self.pipewire_is_away
        )
        assert AudioInputSource.restart_portaudio(core)
        listen(core)
        core.loop.run_ready()
        assert open_devices(portaudio) == [name]
        return core


@pytest.fixture
def linux(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Linux:
    return Linux(tmp_path, monkeypatch)


CARD = "USB Audio: - (hw:1,0)"
MONITOR = "speakers.monitor"


@pytest.mark.parametrize(
    ("host_api", "name", "server", "address", "expected"),
    [
        ("ALSA", CARD, None, None, True),
        ("JACK Audio Connection Kit", CARD, None, None, False),
        ("PulseAudio", MONITOR, "pulseaudio", None, True),
        ("PulseAudio", MONITOR, "pipewire-pulse", None, False),
        # A server that LedFx doesn't know: elsewhere, or seen from a container.
        ("PulseAudio", MONITOR, "pulseaudio", "tcp:music.local", False),
        ("PulseAudio", MONITOR, None, None, False),
        # These can lead to PipeWire, and end by themselves when PulseAudio goes.
        ("ALSA", "pulse", "pulseaudio", None, False),
        ("ALSA", "default", "pulseaudio", None, False),
    ],
)
def test_where_a_quiet_stream_has_stalled_on_linux(
    linux: Linux,
    monkeypatch: pytest.MonkeyPatch,
    host_api: str,
    name: str,
    server: str | None,
    address: str | None,
    expected: bool,
) -> None:
    if server is not None:
        linux.run_pulse_server(server)
    if address is not None:
        monkeypatch.setenv("PULSE_SERVER", address)
    assert is_stalled_when_quiet(host_api, name) == expected


@pytest.mark.parametrize(
    ("platform", "expected"),
    # FreeBSD has PipeWire too.
    [("win32", True), ("darwin", True), ("freebsd14", False)],
)
@pytest.mark.parametrize("name", ["default", "Microphone", CARD])
def test_where_a_quiet_stream_has_stalled_on_other_systems(
    platform: str, expected: bool, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipewire_route, "sys", SimpleNamespace(platform=platform))
    assert is_stalled_when_quiet("ALSA", name) == expected


USER_CONF = "home/.config/pulse/client.conf"
NAMES_A_SERVER = "autospawn = no\n default-server = tcp:music.local\n"


@pytest.mark.parametrize(
    ("place", "text", "expected"),
    [
        (USER_CONF, NAMES_A_SERVER, False),
        ("home/.pulse/client.conf", NAMES_A_SERVER, False),
        ("etc/client.conf", NAMES_A_SERVER, False),
        ("srv/client.conf", NAMES_A_SERVER, False),  # PULSE_CLIENTCONFIG
        (USER_CONF, "; default-server = a\n# default-server = b\n", True),
        (USER_CONF, None, False),  # it can't be read
    ],
)
def test_a_client_conf_can_name_another_pulse_server(
    linux: Linux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    place: str,
    text: str | None,
    expected: bool,
) -> None:
    linux.run_pulse_server("pulseaudio")
    monkeypatch.setenv("PULSE_CLIENTCONFIG", str(tmp_path / "srv" / "client.conf"))
    conf = tmp_path / place
    conf.parent.mkdir(parents=True)
    if text is None:
        conf.mkdir()
    else:
        conf.write_text(text)
    assert is_stalled_when_quiet("PulseAudio", MONITOR) == expected


def test_pulseaudio_can_have_another_folder(
    linux: Linux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    linux.run_pulse_server("pulseaudio")
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    assert not is_stalled_when_quiet("PulseAudio", MONITOR)
    monkeypatch.setenv("PULSE_RUNTIME_PATH", str(tmp_path / "pulse"))
    assert is_stalled_when_quiet("PulseAudio", MONITOR)


def test_a_pipewire_stream_that_nobody_linked_is_left_alone(
    linux: Linux, portaudio: FakePortAudio, caplog: pytest.LogCaptureFixture
) -> None:
    """Also while LedFx doesn't watch PipeWire. PipeWire would link a new one to
    the default source, a microphone, say."""
    core = linux.listen_to(portaudio, "ALSA: pipewire")
    streams = list(portaudio.streams)
    caplog.clear()

    core.loop.advance(MINUTES)

    assert portaudio.streams == streams
    assert streams[-1].is_open
    assert caplog.records == []


def test_a_stream_of_a_real_pulseaudio_that_went_is_opened_again(
    linux: Linux, portaudio: FakePortAudio
) -> None:
    linux.run_pulse_server("pulseaudio")
    core = linux.listen_to(portaudio, f"PulseAudio: {MONITOR}")
    dead = portaudio.streams[-1]

    core.loop.advance(5.0)

    assert not dead.is_open
    assert open_devices(portaudio) == [MONITOR]


def test_an_alsa_stream_whose_pulseaudio_went_is_opened_again(
    linux: Linux, portaudio: FakePortAudio
) -> None:
    """It ends with its server. PipeWire is there, and only shares the screen."""
    linux.run_pulse_server("pulseaudio")
    core = linux.listen_to(portaudio, "ALSA: pulse")
    ended = portaudio.streams[-1]
    core.loop.advance(60.0)
    assert ended.is_open  # quiet, and left alone
    ended.active = False

    core.loop.advance(5.0)

    assert not ended.is_open
    assert open_devices(portaudio) == ["pulse"]


def test_a_card_chosen_instead_of_pipewire_does_not_wait_for_it(
    linux: Linux, portaudio: FakePortAudio
) -> None:
    core = linux.listen_to(portaudio, "ALSA: pipewire", CARD)
    portaudio.busy = {"pipewire": 1000, CARD: 1000}
    portaudio.streams[-1].active = False
    core.loop.advance(5.0)
    linux.pipewire_is_away = True

    core.audio_service.select_device(1)
    assert open_devices(portaudio) == []
    portaudio.busy = {"pipewire": 1000}
    core.loop.advance(60.0)

    assert open_devices(portaudio) == [CARD]


def test_an_ended_stream_is_opened_again_once_pipewire_is_there(
    linux: Linux, portaudio: FakePortAudio
) -> None:
    """The watch on PipeWire goes first."""
    core = linux.listen_to(portaudio, "ALSA: pipewire")
    ended = portaudio.streams[-1]
    ended.active = False
    linux.pipewire_is_away = True
    core.loop.advance(60.0)
    assert ended.is_open

    linux.pipewire_is_away = False
    core.loop.advance(5.0)

    assert not ended.is_open
    assert open_devices(portaudio) == ["pipewire"]


@pytest.mark.parametrize("ends", [True, False])
def test_a_sound_card_does_not_wait_for_pipewire(
    linux: Linux, portaudio: FakePortAudio, ends: bool
) -> None:
    core = linux.listen_to(portaudio, f"ALSA: {CARD}")
    linux.pipewire_is_away = True
    dead = portaudio.streams[-1]
    dead.active = not ends

    core.loop.advance(5.0)

    assert not dead.is_open
    assert open_devices(portaudio) == [CARD]


def test_a_source_that_is_gone_is_not_opened_by_its_old_name(
    linux: Linux, portaudio: FakePortAudio
) -> None:
    """A Bluetooth speaker went, and its stream ended. pipewire-pulse would take
    the name and give the default source."""
    core = linux.listen_to(portaudio, "PulseAudio: bluetooth.monitor")
    ended = portaudio.streams[-1]
    ended.active = False
    portaudio.plugged_in = ["Default Source"]

    core.loop.advance(60.0)

    assert portaudio.streams[-1] is ended
    assert not ended.is_open
    portaudio.plugged_in = ["Default Source", "bluetooth.monitor"]
    core.loop.advance(60.0)
    assert open_devices(portaudio) == ["bluetooth.monitor"]


def test_a_stream_that_portaudio_no_longer_knows_has_ended(
    loopback_core: MagicMock,
    portaudio: FakePortAudio,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def ask(_stream: FakeStream) -> bool:
        raise portaudio.PortAudioError("Invalid stream pointer")

    stream = portaudio.streams[-1]
    monkeypatch.setattr(
        FakeStream, "active", property(ask, lambda _stream, _value: None), raising=False
    )

    loopback_core.loop.advance(5.0)

    assert not stream.is_open
    assert open_devices(portaudio) == [LOOPBACK]


def test_nothing_is_opened_again_once_nothing_listens(
    core: MagicMock, portaudio: FakePortAudio
) -> None:
    """The stream sends nothing more, and closes as it is idle."""
    [stream] = portaudio.streams
    core.loop.advance(2.5)
    core.audio_service.unsubscribe(an_effect_callback)

    core.loop.advance(HOUR)

    assert portaudio.streams == [stream]
    assert not stream.is_open
    assert core.loop.armed_timers == []


def test_no_try_goes_on_once_nothing_listens(
    core: MagicMock, portaudio: FakePortAudio
) -> None:
    portaudio.plugged_in = []
    portaudio.busy["mic"] = 1
    core.loop.advance(5.0)
    assert open_devices(portaudio) == []
    core.audio_service.unsubscribe(an_effect_callback)
    portaudio.plugged_in = ["mic"]

    core.loop.advance(HOUR)

    assert open_devices(portaudio) == []


def test_an_effect_that_hangs_is_not_a_stall(
    core: MagicMock, portaudio: FakePortAudio
) -> None:
    """A close would wait for it, for ever."""
    [stream] = portaudio.streams
    play(core, stream, 1)  # the first block is short
    began, let_go = threading.Event(), threading.Event()

    def hang() -> None:
        began.set()
        let_go.wait(timeout=10)

    core.audio_service.subscribe(hang)
    sending = threading.Thread(target=stream.send_silence, daemon=True)
    sending.start()
    assert began.wait(timeout=5)

    core.loop.advance(HOUR)
    still_open = stream.is_open
    let_go.set()
    sending.join(timeout=5)

    assert still_open
    assert portaudio.streams == [stream]


def test_an_input_that_never_sends_is_tried_ever_more_rarely(
    core: MagicMock,
    portaudio: FakePortAudio,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    opens = Opens(core, monkeypatch)
    portaudio.during_a_restart = MagicMock()

    core.loop.advance(300.0)

    # 5 s, 10 s, 20 s, 40 s, and then every 60 s.
    assert opens.times == [5, 15, 35, 75, 135, 195, 255]
    # Each open succeeds, so PortAudio needs no restart.
    portaudio.during_a_restart.assert_not_called()
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1


def test_the_first_block_makes_the_next_wait_short_again(
    core: MagicMock,
    portaudio: FakePortAudio,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="ledfx.stall_watch")
    core.loop.advance(75.0)  # four tries
    play(core, portaudio.streams[-1], 2.5)
    told = [r for r in caplog.records if r.name == "ledfx.stall_watch"]
    assert [r.levelno for r in told] == [logging.WARNING, logging.INFO]
    opens = Opens(core, monkeypatch)

    core.loop.advance(15.0)

    assert opens.times == [5, 15]


def test_a_stream_that_ends_at_once_each_time_is_tried_ever_more_rarely(
    core: MagicMock, portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A block before the end doesn't make it a stream that works."""

    def send_a_block_and_end(stream: FakeStream) -> None:
        stream.send_silence()  # can be short, and is dropped then
        stream.send_silence()
        stream.active = False

    monkeypatch.setattr(FakeStream, "start", send_a_block_and_end)
    opens = Opens(core, monkeypatch)

    core.loop.advance(80.0)

    assert opens.times == [5, 15, 35, 75]


@pytest.mark.parametrize("ends_on_an_error", [True, False])
def test_a_callback_that_fails_on_every_block_is_a_stall(
    core: MagicMock,
    portaudio: FakePortAudio,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    ends_on_an_error: bool,
) -> None:
    """PortAudio ends the stream, but not with PulseAudio: there it goes on, and
    says that it is active."""
    monkeypatch.setattr(
        source_of(core), "pre_process_audio", MagicMock(side_effect=ValueError)
    )
    opens = Opens(core, monkeypatch)

    for _ in range(160):
        stream = portaudio.streams[-1]
        stream.ends_on_an_error = ends_on_an_error
        if stream.active:
            stream.send_silence()
        core.loop.advance(0.5)

    assert opens.times == [5, 15, 35, 75]
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1


def test_a_stream_opened_for_another_reason_gets_the_whole_wait(
    core: MagicMock, portaudio: FakePortAudio
) -> None:
    core.loop.advance(4.0)  # one check without a block
    source_of(core).reopen_stream()
    core.loop.advance(4.0)
    assert len(portaudio.streams) == 2
    core.loop.advance(1.0)
    assert len(portaudio.streams) == 3


def test_an_open_that_fails_after_a_stall_is_tried_again(
    core: MagicMock, portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    portaudio.busy["mic"] = 1000
    opens = Opens(core, monkeypatch)
    core.loop.advance(20.0)
    assert opens.times == [5, 15]
    assert open_devices(portaudio) == []

    portaudio.busy["mic"] = 0
    core.loop.advance(15.0)

    assert opens.times == [5, 15, 35]
    assert open_devices(portaudio) == ["mic"]


def test_an_input_that_is_listed_again_after_a_stall_is_opened(
    core: MagicMock, portaudio: FakePortAudio
) -> None:
    """The sound server went away, and its inputs with it. PortAudio looks for
    them only when it starts."""
    portaudio.busy["mic"] = 1  # the first open: it is still in PortAudio's list
    portaudio.plugged_in = []
    core.loop.advance(5.0)
    assert open_devices(portaudio) == []

    portaudio.plugged_in = ["usb", "mic"]
    core.loop.advance(10.0)

    assert open_devices(portaudio) == ["mic"]


class Outage:
    """The sound server goes away. Its input is still in PortAudio's list, but
    doesn't open, or it is no longer listed."""

    def __init__(self, portaudio: FakePortAudio, is_listed: bool) -> None:
        self.portaudio = portaudio
        self.is_listed = is_listed

    def begin(self, name: str) -> None:
        self.portaudio.busy[name] = 1000
        if not self.is_listed:
            self.portaudio.plugged_in.remove(name)

    def end(self, *plugged_in: str) -> None:
        self.portaudio.busy.clear()
        self.portaudio.plugged_in = list(plugged_in)


@pytest.fixture(params=["busy", "missing"])
def outage(portaudio: FakePortAudio, request: pytest.FixtureRequest) -> Outage:
    return Outage(portaudio, is_listed=request.param == "busy")


@pytest.fixture
def two_inputs_core(portaudio: FakePortAudio) -> MagicMock:
    """One that listens to the microphone. The line input is the default one."""
    portaudio.plugged_in = ["line", "mic"]
    chosen = AudioConfig(audio_device=1, audio_device_name="ALSA: mic")
    core = a_core(always_on=False, audio=chosen)
    assert AudioInputSource.restart_portaudio(core)
    listen(core)
    core.loop.run_ready()
    assert open_devices(portaudio) == ["mic"]
    return core


def opened(portaudio: FakePortAudio) -> set[str]:
    return {stream.device_name for stream in portaudio.streams}


def test_no_other_input_is_opened_after_a_stall(
    two_inputs_core: MagicMock, portaudio: FakePortAudio, outage: Outage
) -> None:
    """Before, LedFx stayed on the default input: a microphone that nobody
    chose, say."""
    core = two_inputs_core
    outage.begin("mic")
    core.loop.advance(120.0)
    assert opened(portaudio) == {"mic"}
    assert open_devices(portaudio) == []

    outage.end("mic", "line")  # it comes back with another index
    core.loop.advance(60.0)

    assert opened(portaudio) == {"mic"}
    assert open_devices(portaudio) == ["mic"]
    assert core.config.audio.audio_device == 0


def test_an_unplugged_input_gets_a_stand_in_also_after_a_stall(
    two_inputs_core: MagicMock, portaudio: FakePortAudio
) -> None:
    Outage(portaudio, is_listed=False).begin("mic")
    two_inputs_core.loop.advance(20.0)

    two_inputs_core.audio_service.handle_device_list_change()

    assert open_devices(portaudio) == ["line"]


@pytest.mark.parametrize("chosen_is_listed", [True, False])
def test_a_stand_in_that_stalls_is_opened_again(
    portaudio: FakePortAudio,
    outage: Outage,
    chosen_is_listed: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The chosen input was busy or away, so LedFx listened to another."""
    inputs = ["other", "line", *(["mic"] if chosen_is_listed else [])]
    portaudio.plugged_in = list(inputs)
    portaudio.busy["mic"] = 1000
    core = a_core(always_on=False, audio=MICROPHONE)
    with monkeypatch.context() as at_first:
        at_first.setitem(portaudio.default.device, "input", 1)
        assert AudioInputSource.restart_portaudio(core)
        listen(core)
    core.loop.run_ready()
    assert open_devices(portaudio) == ["line"]

    outage.begin("line")
    core.loop.advance(20.0)
    assert open_devices(portaudio) == []
    outage.end(*inputs)
    portaudio.busy["mic"] = 1000
    core.loop.advance(60.0)

    assert opened(portaudio) == {"line"}
    assert open_devices(portaudio) == ["line"]


def test_an_hour_of_failed_tries_is_quiet(
    two_inputs_core: MagicMock,
    portaudio: FakePortAudio,
    outage: Outage,
    caplog: pytest.LogCaptureFixture,
) -> None:
    core = two_inputs_core
    list_changes: list[Event] = []
    core.events.add_listener(list_changes.append, Event.AUDIO_DEVICE_LIST_CHANGED)
    core.config_store.request_save.reset_mock()
    caplog.set_level(logging.INFO)
    caplog.clear()

    outage.begin("mic")
    core.loop.advance(5.0)
    first, *reasons = caplog.records
    assert (first.name, first.levelno) == ("ledfx.stall_watch", logging.WARNING)
    assert reasons  # why it didn't open, once
    assert {record.levelno for record in reasons} == {logging.WARNING}
    caplog.clear()
    core.loop.advance(HOUR)

    assert caplog.records == []
    # When the input is gone, that is told and saved once.
    changes = 0 if outage.is_listed else 1
    assert len(list_changes) == changes
    assert core.config_store.request_save.call_count == changes

    # Only the tries are quiet.
    portaudio.busy["line"] = 1000
    core.audio_service.handle_device_list_change()
    core.loop.run_ready()
    assert logged(caplog, "ledfx.effects.audio")


def test_an_input_that_stays_busy_is_opened_twice_a_try(
    two_inputs_core: MagicMock, portaudio: FakePortAudio
) -> None:
    """Once more after a restart of PortAudio, and not a third time as its own
    stand-in."""
    portaudio.busy["mic"] = 1000
    two_inputs_core.loop.advance(35.0)  # three tries
    assert portaudio.busy["mic"] == 1000 - 3 * 2


def another_effect_callback() -> None:
    """A second subscriber."""


def start_another_effect(core: MagicMock) -> None:
    core.audio_service.subscribe(another_effect_callback)


def change_the_delay(core: MagicMock) -> None:
    changed = core.config.audio.model_copy(update={"delay_ms": 40})
    core.audio_service.apply_audio_config(changed)


@pytest.fixture
def three_inputs_core(portaudio: FakePortAudio) -> MagicMock:
    """One that listens to the microphone, which is neither the default input
    nor the last: another one gets its index when it goes."""
    portaudio.plugged_in = ["line", "mic", "aux"]
    chosen = AudioConfig(audio_device=1, audio_device_name="ALSA: mic")
    core = a_core(always_on=False, audio=chosen)
    assert AudioInputSource.restart_portaudio(core)
    listen(core)
    core.loop.run_ready()
    return core


@pytest.mark.parametrize("ask_for_sound", [start_another_effect, change_the_delay])
def test_an_open_between_two_tries_opens_no_other_input(
    three_inputs_core: MagicMock,
    portaudio: FakePortAudio,
    outage: Outage,
    ask_for_sound: Callable[[MagicMock], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core = three_inputs_core
    outage.begin("mic")
    core.loop.advance(5.0)
    assert core.config.audio.audio_device == (1 if outage.is_listed else None)
    core.loop.advance(15.0)
    opens = Opens(core, monkeypatch)

    ask_for_sound(core)

    assert opens.times == [0]  # at once
    assert opened(portaudio) == {"mic"}
    # aux has the index that the microphone had.
    assert core.config.audio.audio_device == (1 if outage.is_listed else None)
    core.loop.advance(60.0)
    assert opened(portaudio) == {"mic"}

    outage.end("line", "aux", "mic")
    core.loop.advance(60.0)
    assert opened(portaudio) == {"mic"}
    assert open_devices(portaudio) == ["mic"]
    assert core.config.audio.audio_device == 2


def test_an_input_that_is_back_is_opened_as_an_effect_starts(
    three_inputs_core: MagicMock, portaudio: FakePortAudio, outage: Outage
) -> None:
    outage.begin("mic")
    three_inputs_core.loop.advance(20.0)
    outage.end("line", "aux", "mic")

    start_another_effect(three_inputs_core)

    assert open_devices(portaudio) == ["mic"]


def test_another_input_chosen_during_an_outage_can_have_a_stand_in(
    three_inputs_core: MagicMock, portaudio: FakePortAudio
) -> None:
    portaudio.busy.update(mic=1000, aux=1000)
    three_inputs_core.loop.advance(20.0)

    three_inputs_core.audio_service.select_device(2)

    assert open_devices(portaudio) == ["line"]


def test_an_input_that_came_back_can_have_a_stand_in_again(
    three_inputs_core: MagicMock, portaudio: FakePortAudio
) -> None:
    core = three_inputs_core
    portaudio.busy["mic"] = 1000
    core.loop.advance(5.0)
    portaudio.busy.clear()
    core.loop.advance(10.0)
    assert open_devices(portaudio) == ["mic"]

    portaudio.busy["mic"] = 1000
    change_the_delay(core)

    assert open_devices(portaudio) == ["line"]


def test_what_other_threads_log_during_a_try_keeps_its_level(
    core: MagicMock, portaudio: FakePortAudio, caplog: pytest.LogCaptureFixture
) -> None:
    def warn_from_another_thread() -> None:
        logger = logging.getLogger("ledfx.effects.audio")
        thread = threading.Thread(target=logger.warning, args=("lost audio",))
        thread.start()
        thread.join()

    portaudio.busy["mic"] = 1000
    core.loop.advance(5.0)
    portaudio.during_a_restart = warn_from_another_thread
    caplog.clear()

    core.loop.advance(10.0)

    assert {record.message for record in caplog.records} == {"lost audio"}


def test_a_block_that_comes_as_the_stream_closes_does_not_end_the_tries(
    core: MagicMock, portaudio: FakePortAudio
) -> None:
    [stream] = portaudio.streams
    play(core, stream, 1)
    stream.on_close = stream.send_silence
    portaudio.busy["mic"] = 1000
    core.loop.advance(20.0)
    portaudio.busy.clear()

    core.loop.advance(60.0)

    assert open_devices(portaudio) == ["mic"]


def test_the_new_list_is_told_when_the_open_fails_for_no_known_reason(
    two_inputs_core: MagicMock,
    portaudio: FakePortAudio,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core = two_inputs_core
    list_changes: list[Event] = []
    core.events.add_listener(list_changes.append, Event.AUDIO_DEVICE_LIST_CHANGED)
    portaudio.plugged_in = ["line", "mic", "aux"]
    monkeypatch.setattr(
        source_of(core), "_activate_inner", MagicMock(side_effect=ValueError)
    )

    core.loop.advance(20.0)

    assert len(list_changes) == 1


@pytest.mark.parametrize("ends", [True, False])
def test_a_try_that_is_skipped_does_not_make_the_next_wait_longer(
    core: MagicMock,
    portaudio: FakePortAudio,
    monkeypatch: pytest.MonkeyPatch,
    ends: bool,
) -> None:
    """A callback is at work as the first try has its turn. A stream that ends
    just then is opened again at once."""
    source = source_of(core)
    opens = Opens(core, monkeypatch)
    change_stream = source._change_stream

    def in_an_unlucky_moment(change: Callable[..., None], *args: object) -> None:
        monkeypatch.setattr(source, "_change_stream", change_stream)
        portaudio.streams[0].active = not ends
        source._in_callback = not ends
        change_stream(change, *args)
        source._in_callback = False

    monkeypatch.setattr(source, "_change_stream", in_an_unlucky_moment)

    core.loop.advance(20.0)

    assert opens.times == ([5, 15] if ends else [10, 20])


def test_another_input_chosen_during_an_outage_is_tried_from_then_on(
    three_inputs_core: MagicMock, portaudio: FakePortAudio
) -> None:
    core = three_inputs_core
    portaudio.busy.update(line=1000, mic=1000, aux=1000)
    core.loop.advance(20.0)
    core.audio_service.select_device(2)
    assert open_devices(portaudio) == []

    # Neither the one from before nor the default one takes its place.
    portaudio.busy = {"aux": 1000}
    core.loop.advance(60.0)
    assert open_devices(portaudio) == []

    portaudio.busy = {}
    core.loop.advance(60.0)
    assert open_devices(portaudio) == ["aux"]


def test_a_server_chosen_during_an_outage_ends_the_tries(
    three_inputs_core: MagicMock,
    portaudio: FakePortAudio,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It connects again by itself."""
    core = three_inputs_core
    portaudio.busy["mic"] = 1000
    core.loop.advance(20.0)
    kitchen = AudioConfig(audio_device=3, audio_device_name="SENDSPIN: kitchen")
    core.audio_service.apply_audio_config(kitchen)
    portaudio.busy.clear()
    opens = Opens(core, monkeypatch)

    core.loop.advance(HOUR)

    assert opens.times == []
    assert open_devices(portaudio) == []


def test_a_delay_changed_during_an_outage_tells_of_no_stand_in(
    three_inputs_core: MagicMock,
    portaudio: FakePortAudio,
    caplog: pytest.LogCaptureFixture,
) -> None:
    Outage(portaudio, is_listed=False).begin("mic")
    three_inputs_core.loop.advance(20.0)
    caplog.clear()

    change_the_delay(three_inputs_core)

    assert len(logged(caplog, "ledfx.effects.audio")) == 1  # it isn't listed


class Hold:
    """A stream change under way until let go."""

    def __init__(self) -> None:
        self.began = threading.Event()
        self.let_go = threading.Event()

    def __call__(self) -> None:
        self.began.set()
        self.let_go.wait(timeout=10)


def while_a_reopening_waits_its_turn(
    core: MagicMock, meanwhile: Callable[[], object]
) -> None:
    """A stall is found just as another stream change begins."""
    source = source_of(core)
    seen = source._see_input()
    assert seen is not None
    hold = Hold()
    changing = threading.Thread(target=source._change_stream, args=(hold,), daemon=True)
    changing.start()
    assert hold.began.wait(timeout=5)
    source._change_stream(source._reopen_if_still_stalled, seen)
    meanwhile()
    hold.let_go.set()
    changing.join(timeout=5)


def test_a_reopening_that_waited_its_turn_opens_the_input(
    core: MagicMock, portaudio: FakePortAudio
) -> None:
    [dead] = portaudio.streams
    while_a_reopening_waits_its_turn(core, lambda: None)
    assert not dead.is_open
    assert open_devices(portaudio) == ["mic"]


def test_an_input_chosen_while_a_reopening_waits_its_turn_wins(
    portaudio: FakePortAudio,
) -> None:
    portaudio.plugged_in = ["mic", "usb"]
    core = a_core(always_on=False, audio=MICROPHONE)
    assert AudioInputSource.restart_portaudio(core)
    listen(core)

    while_a_reopening_waits_its_turn(core, lambda: core.audio_service.select_device(1))

    assert [stream.device_name for stream in portaudio.streams] == ["mic", "usb"]
    assert open_devices(portaudio) == ["usb"]


def listening_to(
    portaudio: FakePortAudio, plugged_in: list[str], chosen: AudioConfig
) -> MagicMock:
    portaudio.plugged_in = plugged_in
    core = a_core(always_on=False, audio=chosen)
    assert AudioInputSource.restart_portaudio(core)
    listen(core)
    core.loop.run_ready()
    return core


def open_indexes(portaudio: FakePortAudio) -> list[int]:
    return [stream.index for stream in portaudio.streams if stream.is_open]


@pytest.fixture
def twins_core(portaudio: FakePortAudio) -> MagicMock:
    """One that listens to the first of two inputs with the same name. The line
    input is the default one."""
    first = AudioConfig(audio_device=1, audio_device_name="ALSA: usb")
    core = listening_to(portaudio, ["line", "usb", "usb"], first)
    assert open_indexes(portaudio) == [1]
    return core


CARD_1, CARD_2 = "USB Audio: - (hw:1,0)", "USB Audio: - (hw:2,0)"
CARD_3 = "USB Audio: - (hw:3,0)"


@pytest.mark.parametrize("names", [[CARD_1, CARD_2], ["usb", "usb"]])
@pytest.mark.parametrize("chosen", [1, 2])
def test_a_twin_does_not_take_the_place_of_one_that_drops_off_the_list(
    portaudio: FakePortAudio, names: list[str], chosen: int
) -> None:
    """PortAudio leaves out a card that it can't open for a moment, and no hotplug
    event tells of that."""
    listed = ["line", *names]
    name = listed[chosen]
    choice = AudioConfig(audio_device=chosen, audio_device_name=f"ALSA: {name}")
    core = listening_to(portaudio, listed, choice)
    stored = core.config.audio
    portaudio.busy[chosen] = 1
    portaudio.plugged_in = [n for i, n in enumerate(listed) if i != chosen]

    core.loop.advance(60.0)
    change_the_delay(core)
    start_another_effect(core)
    core.loop.advance(60.0)

    assert len(portaudio.streams) == 1
    changed = {"audio_device": None, "delay_ms": 40}
    assert core.config.audio == stored.model_copy(update=changed)

    portaudio.plugged_in = listed
    core.loop.advance(60.0)
    assert open_indexes(portaudio) == [chosen]
    assert core.config.audio == stored.model_copy(update={"delay_ms": 40})


@pytest.mark.parametrize("hotplug", [False, True])
def test_a_card_whose_id_changed_is_opened_when_it_is_no_longer_busy(
    portaudio: FakePortAudio, hotplug: bool
) -> None:
    """The first of three equal ones goes, and the third gets the second's id."""
    second = AudioConfig(audio_device=1, audio_device_name=f"ALSA: {CARD_2}")
    core = listening_to(portaudio, [CARD_1, CARD_2, CARD_3], second)
    portaudio.plugged_in = [CARD_2, CARD_3]
    portaudio.busy[CARD_2] = 2

    core.loop.advance(5.0)
    assert open_devices(portaudio) == []
    if hotplug:
        core.audio_service.handle_device_list_change()
    core.loop.advance(60.0)

    assert opened(portaudio) == {CARD_2}
    assert open_indexes(portaudio) == [0]
    assert core.config.audio.audio_device_name == f"ALSA: {CARD_2}"
    assert core.config.audio.audio_device_id == input_id(f"ALSA: {CARD_2}")


def test_a_hotplug_refresh_finds_a_card_that_dropped_off_the_list(
    portaudio: FakePortAudio,
) -> None:
    second = AudioConfig(audio_device=2, audio_device_name=f"ALSA: {CARD_2}")
    core = listening_to(portaudio, ["line", CARD_1, CARD_2], second)
    stored = core.config.audio
    portaudio.busy[CARD_2] = 1
    portaudio.plugged_in = ["line", CARD_1]
    core.loop.advance(20.0)

    portaudio.plugged_in = ["line", CARD_1, CARD_2]
    core.audio_service.handle_device_list_change()

    assert open_indexes(portaudio) == [2]
    assert core.config.audio == stored


@pytest.mark.parametrize("is_busy", [False, True])
def test_a_hotplug_refresh_takes_a_card_with_a_new_number(
    portaudio: FakePortAudio, is_busy: bool
) -> None:
    """It was plugged in again. It can need a moment until it opens."""
    second = AudioConfig(audio_device=2, audio_device_name=f"ALSA: {CARD_2}")
    core = listening_to(portaudio, ["line", CARD_1, CARD_2], second)
    portaudio.busy = {CARD_2: 1, CARD_3: 2 if is_busy else 0, "line": 1000}
    portaudio.plugged_in = ["line", CARD_1, CARD_3]
    core.loop.advance(20.0)
    assert open_devices(portaudio) == []

    core.audio_service.handle_device_list_change()
    assert open_devices(portaudio) == ([] if is_busy else [CARD_3])
    core.loop.advance(5.0 if is_busy else 0.0)
    core.loop.advance(60.0 if is_busy else 0.0)

    assert open_devices(portaudio) == [CARD_3]


def card_2_chosen(portaudio: FakePortAudio, *others: str) -> MagicMock:
    chosen = AudioConfig(audio_device=len(others), audio_device_name=f"ALSA: {CARD_2}")
    core = listening_to(portaudio, [*others, CARD_2], chosen)
    assert open_devices(portaudio) == [CARD_2]
    portaudio.busy = {CARD_2: 1, "line": 1000}
    return core


def list_for_a_while(
    core: MagicMock, portaudio: FakePortAudio, *names: str
) -> list[str]:
    """What is open after some tries, without a notice from the system."""
    portaudio.plugged_in = list(names)
    core.loop.advance(120.0)
    return open_devices(portaudio)


@pytest.mark.parametrize(("chosen", "other"), [(CARD_1, CARD_2), (CARD_2, CARD_1)])
def test_the_status_names_the_card_that_ledfx_waits_for(
    portaudio: FakePortAudio, chosen: str, other: str
) -> None:
    """Not the equal one that is listed, also when that has its id by now."""
    index = [CARD_1, CARD_2].index(chosen)
    choice = AudioConfig(audio_device=index, audio_device_name=f"ALSA: {chosen}")
    core = listening_to(portaudio, [CARD_1, CARD_2], choice)
    id_before = core.audio_service.chosen_input_id()
    portaudio.busy[chosen] = 1
    assert list_for_a_while(core, portaudio, other) == []

    devices = AudioDevices.of(core.audio_service.input_status())

    assert [(d.name, d.available) for d in devices.items] == [
        (other, True),
        (chosen, False),
    ]
    assert devices.chosen_id == devices.items[1].id != devices.items[0].id
    assert devices.chosen_id == core.audio_service.chosen_input_id()
    assert devices.reason is not None
    assert chosen in devices.reason

    assert list_for_a_while(core, portaudio, CARD_1, CARD_2) == [chosen]
    assert core.audio_service.chosen_input_id() == id_before


def test_the_status_names_a_twin_that_is_chosen_while_another_is_away(
    portaudio: FakePortAudio,
) -> None:
    core = card_2_chosen(portaudio, CARD_1)
    assert list_for_a_while(core, portaudio, CARD_1) == []

    core.audio_service.select_device(0)

    status = core.audio_service.input_status()
    assert status.missing is None
    assert status.chosen_id == status.active_id == status.inputs[0].id


def test_a_choice_that_waits_its_turn_is_not_the_card_that_ledfx_waits_for(
    portaudio: FakePortAudio,
) -> None:
    core = card_2_chosen(portaudio, CARD_1)
    assert list_for_a_while(core, portaudio, CARD_1) == []
    find_chosen_by = core.audio_service.source.find_chosen_by
    assert find_chosen_by(core.config.audio) is None

    newer = AudioConfig(audio_device=0, audio_device_name=f"ALSA: {CARD_1}")

    found = find_chosen_by(newer)
    assert found is not None
    assert found.index == 0


def test_a_twin_does_not_take_the_place_of_one_that_opened_without_a_choice(
    portaudio: FakePortAudio,
) -> None:
    core = listening_to(portaudio, ["usb", "usb"], AudioConfig())
    portaudio.busy[0] = 1
    portaudio.plugged_in = ["usb"]
    core.loop.advance(60.0)
    assert open_devices(portaudio) == []

    portaudio.plugged_in = ["usb", "usb"]
    core.loop.advance(60.0)

    assert open_indexes(portaudio) == [0]


def test_a_delay_stored_during_a_try_does_not_choose_another_card(
    portaudio: FakePortAudio,
) -> None:
    """It still has the index of the card that dropped off, which the other has now."""
    first = AudioConfig(audio_device=1, audio_device_name=f"ALSA: {CARD_1}")
    core = listening_to(portaudio, ["line", CARD_1, CARD_2], first)

    def store_a_delay() -> None:
        portaudio.during_a_restart = None
        change_the_delay(core)

    portaudio.busy[1] = 1
    portaudio.plugged_in = ["line", CARD_2]
    portaudio.during_a_restart = store_a_delay
    core.loop.advance(60.0)
    assert core.config.audio.delay_ms == 40
    assert open_devices(portaudio) == []

    portaudio.plugged_in = ["line", CARD_1, CARD_2]
    core.loop.advance(60.0)

    assert open_devices(portaudio) == [CARD_1]


def test_a_hotplug_refresh_knows_a_card_that_a_restart_of_portaudio_listed(
    portaudio: FakePortAudio,
) -> None:
    """The chosen card comes just as the default input needs a restart to open. Then
    an equal card gets its id."""
    name = f"ALSA: {CARD_2}"
    chosen = AudioConfig(
        audio_device=1, audio_device_name=name, audio_device_id=input_id(name)
    )
    portaudio.plugged_in = ["line"]
    core = a_core(always_on=False, audio=chosen)
    assert AudioInputSource.restart_portaudio(core)
    core.audio_service.start_source()
    portaudio.busy["line"] = 1
    portaudio.plugged_in = ["line", CARD_2]
    listen(core)
    core.loop.run_ready()
    assert open_devices(portaudio) == ["line"]

    portaudio.plugged_in = ["line", CARD_1, CARD_2]
    core.audio_service.handle_device_list_change()

    assert open_devices(portaudio) == [CARD_2]


def test_a_hotplug_refresh_keeps_the_card_that_opened_without_a_choice(
    portaudio: FakePortAudio,
) -> None:
    """LedFx stores its name, and the id that the next equal card gets."""
    core = listening_to(portaudio, [CARD_2], AudioConfig())
    portaudio.plugged_in = [CARD_1, CARD_2]

    core.audio_service.handle_device_list_change()

    assert open_devices(portaudio) == [CARD_2]


@pytest.mark.parametrize("drops_off", [False, True])
@pytest.mark.parametrize("chosen", [CARD_1, "SENDSPIN: kitchen"])
@pytest.mark.parametrize("during_the_refresh", [False, True])
def test_a_hotplug_refresh_never_goes_back_to_an_earlier_choice(
    portaudio: FakePortAudio, drops_off: bool, chosen: str, during_the_refresh: bool
) -> None:
    second = AudioConfig(audio_device=2, audio_device_name=f"ALSA: {CARD_2}")
    core = listening_to(portaudio, ["line", CARD_1, CARD_2], second)
    if drops_off:
        portaudio.busy[CARD_2] = 1
        portaudio.plugged_in = ["line", CARD_1]
        core.loop.advance(20.0)
        portaudio.plugged_in = ["line", CARD_1, CARD_2]

    def choose() -> None:
        portaudio.during_a_restart = None
        if chosen == CARD_1:
            core.audio_service.select_device(1)
        else:
            server = AudioConfig(audio_device=3, audio_device_name=chosen)
            core.audio_service.apply_audio_config(server)

    if during_the_refresh:
        portaudio.during_a_restart = choose
    else:
        choose()
    core.audio_service.handle_device_list_change()
    core.audio_service.handle_device_list_change()

    assert open_devices(portaudio) == ([CARD_1] if chosen == CARD_1 else [])
    assert core.config.audio.audio_device_name.endswith(chosen)


def test_a_twin_that_has_the_id_of_one_that_went_can_be_chosen(
    twins_core: MagicMock, portaudio: FakePortAudio
) -> None:
    portaudio.busy[1] = 1
    portaudio.plugged_in = ["line", "usb"]
    twins_core.loop.advance(20.0)
    assert open_devices(portaudio) == []

    twins_core.audio_service.select_device(1)

    assert open_indexes(portaudio) == [1]


def test_a_twin_does_not_take_the_place_after_a_late_start_of_portaudio(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It starts as the first effect does, and nothing was listed before."""
    portaudio.plugged_in = portaudio.listed = ["line", "usb", "usb"]
    listed = audio_module._list_portaudio_devices()
    monkeypatch.setattr(audio_module, "sd", None)
    monkeypatch.setattr(audio_devices, "_portaudio_devices", PortAudioDevices())

    def start_portaudio() -> FakePortAudio:
        monkeypatch.setattr(audio_module, "sd", portaudio)
        monkeypatch.setattr(audio_devices, "_portaudio_devices", listed)
        return portaudio

    monkeypatch.setattr(audio_module, "_load_sounddevice", start_portaudio)
    first = AudioConfig(audio_device=1, audio_device_name="ALSA: usb")
    core = a_core(always_on=False, audio=first)
    listen(core)
    core.loop.run_ready()
    assert open_indexes(portaudio) == [1]

    portaudio.busy[1] = 1
    portaudio.plugged_in = ["line", "usb"]
    core.loop.advance(60.0)

    assert open_devices(portaudio) == []


def test_a_twin_chosen_during_an_outage_can_have_a_stand_in(
    twins_core: MagicMock, portaudio: FakePortAudio
) -> None:
    portaudio.busy["usb"] = 1000
    twins_core.loop.advance(20.0)

    twins_core.audio_service.select_device(2)

    assert open_devices(portaudio) == ["line"]


def test_a_twin_chosen_during_an_outage_is_tried_from_then_on(
    twins_core: MagicMock, portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = twins_core
    portaudio.busy.update(line=1000, usb=1000)
    core.loop.advance(200.0)  # a try a minute by now
    opens = Opens(core, monkeypatch)

    core.audio_service.select_device(2)
    core.loop.advance(5.0)
    assert len(opens.times) == 2

    # The one from before doesn't take its place.
    portaudio.busy = {"line": 1000, 2: 1000}
    core.loop.advance(60.0)
    assert open_indexes(portaudio) == []
    portaudio.busy = {}
    core.loop.advance(60.0)
    assert open_indexes(portaudio) == [2]


def test_a_twin_chosen_during_an_outage_is_not_mistaken_for_the_other(
    portaudio: FakePortAudio,
) -> None:
    """No stream has opened on it: the list it was chosen from counts."""
    second = AudioConfig(audio_device=2, audio_device_name="ALSA: usb")
    core = listening_to(portaudio, ["line", "usb", "usb"], second)
    portaudio.busy.update(line=1000, usb=1000)
    core.loop.advance(20.0)
    core.audio_service.select_device(1)

    portaudio.plugged_in = ["line", "usb"]  # the first one is gone
    portaudio.busy = {}
    core.loop.advance(60.0)
    assert open_devices(portaudio) == []

    portaudio.plugged_in = ["line", "usb", "usb"]
    core.loop.advance(60.0)
    assert open_indexes(portaudio) == [1]


def test_a_twin_chosen_while_a_reopening_waits_its_turn_wins(
    twins_core: MagicMock, portaudio: FakePortAudio
) -> None:
    core = twins_core
    while_a_reopening_waits_its_turn(core, lambda: core.audio_service.select_device(2))
    assert [stream.index for stream in portaudio.streams] == [1, 2]
    assert open_indexes(portaudio) == [2]


@pytest.mark.parametrize(
    ("before", "default", "after", "expected"),
    [
        (["usb", "usb"], 1, ["line", "usb", "usb"], [2]),
        (["usb", "usb"], 1, ["line", "usb"], []),  # one of them is gone
        (["usb", "usb"], 0, ["line", "usb"], []),
        ([CARD_1, CARD_2], 1, ["line", CARD_1, CARD_2], [2]),
        ([CARD_1, CARD_2], 1, ["line", CARD_2], [1]),
        ([CARD_1, CARD_2], 1, ["line", CARD_1], []),
    ],
)
def test_a_twin_of_the_stand_in_is_not_opened_after_a_stall(
    portaudio: FakePortAudio,
    monkeypatch: pytest.MonkeyPatch,
    before: list[str],
    default: int,
    after: list[str],
    expected: list[int],
) -> None:
    """The chosen input isn't there."""
    monkeypatch.setattr(portaudio.default, "device", {"input": default, "output": -1})
    missing = AudioConfig(audio_device=2, audio_device_name="ALSA: mic")
    core = listening_to(portaudio, before, missing)
    assert open_indexes(portaudio) == [default]
    portaudio.busy[before[default]] = 1000
    core.loop.advance(20.0)

    portaudio.busy.clear()
    portaudio.plugged_in = after
    core.loop.advance(60.0)

    assert open_indexes(portaudio) == expected


def test_an_id_that_ledfx_fills_in_during_an_outage_is_no_new_choice(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    from_before_the_ids = AudioConfig(audio_device=1, audio_device_name="ALSA: usb")
    core = listening_to(portaudio, ["line"], from_before_the_ids)
    assert open_devices(portaudio) == ["line"]
    portaudio.busy.update(line=1000, usb=1000)
    core.loop.advance(200.0)
    assert core.config.audio.audio_device_id is None
    opens = Opens(core, monkeypatch)

    portaudio.plugged_in = ["line", "usb"]
    core.loop.advance(60.0)
    change_the_delay(core)
    assert core.config.audio.audio_device_id is not None
    core.loop.advance(60.0)

    assert len(opens.times) == 3  # the delay's own, and two tries


def test_an_id_that_ledfx_corrects_during_an_outage_is_no_new_choice(
    portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It counts the equal cards."""
    second = AudioConfig(audio_device=2, audio_device_name=f"ALSA: {CARD_2}")
    core = listening_to(portaudio, ["line", CARD_1, CARD_2], second)
    portaudio.busy[CARD_2] = 1000
    core.loop.advance(200.0)
    stored = core.config.audio
    opens = Opens(core, monkeypatch)

    portaudio.plugged_in = ["line", CARD_2]
    core.loop.advance(120.0)
    assert core.config.audio.audio_device_id not in (None, stored.audio_device_id)
    assert len(opens.times) == 2
    # A change of the settings can still have the id from before.
    core.audio_service.apply_audio_config(stored.model_copy(update={"delay_ms": 40}))
    core.loop.advance(60.0)

    assert len(opens.times) == 4
    assert opened(portaudio) == {CARD_2}


def test_an_index_that_moves_during_an_outage_is_no_new_choice(
    twins_core: MagicMock, portaudio: FakePortAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    core = twins_core
    portaudio.busy["usb"] = 1000
    core.loop.advance(200.0)
    opens = Opens(core, monkeypatch)

    portaudio.plugged_in = ["aux", "line", "usb", "usb"]
    core.loop.advance(60.0)
    assert core.config.audio.audio_device == 2
    change_the_delay(core)
    core.loop.advance(60.0)

    assert len(opens.times) == 3
    assert opened(portaudio) == {"usb"}
    portaudio.busy.clear()
    core.loop.advance(60.0)
    assert open_indexes(portaudio) == [2]


def test_a_stream_that_sends_again_before_its_turn_is_left_open(
    core: MagicMock, portaudio: FakePortAudio
) -> None:
    [stream] = portaudio.streams
    play(core, stream, 1)
    while_a_reopening_waits_its_turn(core, stream.send_silence)
    assert portaudio.streams == [stream]
    assert stream.is_open


def test_a_change_under_way_is_not_a_stall(
    core: MagicMock, portaudio: FakePortAudio
) -> None:
    """A driver can take long to open."""
    hold = Hold()
    source = source_of(core)
    changing = threading.Thread(target=source._change_stream, args=(hold,), daemon=True)
    changing.start()
    assert hold.began.wait(timeout=5)
    core.loop.advance(60.0)
    hold.let_go.set()
    changing.join(timeout=5)
    assert len(portaudio.streams) == 1


@pytest.mark.parametrize("stalled_for", [2.5, 7.5])
def test_nothing_is_opened_again_after_ledfx_stopped(
    core: MagicMock, portaudio: FakePortAudio, stalled_for: float
) -> None:
    core.loop.advance(stalled_for)
    opened = len(portaudio.streams)

    stop_audio(core)
    core.loop.run_ready()

    assert core.loop.armed_timers == []
    core.loop.advance(HOUR)
    assert len(portaudio.streams) == opened
    assert open_devices(portaudio) == []


@pytest.mark.usefixtures("short_wait")
def test_a_stream_opened_as_ledfx_stops_starts_no_watch(
    portaudio: FakePortAudio,
) -> None:
    core = a_core(always_on=False, audio=MICROPHONE)
    listen(core)  # its hand-offs to the loop have not run yet
    stop_audio(core)
    core.loop.run_ready()
    assert core.loop.armed_timers == []


def test_a_stall_of_a_stopped_core_leaves_the_next_cores_stream_alone(
    core: MagicMock, portaudio: FakePortAudio
) -> None:
    core.loop.advance(2.5)
    stop_audio(core)
    next_core = a_core(always_on=False, audio=MICROPHONE)
    listen(next_core)
    [_, stream] = portaudio.streams

    core.loop.advance(HOUR)

    assert portaudio.streams[1:] == [stream]
    assert stream.is_open
