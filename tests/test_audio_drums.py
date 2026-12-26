"""AudioAnalysisSource's wiring of aubio.drums: kick, snare and hi-hat hits.

These check LedFx's side only: what the detector is built with and fed, when
it runs and when it is rebuilt. Detection accuracy is aubio-ledfx's to test.
"""

from typing import ClassVar, cast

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
from ledfx.effects.math import ExpFilter
from ledfx.effects.melbank import MIC_RATE
from tests.test_utilities.fake_ledfx import fake_ledfx

HOP = MIC_RATE // 60


class _Pvoc:
    """Records its size and every sample it was given."""

    built: ClassVar[list[tuple[int, int]]]

    def __init__(self, window: int, hop: int) -> None:
        self.window, self.hop = window, hop
        self.samples: list[np.ndarray] = []
        self.spectrum = object()
        _Pvoc.built.append((window, hop))

    def __call__(self, sample: np.ndarray):
        self.samples.append(sample)
        return self.spectrum


def _out(*values: float) -> np.ndarray:
    """do_kick's 8 values: kick, snare, hat, their three fluxes, the kick
    probability and the filtered kick."""
    return np.array(values, dtype=np.float32)


class _Drums:
    """Records how it was built and what do_kick was given; its getters read
    `out` as of the last do_kick, as aubio's do."""

    built: ClassVar[list[tuple[int, int, int]]]
    out = _out(0, 0, 0, 1, 1, 1, 0, 0)

    def __init__(self, window: int, hop: int, samplerate: int) -> None:
        self.calls: list[tuple[object, np.ndarray]] = []
        self.last = _out(0, 0, 0, 0, 0, 0, 0, 0)
        _Drums.built.append((window, hop, samplerate))

    def do_kick(self, spectrum: object, samples: np.ndarray) -> np.ndarray:
        self.calls.append((spectrum, samples))
        self.last = _Drums.out.copy()
        return self.last

    def get_kick(self) -> float:
        return float(self.last[0])

    def get_snare(self) -> float:
        return float(self.last[1])

    def get_hat(self) -> float:
        return float(self.last[2])

    def get_kick_flux(self) -> float:
        return float(self.last[3])

    def get_snare_flux(self) -> float:
        return float(self.last[4])

    def get_hat_flux(self) -> float:
        return float(self.last[5])

    def get_kick_probability(self) -> float:
        return float(self.last[6])

    def get_filtered_kick(self) -> float:
        return float(self.last[7])


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch):
    _Pvoc.built = []
    _Drums.built = []
    _Drums.out = _out(0, 0, 0, 1, 1, 1, 0, 0)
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
    source._volume_filter = ExpFilter(1.0)  # loud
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
    # The raw sample, not the pre-emphasised one, and not frequency_domain(),
    # goes to the pvoc; its spectrum and the same raw sample go to do_kick.
    assert pvoc.samples == [source._raw_audio_sample]
    assert len(drums.calls) == 1
    spectrum, samples = drums.calls[0]
    assert spectrum is pvoc.spectrum
    assert samples is source._raw_audio_sample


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
        source.kick_filtered_now()
        source.kick_probability()
        source.snare_now()
        source.hat_now()
        source.drums()
    assert len(pvoc.samples) == 1 + 4
    assert len(cast(_Drums, source._drums).calls) == 1 + 4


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
def test_accessors_read_their_own_value() -> None:
    source = _source()
    _Drums.out = _out(0, 1.5, 0, 1.0, 1.2, 0.9, 0, 0)
    # drums() keeps its 6 values: the hits, then the three levels.
    assert list(source.drums()) == pytest.approx([0, 1.5, 0, 1.0, 1.2, 0.9])
    assert (source.kick_now(), source.snare_now(), source.hat_now()) == (
        False,
        True,
        False,
    )
    assert not source.kick_filtered_now()
    assert source.kick_probability() == 0.0

    _next_frame(source)
    # A kick and a hat now; the classifier passes the kick of 2 frames ago.
    _Drums.out = _out(2.0, 0, 1.1, 1.0, 1.0, 1.0, 0.8, 1.7)
    _next_frame(source)
    assert (source.kick_now(), source.snare_now(), source.hat_now()) == (
        True,
        False,
        True,
    )
    assert source.kick_filtered_now()
    assert source.kick_probability() == pytest.approx(0.8)

    # A bass note: the kick band hit, but the classifier says no.
    _Drums.out = _out(1.4, 0, 0, 1.0, 1.0, 1.0, 0.1, 0)
    _next_frame(source)
    assert source.kick_now()
    assert not source.kick_filtered_now()


@pytest.mark.usefixtures("fakes")
def test_a_failed_step_reads_as_no_hit(monkeypatch: pytest.MonkeyPatch) -> None:
    source = _source()
    source.drums()

    def refuse(spectrum: object, samples: np.ndarray) -> np.ndarray:
        raise ValueError("wrong input size")

    _Drums.out = _out(2.0, 2.0, 2.0, 1, 1, 1, 1.0, 2.0)
    monkeypatch.setattr(cast(_Drums, source._drums), "do_kick", refuse)
    _next_frame(source)
    assert not source.kick_now()
    assert not source.kick_filtered_now()
    assert list(source.drums()) == [0.0] * DRUMS_OUTPUTS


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
    # The real aubio.drums takes the spectrum and samples LedFx gives it.
    source = _source()
    for _ in range(4):
        _next_frame(source)
        out = source.drums()
        assert len(out) == DRUMS_OUTPUTS
        assert isinstance(source.kick_now(), bool)
        assert isinstance(source.kick_filtered_now(), bool)
        assert 0.0 <= source.kick_probability() <= 1.0
    assert isinstance(source._drums, aubio.drums)
