"""AudioAnalysisSource's wiring of aubio.drums: kick, snare and hi-hat hits.

These check LedFx's side only: what the detector is built with and fed, when
it runs and when it is rebuilt. Detection accuracy is aubio-ledfx's to test.
"""

from typing import cast

import aubio
import numpy as np
import pytest

from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    DRUMS_IDLE_S,
    DRUMS_OUTPUTS,
    ONSET_WINDOW,
    AudioAnalysisSource,
)
from ledfx.effects.melbank import MIC_RATE
from tests.test_utilities.fake_ledfx import fake_ledfx

HOP = MIC_RATE // 60


class _Pvoc:
    """Records its size and every sample it was given."""

    built: list[tuple[int, int]]

    def __init__(self, window: int, hop: int) -> None:
        self.window, self.hop = window, hop
        self.samples: list[np.ndarray] = []
        self.spectrum = object()
        _Pvoc.built.append((window, hop))

    def __call__(self, sample: np.ndarray):
        self.samples.append(sample)
        return self.spectrum


class _Drums:
    """Records how it was built and the spectra it was given; reports `out`."""

    built: list[tuple[int, int, int]]
    out = np.zeros(DRUMS_OUTPUTS, dtype=np.float32)

    def __init__(self, window: int, hop: int, samplerate: int) -> None:
        self.spectra: list[object] = []
        _Drums.built.append((window, hop, samplerate))

    def __call__(self, spectrum: object) -> np.ndarray:
        self.spectra.append(spectrum)
        return _Drums.out


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch):
    _Pvoc.built = []
    _Drums.built = []
    _Drums.out = np.zeros(DRUMS_OUTPUTS, dtype=np.float32)
    monkeypatch.setattr(audio_module.aubio, "pvoc", _Pvoc)
    monkeypatch.setattr(audio_module.aubio, "drums", _Drums)


def _source(**config: object) -> AudioAnalysisSource:
    """An AudioAnalysisSource with only its analysis set up (no stream), on a
    known raw sample."""
    source = AudioAnalysisSource.__new__(AudioAnalysisSource)
    source._ledfx = fake_ledfx()
    source._config = AudioConfig.model_validate(config)
    source.initialise_analysis()
    hop = MIC_RATE // source._config.sample_rate
    source._raw_audio_sample = np.full(hop, 0.25, dtype=np.float32)
    source._processed_audio_sample = np.zeros(hop, dtype=np.float32)
    return source


def _next_frame(source: AudioAnalysisSource) -> None:
    """What the stream does on each frame: clear the caches, then run the
    analysis callbacks (only the drums' one here)."""
    source._invalidate_caches()
    source._drums_frame()


@pytest.mark.usefixtures("fakes")
def test_nothing_is_built_until_an_effect_reads_drums() -> None:
    source = _source()
    for _ in range(5):
        _next_frame(source)
    assert _Pvoc.built == []
    assert _Drums.built == []


@pytest.mark.usefixtures("fakes")
def test_drums_gets_its_own_short_pvoc_on_the_raw_sample() -> None:
    source = _source()
    source.drums()

    assert _Pvoc.built == [(ONSET_WINDOW, HOP)]
    assert _Drums.built == [(ONSET_WINDOW, HOP, MIC_RATE)]
    pvoc = cast(_Pvoc, source._drums_pvoc)
    drums = cast(_Drums, source._drums)
    # The raw sample, not the pre-emphasised one, and not frequency_domain().
    assert pvoc.samples == [source._raw_audio_sample]
    assert drums.spectra == [pvoc.spectrum]


@pytest.mark.usefixtures("fakes")
def test_a_low_sample_rate_widens_the_window_to_hold_the_hop() -> None:
    source = _source(sample_rate=20)
    source.drums()
    hop = MIC_RATE // 20
    assert _Drums.built == [(2048, hop, MIC_RATE)]
    assert _Pvoc.built == [(2048, hop)]


@pytest.mark.usefixtures("fakes")
def test_once_read_it_runs_on_every_frame_and_once_per_frame() -> None:
    source = _source()
    source.drums()
    pvoc = cast(_Pvoc, source._drums_pvoc)
    for _ in range(4):
        _next_frame(source)
        # Effects read it after the analysis callbacks: from the cache.
        source.kick_now()
        source.snare_now()
        source.hat_now()
    assert len(pvoc.samples) == 1 + 4


@pytest.mark.usefixtures("fakes")
def test_it_stops_when_no_effect_reads_it() -> None:
    source = _source()
    source.drums()
    idle_frames = int(DRUMS_IDLE_S * source._config.sample_rate)
    for _ in range(idle_frames):
        _next_frame(source)
    assert source._drums is not None
    _next_frame(source)
    assert source._drums is None

    # A later read starts a new one.
    source.drums()
    assert len(_Drums.built) == 2


@pytest.mark.usefixtures("fakes")
def test_accessors_read_their_own_drum() -> None:
    source = _source()
    _Drums.out = np.array([0.0, 1.5, 0.0, 1.0, 1.2, 0.9], dtype=np.float32)
    assert list(source.drums()) == pytest.approx(list(_Drums.out))
    assert (source.kick_now(), source.snare_now(), source.hat_now()) == (
        False,
        True,
        False,
    )
    _next_frame(source)
    _Drums.out = np.array([2.0, 0.0, 1.1, 1.0, 1.0, 1.0], dtype=np.float32)
    _next_frame(source)
    assert (source.kick_now(), source.snare_now(), source.hat_now()) == (
        True,
        False,
        True,
    )


@pytest.mark.usefixtures("fakes")
def test_a_running_detector_is_rebuilt_with_the_analysis() -> None:
    # initialise_analysis runs again on a sample rate or fft_size change
    # (update_config): the new detector takes the new hop.
    source = _source()
    source.drums()
    old = source._drums
    source._config = AudioConfig.model_validate({"sample_rate": 30})
    source.initialise_analysis()
    assert source._drums is not old
    assert _Drums.built[-1] == (ONSET_WINDOW, MIC_RATE // 30, MIC_RATE)


@pytest.mark.usefixtures("fakes")
def test_an_idle_detector_is_not_built_by_a_config_change() -> None:
    source = _source()
    source.initialise_analysis()
    assert _Drums.built == []
    assert source._drums is None


@pytest.mark.usefixtures("fakes")
def test_a_tempo_restart_rebuilds_a_running_detector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _source()
    source._restart_tempo()
    assert _Drums.built == []

    source.drums()
    old = source._drums
    source._restart_tempo()
    assert source._drums is not old
    assert len(_Drums.built) == 2


def test_drums_runs_through_the_installed_aubio() -> None:
    # The real aubio.drums takes the spectrum LedFx builds for it.
    assert hasattr(aubio, "drums")
    source = _source()
    out = source.drums()
    assert len(out) == DRUMS_OUTPUTS
    assert isinstance(source.kick_now(), bool)
