"""A core whose audio stream opens no device, for the tests of when it opens and
closes. The stream is one for the whole process: AudioInputSource holds it."""

import asyncio
import threading
from collections.abc import Generator
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import aubio
import numpy as np
import pytest

from ledfx import audio_devices
from ledfx.configuration.models import AudioConfig, LedFxConfig
from ledfx.effects.audio import (
    STREAM_IDLE_SECONDS,
    AudioAnalysisSource,
    AudioInputSource,
    pre_emphasis_filter,
)
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from ledfx.events import Events
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_loop import FakeLoop

HOP = MIC_RATE // 60  # the samples in a block
INPUT_DEVICES = {0: "ALSA: mic", 1: "ALSA: loopback", 2: "SENDSPIN: kitchen"}
HOSTAPIS = [{"name": "ALSA"}, {"name": "SENDSPIN"}]
DEVICES = [
    {"hostapi": 0, "name": "mic", "max_input_channels": 1},
    {"hostapi": 0, "name": "loopback", "max_input_channels": 1},
    {"hostapi": 1, "name": "SENDSPIN: kitchen", "max_input_channels": 1},
]
MICROPHONE = AudioConfig(audio_device=0, audio_device_name="ALSA: mic")
SENDSPIN = AudioConfig(audio_device=2, audio_device_name="SENDSPIN: kitchen")


def a_core(always_on: bool, audio: AudioConfig) -> MagicMock:
    """A core with a fake loop and real events."""
    core = fake_ledfx({"sendspin_always_on": always_on, "audio": audio.model_dump()})
    core.loop = FakeLoop()
    core.events = Events(core)
    core.thread_executor = None
    return core


def an_effect_callback() -> None:
    """A subscriber, as an audio effect's _audio_data_updated."""


def wait_out_the_idle_window(core: MagicMock) -> None:
    core.loop.advance(STREAM_IDLE_SECONDS)
    core.loop.run_executor_jobs()


def a_source_nothing_listens_to(core: MagicMock) -> None:
    """The service's source after an effect came and went: the idle stop
    has closed its stream."""
    core.audio_service.subscribe(an_effect_callback)
    core.loop.run_ready()
    core.audio_service.unsubscribe(an_effect_callback)
    wait_out_the_idle_window(core)
    assert not AudioInputSource._audio_stream_active


class FakeCore(SimpleNamespace):
    """The parts of LedFxCore an AudioInputSource uses."""

    loop: FakeLoop
    events: Events
    config: LedFxConfig
    stopping: bool
    thread_executor: None


def keep_config(source: AudioInputSource, config: dict[str, object]) -> None:
    """Stands in for AudioInputSource.update_config: no device lookups."""
    source._config = AudioConfig.model_validate(config)


def no_stream_is_open(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(AudioInputSource, "_stream", None)
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", False)
    monkeypatch.setattr(AudioInputSource, "_last_active", None)
    monkeypatch.setattr(AudioInputSource, "_last_device_name", None)
    monkeypatch.setattr(AudioInputSource, "_last_input", None)


class FakeOpens:
    """Stands in for AudioInputSource.activate: opens a new stream on the
    configured device, with no PortAudio, and counts the opens."""

    def __init__(self) -> None:
        self.devices: list[int | None] = []

    def __call__(self, source: AudioInputSource) -> None:
        self.devices.append(source._config.audio_device)
        AudioInputSource._stream = MagicMock()
        AudioInputSource._audio_stream_active = True
        AudioInputSource._last_active = source._config.audio_device


class SlowOpens(FakeOpens):
    """Stands in for AudioInputSource._activate_inner: an open that blocks
    until the test lets it go."""

    def __init__(self) -> None:
        super().__init__()
        self.blocking = False
        self.opening = threading.Event()
        self.let_go = threading.Event()

    def __call__(self, source: AudioInputSource) -> None:
        if self.blocking:
            # First: the test may put another one in its place as soon as this has begun.
            let_go = self.let_go
            self.opening.set()
            let_go.wait(timeout=10)
        super().__call__(source)


@contextmanager
def opened_by(
    fake: FakeOpens, method: str, monkeypatch: pytest.MonkeyPatch
) -> Generator[None, None, None]:
    """No stream is open, the devices are DEVICES, and fake stands in for this
    method of AudioInputSource."""
    no_stream_is_open(monkeypatch)
    with (
        # autospec passes the source to the fake as self.
        patch.object(AudioInputSource, method, autospec=True, side_effect=fake),
        patch.object(audio_devices, "input_devices", return_value=INPUT_DEVICES),
        patch.object(audio_devices, "query_devices", return_value=DEVICES),
        patch.object(audio_devices, "query_hostapis", return_value=HOSTAPIS),
        patch.object(audio_devices, "default_device_index", return_value=0),
    ):
        yield


def stop_audio(core: MagicMock) -> None:
    """What a stop does to the audio stream."""
    core.stopping = True
    asyncio.run(core.audio_service.close())


@pytest.fixture
def short_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ledfx.effects.audio.SHUTDOWN_CLOSE_SECONDS", 0.05)


def playing_source(core: MagicMock) -> AudioAnalysisSource:
    """A source with the core's melbank settings, as on an open stream."""
    source = AudioAnalysisSource(core, {}, core.audio_service)
    # What _activate_inner sets up for a stream.
    source.delay_queue = None
    source.pre_emphasis = pre_emphasis_filter(core.config.melbanks.coeffs_type)
    source._phase_vocoder = aubio.pvoc(FFT_SIZE, HOP)
    source._frequency_domain_null = aubio.cvec(FFT_SIZE)
    return source


def play_a_block(source: AudioAnalysisSource) -> None:
    rng = np.random.default_rng(0)
    block = (0.1 * rng.standard_normal(HOP)).astype(np.float32)
    source._audio_sample_callback(block, HOP, None, None)
