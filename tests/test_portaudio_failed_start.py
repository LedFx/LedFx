"""A failed start of PortAudio is remembered.

sounddevice starts PortAudio as it is imported, and an import that fails stays
in memory for good. So LedFx doesn't import it again for each effect that listens,
but after a wait that grows. It tries at once when that can help: someone chooses
an input or restarts LedFx, or the system's devices changed.
"""

import sys
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import AudioInputSource, PortAudioDevices
from ledfx.portaudio_retry import LONGEST_WAIT_SECONDS, PortAudioRetry
from ledfx.settings import Settings
from tests.test_audio_config_change_stream import (
    a_core,
    an_effect_callback,
    wait_out_the_idle_window,
)
from tests.test_audio_restart import stop_audio

# Counts its imports, and fails until there is a file "up" beside it.
SOUNDDEVICE = """
from pathlib import Path

HERE = Path(__file__).parent
with (HERE / "imports").open("a") as imports:
    imports.write("x")
if not (HERE / "up").exists():
    raise OSError("PortAudio failed to start (test stand-in)")


class PortAudioError(Exception):
    pass


class default:
    device = {"input": 0, "output": -1}


class InputStream:
    def __init__(self, **settings):
        pass

    def start(self):
        pass

    def close(self):
        pass


def query_hostapis():
    return ({"name": "ALSA"},)


def query_devices():
    return (
        {
            "name": "mic",
            "hostapi": 0,
            "max_input_channels": 1,
            "default_samplerate": 48000.0,
        },
    )


def _terminate():
    pass


def _initialize():
    pass
"""


class HandClock:
    """Stands still until it is moved."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class StandIn:
    """The sounddevice module above, in a folder of its own."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        (folder / "sounddevice.py").write_text(SOUNDDEVICE, encoding="utf-8")
        (folder / "imports").touch()

    def imports(self) -> int:
        return len((self._folder / "imports").read_text())

    def can_start_now(self) -> None:
        (self._folder / "up").touch()


@pytest.fixture
def clock() -> HandClock:
    return HandClock()


@pytest.fixture
def sounddevice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clock: HandClock
) -> StandIn:
    """LedFx as it is after PortAudio failed to start, with no input at all."""
    stand_in = StandIn(tmp_path)
    monkeypatch.syspath_prepend(tmp_path)
    # Set first, so that the stand-in is gone after the test.
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    del sys.modules["sounddevice"]
    monkeypatch.setattr(audio_module, "sd", None)
    retry = PortAudioRetry(clock)
    retry.failed()
    monkeypatch.setattr(audio_module, "_portaudio_retry", retry)
    monkeypatch.setattr(audio_module, "WEB_AUDIO_CLIENTS", {})
    monkeypatch.setattr(audio_module, "SENDSPIN_SERVERS", {})
    monkeypatch.setattr(audio_module, "SNAPCAST_SERVERS", {})
    monkeypatch.setattr(AudioInputSource, "_portaudio_devices", PortAudioDevices())
    monkeypatch.setattr(AudioInputSource, "_stream", None)
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", False)
    monkeypatch.setattr(AudioInputSource, "_last_active", None)
    monkeypatch.setattr(AudioInputSource, "_last_device_name", None)
    return stand_in


@pytest.fixture
def browser_tab(sounddevice: StandIn, monkeypatch: pytest.MonkeyPatch) -> None:
    """A browser that sends its sound, which needs no PortAudio."""
    monkeypatch.setattr(audio_module, "WEB_AUDIO_CLIENTS", {"browser-tab": None})


def effects_come_and_go(core: MagicMock) -> None:
    for _ in range(3):
        core.audio_service.subscribe(an_effect_callback)
        core.loop.run_ready()
        core.audio_service.unsubscribe(an_effect_callback)
        wait_out_the_idle_window(core)


def test_an_effect_that_starts_does_not_try_again(sounddevice: StandIn) -> None:
    core = a_core(always_on=False, audio=AudioConfig())

    effects_come_and_go(core)

    assert sounddevice.imports() == 0
    assert core.audio_service.input_problem() == "LedFx found no audio input."


def tried_at(core: MagicMock, sounddevice: StandIn, clock: HandClock) -> list[int]:
    """An effect starts each second for two minutes: after how many seconds
    PortAudio was tried."""
    began = clock.now
    tries: list[int] = []
    for second in range(1, 121):
        clock.now = began + second
        before = sounddevice.imports()
        effects_come_and_go(core)
        if sounddevice.imports() > before:
            tries.append(second)
    return tries


