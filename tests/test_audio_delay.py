"""delay_ms holds each audio block back without changing it."""

import copy
import queue

import aubio
import numpy as np
import pytest

from ledfx.effects.audio import AudioAnalysisSource, AudioInputSource
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.test_utilities.audio_core import keep_config
from tests.test_utilities.fake_ledfx import fake_ledfx

HOP = MIC_RATE // 60
DELAY_BLOCKS = 3


class Listener:
    """A subscriber that keeps a copy of every block the source plays."""

    def __init__(self, source: AudioAnalysisSource) -> None:
        self._source = source
        self.heard: list[np.ndarray] = []

    def __call__(self) -> None:
        self.heard.append(np.array(self._source.audio_sample(raw=True)))


@pytest.fixture
def source(monkeypatch: pytest.MonkeyPatch) -> AudioAnalysisSource:
    """A source fed through its audio callback, as a 30 kHz device's stream
    feeds it, with a delay of 3 blocks."""
    monkeypatch.setattr(
        AudioInputSource,
        "_volume_filter",
        copy.deepcopy(AudioInputSource._volume_filter),
    )
    monkeypatch.setattr(AudioInputSource, "update_config", keep_config)
    # The stream counts as open, so the source opens no device.
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
    core = fake_ledfx({})
    s = AudioAnalysisSource(core, {}, core.audio_service)
    # What _activate_inner sets up for a stream.
    s.delay_queue = queue.Queue(maxsize=DELAY_BLOCKS)
    s.pre_emphasis = None
    s._phase_vocoder = aubio.pvoc(FFT_SIZE, HOP)
    s._frequency_domain_null = aubio.cvec(FFT_SIZE)
    return s


def test_a_delayed_block_survives_the_driver_reusing_its_buffer(
    source: AudioAnalysisSource,
) -> None:
    """PortAudio writes every block into one buffer. A 30 kHz device's block
    is not resampled, so it reaches the queue as a view of that buffer."""
    blocks = [np.full(HOP, 0.01 * (i + 1), np.float32) for i in range(10)]
    listener = Listener(source)
    source._callbacks = (listener,)
    driver_buffer = np.zeros(HOP, np.float32)

    for block in blocks:
        driver_buffer[:] = block
        source._audio_sample_callback(driver_buffer, HOP, None, None)

    np.testing.assert_array_equal(listener.heard, blocks[:-DELAY_BLOCKS])
