"""The measured volume is what LedFx hears now, or None."""

import copy

import aubio
import numpy as np
import pytest

from ledfx.effects.audio import (
    VOLUME_VALID_SECONDS,
    AudioAnalysisSource,
    AudioInputSource,
)
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.test_utilities.audio_core import keep_config
from tests.test_utilities.clock import HandClock
from tests.test_utilities.fake_ledfx import fake_ledfx

HOP = MIC_RATE // 60


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> HandClock:
    clock = HandClock(100.0)
    monkeypatch.setattr("ledfx.effects.audio.time.monotonic", clock)
    return clock


@pytest.fixture
def source(monkeypatch: pytest.MonkeyPatch, clock: HandClock) -> AudioAnalysisSource:
    """A source with an open stream that has sent nothing yet."""
    monkeypatch.setattr(
        AudioInputSource,
        "_volume_filter",
        copy.deepcopy(AudioInputSource._volume_filter),
    )
    monkeypatch.setattr(AudioInputSource, "update_config", keep_config)
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
    core = fake_ledfx({})
    source = AudioAnalysisSource(core, {}, core.audio_service)
    # What _activate_inner sets up for a stream.
    source.delay_queue = None
    source.pre_emphasis = None
    source._phase_vocoder = aubio.pvoc(FFT_SIZE, HOP)
    source._frequency_domain_null = aubio.cvec(FFT_SIZE)
    return source


def hear(source: AudioAnalysisSource) -> None:
    source._audio_sample_callback(np.full(HOP, 0.5, np.float32), HOP, None, None)


def test_no_volume_before_the_first_block(source: AudioAnalysisSource) -> None:
    assert source.measured_volume() is None


def test_volume_while_blocks_arrive(
    source: AudioAnalysisSource, clock: HandClock
) -> None:
    hear(source)
    clock.now += VOLUME_VALID_SECONDS
    volume = source.measured_volume()
    assert volume is not None
    assert volume > 0


def test_no_volume_after_the_stream_closes(
    source: AudioAnalysisSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    hear(source)
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", False)
    assert source.measured_volume() is None


def test_no_volume_from_a_stream_that_sends_nothing(
    source: AudioAnalysisSource, clock: HandClock
) -> None:
    """A web audio client can stay connected and send nothing."""
    hear(source)
    clock.now += VOLUME_VALID_SECONDS + 0.1
    assert source.measured_volume() is None

    hear(source)
    assert source.measured_volume() is not None
