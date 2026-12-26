"""LedFx hears every channel of a Windows WASAPI input, mixed down to one."""

from collections.abc import Callable
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray
from typing_extensions import override

from ledfx import audio_devices
from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import HostApi, PortAudioDevice
from tests.test_utilities.audio_core import a_core, no_stream_is_open
from tests.test_utilities.fake_portaudio import FakePortAudio, FakeStream, listen

WASAPI = "Windows WASAPI"
RATE = 48000
BLOCK = RATE // 60


class OneInput(FakePortAudio):
    """A PortAudio with one input. As the real one, it knows how many channels
    that has from its last start, and WASAPI opens it with all of them, or with
    the left one of two."""

    def __init__(self, host_api: str, name: str, channels: int) -> None:
        super().__init__()
        self.host_api = host_api
        self.plugged_in = self.listed = [name]
        self.channels = self.listed_channels = channels
        self.opened_with: list[int] = []

    @override
    def query_hostapis(self) -> tuple[HostApi, ...]:
        return ({"name": self.host_api},)

    @override
    def query_devices(self) -> tuple[PortAudioDevice, ...]:
        [device] = super().query_devices()
        return ({**device, "max_input_channels": self.listed_channels},)

    @override
    def _initialize(self) -> None:
        super()._initialize()
        self.listed_channels = self.channels

    @override
    def InputStream(
        self,
        *,
        device: int,
        callback: Callable[..., object] | None = None,
        channels: int | None = None,
        **settings: object,
    ) -> FakeStream:
        wanted = self.listed_channels if channels is None else channels
        accepted = {self.channels, 1} if self.channels == 2 else {self.channels}
        if self.host_api == WASAPI and wanted not in accepted:
            raise self.PortAudioError("Invalid number of channels")
        self.opened_with.append(wanted)
        return super().InputStream(device=device, callback=callback, **settings)

    def play(self, sound: NDArray[np.float32]) -> None:
        """Send the sound, which has a column for each channel."""
        send = self.streams[-1].callback
        assert send is not None
        for block in sound[:, : self.opened_with[-1]].reshape(
            -1, BLOCK, self.opened_with[-1]
        ):
            send(block.copy(), BLOCK, None, None)


def listening(monkeypatch: pytest.MonkeyPatch, portaudio: OneInput) -> MagicMock:
    """A LedFx whose effect listens to the one input."""
    monkeypatch.setattr(audio_module, "sd", portaudio)
    monkeypatch.setattr(
        audio_devices, "_portaudio_devices", audio_module._list_portaudio_devices()
    )
    # As on Windows: an input that sends nothing has stalled.
    monkeypatch.setattr(
        audio_module, "is_stalled_when_quiet", MagicMock(return_value=True)
    )
    no_stream_is_open(monkeypatch)
    name = f"{portaudio.host_api}: {portaudio.listed[0]}"
    chosen = AudioConfig(audio_device=0, audio_device_name=name)
    core = a_core(always_on=False, audio=chosen)
    listen(core)
    core.loop.run_ready()
    return core


@pytest.mark.parametrize(
    ("host_api", "name", "channels", "opened_with"),
    [
        (WASAPI, "Line in", 1, 1),
        (WASAPI, "Line in", 2, 2),
        (WASAPI, "Voicemeeter Out B1", 6, 6),
        (WASAPI, "Voicemeeter Out B1", 8, 8),
        (WASAPI, "Speakers [Loopback]", 2, 2),
        (WASAPI, "Speakers [Loopback]", 6, 6),
        ("MME", "Line in", 2, 1),
        ("Windows DirectSound", "Line in", 2, 1),
        ("Windows WDM-KS", "Line in", 2, 1),
        ("Core Audio", "BlackHole", 2, 1),
        ("ALSA", "Loopback: PCM (hw:0,1)", 2, 1),
        ("PulseAudio", "Monitor", 2, 1),
    ],
)
def test_only_wasapi_inputs_open_with_all_their_channels(
    monkeypatch: pytest.MonkeyPatch,
    host_api: str,
    name: str,
    channels: int,
    opened_with: int,
) -> None:
    portaudio = OneInput(host_api, name, channels)
    listening(monkeypatch, portaudio)
    assert portaudio.opened_with == [opened_with]


@pytest.mark.parametrize(
    ("channels", "level"),
    [
        ([1], 1),
        ([1, 1], 1),
        ([0, 1], 1 / 2),
        ([1, 1, 1, 1, 1, 1], 1),
        ([0, 0, 1, 0, 0, 0], 1 / 6),
        ([1, 1, 1, 1, 1, 1, 1, 1], 1),
    ],
)
def test_a_tone_counts_by_the_channels_that_have_it(
    monkeypatch: pytest.MonkeyPatch, channels: list[int], level: float
) -> None:
    """channels has a 1 for each channel with the tone, and a 0 for the others."""
    portaudio = OneInput(WASAPI, "Line in", len(channels))
    source = listening(monkeypatch, portaudio).audio_service.source
    heard: list[NDArray[np.float32]] = []
    source.subscribe(lambda: heard.append(source.audio_sample(raw=True).copy()))

    tone = np.sin(2 * np.pi * 480 * np.arange(30 * BLOCK) / RATE)
    portaudio.play(np.outer(tone, channels).astype(np.float32))

    # The first blocks hold the filter's start.
    rms = np.sqrt(np.mean(np.concatenate(heard[10:]) ** 2))
    assert rms * np.sqrt(2) == pytest.approx(level, rel=0.02)


@pytest.mark.parametrize("name", ["Line in", "Speakers [Loopback]"])
def test_only_a_loopback_may_send_nothing(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    source = listening(monkeypatch, OneInput(WASAPI, name, 2)).audio_service.source
    assert source._may_pause == ("Loopback" in name)


@pytest.mark.parametrize(("before", "after"), [(6, 2), (2, 6)])
def test_an_input_that_gets_other_channels_opens_again(
    monkeypatch: pytest.MonkeyPatch, before: int, after: int
) -> None:
    """Windows ends the stream when somebody changes them. PortAudio's list
    still has the old number, until LedFx starts it again."""
    portaudio = OneInput(WASAPI, "Voicemeeter Out B1", before)
    core = listening(monkeypatch, portaudio)
    portaudio.channels = after
    portaudio.streams[-1].active = False

    core.loop.advance(5.0)

    assert portaudio.opened_with == [before, after]
    assert portaudio.streams[-1].is_open
