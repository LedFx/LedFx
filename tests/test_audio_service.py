"""AudioService (ledfx/audio_service.py): the audio source's public face."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import aubio
import pytest

from ledfx.audio_service import AudioService
from ledfx.configuration.models import AudioConfig
from ledfx.effects.audio import AudioAnalysisSource, AudioInputSource
from tests.test_utilities.fake_ledfx import fake_ledfx


class _BeatTracker:
    """Stands in for aubio's tempo tracker: a fixed tempo and confidence."""

    def get_bpm(self) -> float:
        return 128.0

    def get_confidence(self) -> float:
        return 0.75


SPECTRUM = aubio.cvec(1024)  # pyrefly: ignore[missing-attribute]


def _source(min_volume: float) -> AudioAnalysisSource:
    """An analysis source that never opens a stream (no __init__)."""
    source = object.__new__(AudioAnalysisSource)
    source._config = AudioConfig.model_validate({"min_volume": min_volume})
    source._tempo = _BeatTracker()
    source._frequency_domain = SPECTRUM
    return source


@pytest.fixture
def core() -> Iterator[MagicMock]:
    ledfx = fake_ledfx({"audio": {"min_volume": 0.3}})
    ledfx.audio = None
    yield ledfx


def test_without_a_source_it_reads_the_config_and_reports_no_audio(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", False)
    monkeypatch.setattr(AudioInputSource, "_last_device_name", None)
    service = AudioService(core)

    assert service.min_volume == 0.3
    assert service.frequency_domain() is None
    assert service.tempo_bpm() == 0.0
    assert service.tempo_confidence() == 0.0
    assert service.stream_active is False
    assert service.active_device_name is None


def test_with_a_source_it_reads_that_source(core: MagicMock) -> None:
    core.audio = _source(min_volume=0.6)
    service = AudioService(core)

    assert service.min_volume == 0.6
    assert service.frequency_domain() is SPECTRUM
    assert service.tempo_bpm() == 128.0
    assert service.tempo_confidence() == 0.75


def test_it_follows_the_source_core_audio_holds_now(core: MagicMock) -> None:
    service = AudioService(core)
    core.audio = _source(min_volume=0.6)
    assert service.min_volume == 0.6

    core.audio = _source(min_volume=0.1)
    assert service.min_volume == 0.1


def test_the_stream_and_device_are_shared_by_every_source(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
    monkeypatch.setattr(AudioInputSource, "_last_device_name", "SENDSPIN: kitchen")
    service = AudioService(core)

    assert service.stream_active is True
    assert service.active_device_name == "SENDSPIN: kitchen"
