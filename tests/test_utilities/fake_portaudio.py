"""A PortAudio whose devices a test plugs in and out. For one that only has to
import, see fake_sounddevice.py."""

from collections.abc import Callable
from unittest.mock import MagicMock

import pytest

from ledfx.effects import audio as audio_module
from ledfx.effects.audio import AudioInputSource, HostApi, PortAudioDevice
from tests.test_utilities.audio_core import an_effect_callback, no_stream_is_open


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
    no_stream_is_open(monkeypatch)
    return fake


def listen(core: MagicMock) -> None:
    core.audio_service.subscribe(an_effect_callback)


def open_devices(portaudio: FakePortAudio) -> list[str]:
    return [stream.device_name for stream in portaudio.streams if stream.is_open]