def test_each_try_waits_twice_as_long(sounddevice: StandIn, clock: HandClock) -> None:
    core = a_core(always_on=False, audio=AudioConfig())

    assert tried_at(core, sounddevice, clock) == [5, 15, 35, 75]
    assert sounddevice.imports() == 4


def test_a_reason_to_try_starts_the_waits_over(
    sounddevice: StandIn, clock: HandClock
) -> None:
    core = a_core(always_on=False, audio=AudioConfig())
    tried_at(core, sounddevice, clock)

    core.audio_service.handle_device_list_change()

    assert tried_at(core, sounddevice, clock) == [5, 15, 35, 75]


def test_no_wait_is_longer_than_an_hour(clock: HandClock) -> None:
    retry = PortAudioRetry(clock)
    for _ in range(2000):
        retry.failed()

    clock.now += LONGEST_WAIT_SECONDS - 1
    assert not retry.may_try()
    clock.now += 1
    assert retry.may_try()


def test_a_sound_server_that_comes_later_is_found_by_an_effect(
    sounddevice: StandIn, clock: HandClock
) -> None:
    """Both start with the computer, and LedFx was first."""
    core = a_core(always_on=False, audio=AudioConfig())
    effects_come_and_go(core)
    sounddevice.can_start_now()

    clock.now += 5
    core.audio_service.subscribe(an_effect_callback)

    assert AudioInputSource.active_device_name() == "ALSA: mic"
    assert core.audio_service.input_problem() is None


@pytest.mark.usefixtures("browser_tab")
def test_a_source_without_portaudio_still_works(sounddevice: StandIn) -> None:
    core = a_core(always_on=False, audio=AudioConfig())
    effects_come_and_go(core)

    core.audio_service.subscribe(an_effect_callback)

    assert AudioInputSource.active_device_name() == "WEB AUDIO: browser-tab"
    assert AudioInputSource.stream_active()
    assert core.audio_service.input_problem() is None
    assert sounddevice.imports() == 0


@pytest.mark.usefixtures("browser_tab")
def test_a_source_that_does_not_open_does_not_try_again(
    sounddevice: StandIn, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An open that fails restarts PortAudio, but only one that runs."""
    monkeypatch.setattr(audio_module, "WebAudioStream", MagicMock(side_effect=OSError))
    core = a_core(always_on=False, audio=AudioConfig())

    effects_come_and_go(core)

    assert sounddevice.imports() == 0
    assert core.audio_service.input_problem() is not None


@pytest.mark.parametrize("listening", [False, True])
def test_a_change_of_the_systems_devices_tries_again(
    sounddevice: StandIn, listening: bool
) -> None:
    core = a_core(always_on=False, audio=AudioConfig())
    if listening:
        core.audio_service.subscribe(an_effect_callback)

    core.audio_service.handle_device_list_change()
    assert sounddevice.imports() == 1
    effects_come_and_go(core)
    assert sounddevice.imports() == 1

    sounddevice.can_start_now()
    core.audio_service.handle_device_list_change()
    core.audio_service.subscribe(an_effect_callback)
    assert sounddevice.imports() == 2
    assert AudioInputSource.active_device_name() == "ALSA: mic"
    assert core.audio_service.input_problem() is None


def choose_by_index(core: MagicMock) -> None:
    core.audio_service.select_device(0)


def choose_by_id(core: MagicMock) -> None:
    [tab] = AudioInputSource.inputs()
    Settings(core).update({"audio": {"audio_device": tab.index}}, audio_input=tab)


@pytest.mark.usefixtures("browser_tab")
@pytest.mark.parametrize("choose", [choose_by_index, choose_by_id])
def test_choosing_an_input_tries_once_again(
    sounddevice: StandIn, choose: Callable[[MagicMock], None]
) -> None:
    core = a_core(always_on=False, audio=AudioConfig())
    choose(core)

    effects_come_and_go(core)

    assert sounddevice.imports() == 1


def test_a_restart_of_ledfx_tries_once_again(sounddevice: StandIn) -> None:
    """It keeps the process, and with it the failed start."""
    core = a_core(always_on=False, audio=AudioConfig())
    effects_come_and_go(core)
    stop_audio(core)
    next_core = a_core(always_on=False, audio=AudioConfig())

    effects_come_and_go(next_core)

    assert sounddevice.imports() == 1


@pytest.mark.usefixtures("browser_tab")
def test_another_audio_setting_does_not_try_again(sounddevice: StandIn) -> None:
    core = a_core(always_on=False, audio=AudioConfig())
    core.audio_service.subscribe(an_effect_callback)

    for delay_ms in (10, 20, 30):
        Settings(core).update({"audio": {"delay_ms": delay_ms}})

    assert AudioInputSource.stream_active()
    assert sounddevice.imports() == 0
