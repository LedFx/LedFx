"""A PortAudio whose devices a test plugs in and out. For one that only has to
import, see fake_sounddevice.py."""

import threading
from collections.abc import Callable
from typing import ClassVar
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx import audio_devices
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import HostApi, PortAudioDevice
from tests.test_utilities.audio_core import an_effect_callback, no_stream_is_open


class FakeStream:
    """A PortAudio stream: open until it is closed or PortAudio restarts."""

    def __init__(self, device_name: str, index: int = 0) -> None:
        self.device_name = device_name
        self.index = index
        self.is_open = True
        # Stays True when a sound server dies, as PortAudio's does.
        self.active = True
        self.ends_on_an_error = True
        self.on_close: Callable[[], object] | None = None
        self.callback: Callable[..., object] | None = None  # LedFx's

    def start(self) -> None:
        """It plays from the start."""

    def stop(self) -> None:
        """Nothing to stop."""

    def close(self) -> None:
        if self.on_close is not None:
            self.on_close()
        self.is_open = False

    def send_silence(self) -> None:
        """One block. PortAudio ends a stream whose callback raises, but its
        PulseAudio backend goes on calling it."""
        assert self.callback is not None
        block = np.zeros(800, np.float32)
        try:
            self.callback(block, len(block), None, None)
        except Exception:  # noqa: BLE001
            self.active = not self.ends_on_an_error


class FakePortAudio:
    """Stands in for sounddevice. PortAudio lists the devices that were
    plugged in when it last started."""

    class PortAudioError(Exception):
        pass

    class default:
        device: ClassVar[dict[str, int]] = {"input": 0, "output": -1}

    def __init__(self) -> None:
        self.plugged_in = ["mic"]
        self.listed = ["mic"]
        self.streams: list[FakeStream] = []
        self.during_a_restart: Callable[[], object] | None = None
        self.failing_starts = 0
        self.runs = True
        self.refused_opens = 0
        # How many opens of a device fail yet, by name, or by index for one of two
        # with the same name.
        self.busy: dict[str | int, int] = {}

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

    def InputStream(
        self,
        *,
        device: int,
        callback: Callable[..., object] | None = None,
        **settings: object,
    ) -> FakeStream:
        if not self.runs:
            self.refused_opens += 1
            raise self.PortAudioError("PortAudio not initialized")
        name = self.listed[device]
        for key in (name, device):
            if self.busy.get(key):
                self.busy[key] -= 1
                raise self.PortAudioError("Device unavailable")
        stream = FakeStream(name, device)
        stream.callback = callback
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
        audio_devices, "_portaudio_devices", audio_module._list_portaudio_devices()
    )
    no_stream_is_open(monkeypatch)
    # LedFx names the thread that brings the first block. PortAudio has one of its
    # own, but here it is often the test's, which gets its name back at the end.
    this_thread = threading.current_thread()
    monkeypatch.setattr(this_thread, "name", this_thread.name)
    return fake


def listen(core: MagicMock) -> None:
    core.audio_service.subscribe(an_effect_callback)


def open_devices(portaudio: FakePortAudio) -> list[str]:
    return [stream.device_name for stream in portaudio.streams if stream.is_open]
