"""The resampler that LedFx opens a stream with keeps the highs it analyses."""

import numpy as np
import pytest

from ledfx import audio_devices
from ledfx.effects import audio
from ledfx.effects.audio import AudioAnalysisSource, AudioInputSource
from ledfx.effects.melbank import MIC_RATE
from tests.test_audio_idle_stop import keep_config
from tests.test_utilities import fake_sounddevice
from tests.test_utilities.fake_ledfx import fake_ledfx

BLOCKS = 60


def _stay_silent(stream: fake_sounddevice.InputStream) -> None:
    """The stream opens, but the test plays the blocks."""


@pytest.mark.parametrize("frequency", [1000, 12500])
@pytest.mark.parametrize("rate", [44100, 48000])
def test_a_tone_keeps_its_level(
    monkeypatch: pytest.MonkeyPatch, rate: int, frequency: int
) -> None:
    monkeypatch.setattr(audio, "sd", fake_sounddevice)
    monkeypatch.setattr(AudioInputSource, "_audio", fake_sounddevice)
    monkeypatch.setattr(AudioInputSource, "update_config", keep_config)
    monkeypatch.setattr(fake_sounddevice.InputStream, "start", _stay_silent)
    monkeypatch.setattr(
        audio_devices,
        "_portaudio_devices",
        audio._list_portaudio_devices(),
    )
    core = fake_ledfx({})
    source = AudioAnalysisSource(core, {}, core.audio_service)
    source._activate_inner()
    heard: list[np.ndarray] = []
    source._callbacks = (lambda: heard.append(source.audio_sample(raw=True).copy()),)

    size = rate // 60
    time = np.arange(size * BLOCKS) / rate
    tone = np.sin(2 * np.pi * frequency * time).astype(np.float32)
    for block in tone.reshape(BLOCKS, size):
        source._audio_sample_callback(block, size, None, None)

    # The first blocks hold the filter's start.
    level = np.sqrt(2 * np.mean(np.concatenate(heard[5:]) ** 2))
    assert level == pytest.approx(1, abs=0.05)
    assert {len(block) for block in heard} == {MIC_RATE // 60}
