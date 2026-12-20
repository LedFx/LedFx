"""Audio the input lost is counted, and warned about at most once a minute."""

import logging

import numpy as np
import pytest

from ledfx.configuration.models import AudioConfig, LedFxConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import AudioInputSource
from ledfx.effects.melbank import MIC_RATE
from ledfx.events import Events
from tests.test_audio_idle_stop import FakeCore, keep_config
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_loop import FakeLoop

if audio_module.sd is None:
    pytest.skip("PortAudio cannot start here", allow_module_level=True)

BLOCK = np.zeros(MIC_RATE // 60, np.float32)
NO_FLAGS = audio_module.sd.CallbackFlags(0x0)
INPUT_UNDERFLOW = audio_module.sd.CallbackFlags(0x1)
INPUT_OVERFLOW = audio_module.sd.CallbackFlags(0x2)


class FakeClock:
    """Stands in for the time module: monotonic() moves when told to."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    clock = FakeClock()
    monkeypatch.setattr(audio_module, "time", clock)
    return clock


@pytest.fixture
def core() -> FakeCore:
    core = FakeCore(loop=FakeLoop(), config=LedFxConfig.model_validate({}))
    core.events = Events(core)
    return core


@pytest.fixture
def source(
    monkeypatch: pytest.MonkeyPatch, core: FakeCore, clock: FakeClock
) -> AudioInputSource:
    monkeypatch.setattr(AudioInputSource, "update_config", keep_config)
    source = AudioInputSource(core, {}, fake_ledfx({}).audio_service)
    source._config = AudioConfig.model_validate({})
    # A block is analysed only once the delay queue is full: these tests
    # stop before that.
    source.delay_queue = audio_module.queue.Queue(maxsize=1000)
    return source


def warnings_in(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


def test_the_first_overflow_is_warned_about_on_the_loop(
    source: AudioInputSource, core: FakeCore, caplog: pytest.LogCaptureFixture
) -> None:
    source._audio_sample_callback(BLOCK, len(BLOCK), None, INPUT_OVERFLOW)

    assert warnings_in(caplog) == []  # nothing is written on the audio thread
    core.loop.run_ready()
    [warning] = warnings_in(caplog)
    assert "lost audio 1 time(s)" in warning


def test_a_run_of_overflows_is_one_warning_a_minute_with_the_count(
    source: AudioInputSource,
    core: FakeCore,
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    for _ in range(60):  # one overflow a second for a minute
        source._audio_sample_callback(BLOCK, len(BLOCK), None, INPUT_OVERFLOW)
        clock.now += 1.0
    source._audio_sample_callback(BLOCK, len(BLOCK), None, INPUT_OVERFLOW)
    core.loop.run_ready()

    first, second = warnings_in(caplog)
    assert "lost audio 1 time(s)" in first
    assert "lost audio 60 time(s)" in second


@pytest.mark.parametrize("status", [None, NO_FLAGS, INPUT_UNDERFLOW])
def test_a_block_without_an_overflow_warns_about_nothing(
    source: AudioInputSource,
    core: FakeCore,
    caplog: pytest.LogCaptureFixture,
    status: object,
) -> None:
    """Web audio and Sendspin pass None for the status."""
    source._audio_sample_callback(BLOCK, len(BLOCK), None, status)
    core.loop.run_ready()

    assert warnings_in(caplog) == []
