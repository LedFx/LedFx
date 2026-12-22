"""Keybeat2D's beats, which it holds back while the music is silent."""

import pytest

from ledfx.configuration.models import AudioConfig
from ledfx.effects.audio import AudioAnalysisSource
from ledfx.effects.keybeat2d import Keybeat2d
from tests.test_utilities.fake_ledfx import fake_ledfx, give_audio_source


def test_a_new_silence_level_counts_from_the_next_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = AudioAnalysisSource.__new__(AudioAnalysisSource)
    source._config = AudioConfig(min_volume=0.2)
    monkeypatch.setattr(source, "volume", lambda filtered=True: 0.3)
    monkeypatch.setattr(source, "beat_oscillator", lambda: 0.0)
    ledfx = fake_ledfx()
    give_audio_source(ledfx, source)
    effect = Keybeat2d(ledfx, {})
    effect.audio = source

    effect.audio_data_updated(source)
    assert effect.above_min_vol

    source._config = AudioConfig(min_volume=0.5)  # "Silence up to" moved up
    effect.audio_data_updated(source)
    assert not effect.above_min_vol
