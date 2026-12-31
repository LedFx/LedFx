"""The tempo range hint and the beat-phase oscillator."""

import logging
from collections.abc import Iterable
from typing import cast

import aubio
import numpy as np
import pytest
from pydantic import ValidationError

from ledfx.configuration.models import AudioConfig
from ledfx.configuration.permitted_keys import PERMITTED_KEYS
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    AUBIO_DEFAULT_TEMPO_PRIOR_BPM,
    TEMPO_RANGE_BPM,
    AudioAnalysisSource,
    AudioInputSource,
    apply_tempo_prior,
    phase_oscillator_enabled,
    tempo_prior_bpm,
)
from ledfx.effects.math import ExpFilter
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.logged import logged

HOP = MIC_RATE // 60
FFT_PARAMS = (FFT_SIZE, HOP, MIC_RATE)


class _FakeTempo:
    """aubio.tempo: plays back a script of beats and phases, and records the
    prior it is given."""

    def __init__(self, method: str = "default", *params: int) -> None:
        self.method = method
        self.params = params
        self.beats: list[bool] = []
        self.period_s = 0.5
        self.prior = (120.0, 1.0)
        self.prior_calls: list[tuple[float, float]] = []
        self.phases: list[float] = []
        self.phase = 0.0
        self.beat = False
        self.phase_calls = 0
        self.advance_ms = 0.0

    def __call__(self, sample: object) -> list[float]:
        if self.phases:
            self.phase = self.phases.pop(0)
        self.beat = bool(self.beats and self.beats.pop(0))
        return [1.0 if self.beat else 0.0]

    def is_beat(self) -> bool:
        return self.beat

    def get_period_s(self) -> float:
        return self.period_s

    def set_prior(self, centre_bpm: float, width: float) -> int:
        if not 41 <= centre_bpm <= 1800:
            raise ValueError("error running aubio_tempo_set_prior")
        self.prior_calls.append((centre_bpm, width))
        self.prior = (centre_bpm, width)
        return 0

    def get_prior(self) -> float:
        return self.prior[0]

    def get_prior_width(self) -> float:
        return self.prior[1]

    def set_phase_advance_ms(self, advance_ms: float) -> None:
        self.advance_ms = advance_ms

    def set_hold_s(self, seconds: float) -> None:
        pass

    def get_phase(self) -> float:
        self.phase_calls += 1
        return self.phase

    def get_pulse(self) -> float:
        # 0 with no tempo: the script uses a phase of exactly 0 for that.
        return max(np.cos(2 * np.pi * self.phase), 0.0) if self.phase else 0.0


def _use(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audio_module.aubio, "tempo", _FakeTempo)


def _config(**changes: object) -> AudioConfig:
    return AudioConfig.model_validate(changes)


def _fake(source: AudioAnalysisSource) -> _FakeTempo:
    """The source's tracker, which _use made a _FakeTempo."""
    assert isinstance(source._tempo, _FakeTempo)
    return source._tempo


def _source(**changes: object) -> AudioAnalysisSource:
    source = AudioAnalysisSource.__new__(AudioAnalysisSource)
    source._ledfx = fake_ledfx({})
    source._config = _config(**changes)
    source.initialise_analysis()
    # Above min_volume, so the tracker runs on every frame: it waits out
    # silence (tests/test_tempo_silence_restart.py).
    source._volume_filter = ExpFilter(1.0, alpha_decay=0.99, alpha_rise=0.99)
    return source


def _run(source: AudioAnalysisSource, frames: int) -> list[float]:
    """The bar oscillator after each of frames audio frames, which the scripted
    tracker hears as sound."""
    values = []
    for _ in range(frames):
        source._raw_audio_sample = np.zeros(HOP, dtype=np.float32)
        source._invalidate_caches()
        values.append(source.bar_oscillator())
    return values


# ---- config -----------------------------------------------------------------


def test_defaults_leave_aubio_alone() -> None:
    config = AudioConfig()
    assert config.tempo_range == "auto"
    assert config.tempo_bpm == 120
    assert config.beat_oscillator_source == "beats"
    assert config.beat_advance_ms == 0
    assert config.beat_hold_s == 2
    assert tempo_prior_bpm(config) is None


@pytest.mark.parametrize(
    ("tempo_range", "bpm"),
    [("slow", 90.0), ("house", 128.0), ("fast", 170.0), ("auto", None)],
)
def test_each_tempo_range_maps_to_its_bpm(tempo_range: str, bpm: float | None) -> None:
    assert tempo_prior_bpm(_config(tempo_range=tempo_range)) == bpm


def test_custom_tempo_range_uses_tempo_bpm() -> None:
    config = _config(tempo_range="custom", tempo_bpm="140")
    assert tempo_prior_bpm(config) == 140.0


def test_tempo_bpm_is_ignored_unless_custom() -> None:
    assert tempo_prior_bpm(_config(tempo_range="fast", tempo_bpm=100)) == 170.0


@pytest.mark.parametrize(
    "changes",
    [
        {"tempo_range": "dnb"},
        {"tempo_range": None},
        {"tempo_bpm": 49},
        {"tempo_bpm": 221},
        {"beat_oscillator_source": "pulse"},
        {"beat_oscillator_source": True},
        {"beat_advance_ms": -1},
        {"beat_advance_ms": 201},
        {"beat_hold_s": 0.4},
        {"beat_hold_s": 10.1},
    ],
)
def test_bad_values_are_rejected(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        AudioConfig.model_validate(changes)


def test_the_new_settings_are_settable_through_the_api() -> None:
    for key in (
        "tempo_range",
        "tempo_bpm",
        "beat_oscillator_source",
        "beat_advance_ms",
        "beat_hold_s",
    ):
        assert key in PERMITTED_KEYS["audio"]


def test_presets_lie_inside_the_custom_bounds() -> None:
    bounds = AudioConfig.model_fields["tempo_bpm"].metadata
    low = next(m.ge for m in bounds if hasattr(m, "ge"))
    high = next(m.le for m in bounds if hasattr(m, "le"))
    assert all(low <= bpm <= high for bpm in TEMPO_RANGE_BPM.values())


# ---- the tempo prior --------------------------------------------------------


def test_auto_on_a_fresh_tracker_calls_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(monkeypatch)
    tempo = _FakeTempo()
    apply_tempo_prior(cast(aubio.tempo, tempo), _config())
    assert tempo.prior_calls == []


@pytest.mark.parametrize(
    ("changes", "centre"),
    [
        ({"tempo_range": "slow"}, 90.0),
        ({"tempo_range": "house"}, 128.0),
        ({"tempo_range": "fast"}, 170.0),
        ({"tempo_range": "custom", "tempo_bpm": 100}, 100.0),
    ],
)
def test_a_range_centres_the_prior_with_the_stock_width(
    monkeypatch: pytest.MonkeyPatch, changes: dict[str, object], centre: float
) -> None:
    _use(monkeypatch)
    tempo = _FakeTempo()
    apply_tempo_prior(cast(aubio.tempo, tempo), _config(**changes))
    assert tempo.prior_calls == [(centre, 1.0)]


def test_back_to_auto_restores_aubios_prior(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch)
    tempo = _FakeTempo()
    apply_tempo_prior(cast(aubio.tempo, tempo), _config(tempo_range="slow"))
    apply_tempo_prior(cast(aubio.tempo, tempo), _config(tempo_range="slow"))
    apply_tempo_prior(cast(aubio.tempo, tempo), _config())
    assert tempo.prior_calls == [(90.0, 1.0), (120.0, 1.0)]


def test_a_centre_aubio_refuses_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _use(monkeypatch)
    tempo = _FakeTempo()
    # As if a lower audio frame rate had narrowed the tracker's range.
    monkeypatch.setitem(TEMPO_RANGE_BPM, "fast", 2000.0)
    with caplog.at_level(logging.WARNING, logger="ledfx.effects.audio"):
        apply_tempo_prior(cast(aubio.tempo, tempo), _config(tempo_range="fast"))
    assert tempo.prior == (120.0, 1.0)
    assert len(logged(caplog, "ledfx.effects.audio")) == 1


def test_analysis_applies_the_range_to_its_tracker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(monkeypatch)
    source = _source(tempo_range="house")
    assert _fake(source).params == FFT_PARAMS
    assert _fake(source).prior_calls == [(128.0, 1.0)]


# ---- the beat advance -------------------------------------------------------


@pytest.mark.parametrize("advance_ms", [0, 26, 200])
def test_every_tracker_gets_the_advance(
    monkeypatch: pytest.MonkeyPatch, advance_ms: int
) -> None:
    _use(monkeypatch)
    source = _source(beat_advance_ms=advance_ms)
    first = _fake(source)
    assert first.advance_ms == advance_ms

    source._restart_tempo()  # sound after silence

    assert source._tempo is not first
    assert _fake(source).advance_ms == advance_ms


# ---- live changes -----------------------------------------------------------


def _live_source(
    monkeypatch: pytest.MonkeyPatch, **changes: object
) -> AudioAnalysisSource:
    """A source whose input side only merges and validates the config."""

    def update_input(self: AudioInputSource, config: dict[str, object]) -> None:
        self._config = AudioConfig.model_validate(
            {**self._config.model_dump(), **config}
        )

    monkeypatch.setattr(AudioInputSource, "update_config", update_input)
    _use(monkeypatch)
    return _source(**changes)


def test_a_range_change_keeps_the_running_tracker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _live_source(monkeypatch)
    tracker = _fake(source)

    source.update_config({"tempo_range": "fast"})
    source.update_config({"tempo_range": "custom", "tempo_bpm": 95})

    assert source._tempo is tracker
    assert tracker.prior_calls == [(170.0, 1.0), (95.0, 1.0)]


def test_an_advance_change_keeps_the_running_tracker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _live_source(monkeypatch)
    tracker = _fake(source)

    source.update_config({"beat_advance_ms": 26})
    assert (source._tempo, tracker.advance_ms) == (tracker, 26)

    source.update_config({"beat_advance_ms": 0})
    assert (source._tempo, tracker.advance_ms) == (tracker, 0)


def test_a_min_volume_change_keeps_the_running_tracker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _live_source(monkeypatch)
    tracker = _fake(source)

    source.update_config({"min_volume": 0.4})

    assert source._tempo is tracker
    assert source.min_volume == 0.4


def test_an_oscillator_source_change_keeps_the_running_tracker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _live_source(monkeypatch)
    tracker = _fake(source)

    source.update_config({"beat_oscillator_source": "phase"})

    assert source._tempo is tracker
    assert source._phase_oscillator


@pytest.mark.parametrize(
    "changes", [{"onset_method": "energy", "tempo_range": "fast"}, {}]
)
def test_other_changes_still_rebuild_the_analysis(
    monkeypatch: pytest.MonkeyPatch, changes: dict[str, object]
) -> None:
    source = _live_source(monkeypatch)
    tracker = _fake(source)

    source.update_config(changes)

    assert source._tempo is not tracker
    if changes:
        assert _fake(source).prior_calls == [(170.0, 1.0)]


# ---- the bar and beat oscillators -------------------------------------------


def test_phase_follows_the_setting() -> None:
    assert not phase_oscillator_enabled(_config())
    assert phase_oscillator_enabled(_config(beat_oscillator_source="phase"))


def test_beats_mode_never_reads_the_phase(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch)
    source = _source()
    _fake(source).beats = [False, True, False, True]
    _fake(source).phases = [0.3, 0.6, 0.9, 0.2]

    values = _run(source, 4)

    assert _fake(source).phase_calls == 0
    # Each reported beat starts the next one exactly.
    assert values[1] == 1
    assert values[3] == 2


def _phase_source(monkeypatch: pytest.MonkeyPatch, phases: Iterable[float]):
    _use(monkeypatch)
    source = _source(beat_oscillator_source="phase")
    _fake(source).phases = list(phases)
    return source


def test_phase_drives_the_oscillator_and_counts_its_wraps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    phases = [0.2, 0.5, 0.8, 0.1, 0.4, 0.7, 0.05, 0.35, 0.7, 0.95, 0.3, 0.6, 0.9, 0.2]
    source = _phase_source(monkeypatch, phases)
    # Reported beats no longer move the count.
    _fake(source).beats = [True] * len(phases)

    values = _run(source, len(phases))

    expected = [0.2, 0.5, 0.8, 1.1, 1.4, 1.7, 2.05, 2.35, 2.7, 2.95, 3.3, 3.6, 3.9, 0.2]
    assert values == pytest.approx(expected)
    assert all(0 <= v < 4 for v in values)
    assert source.beat_oscillator() == pytest.approx(0.2)


def test_a_small_step_back_holds_the_oscillator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    phases = [0.30, 0.33, 0.31, 0.36, 0.6, 0.85, 0.98, 0.02, 0.97, 0.05]
    source = _phase_source(monkeypatch, phases)

    values = _run(source, len(phases))

    expected = [0.30, 0.33, 0.33, 0.36, 0.6, 0.85, 0.98, 1.02, 1.02, 1.05]
    assert values == pytest.approx(expected)
    assert values == sorted(values)


def test_a_re_sync_after_a_hold_is_not_a_wrap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 0.79 is held at 0.90; 0.38 is 0.41 behind 0.79 (a re-sync), though
    # more than half a beat from the held 0.90.
    source = _phase_source(monkeypatch, [0.90, 0.79, 0.38, 0.45])

    values = _run(source, 4)

    assert values == pytest.approx([0.90, 0.90, 0.38, 0.45])


def test_between_counted_beats_the_oscillator_goes_by_the_clock_of_the_audio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [1000.0]
    monkeypatch.setattr("timeit.default_timer", lambda: clock[0])
    _use(monkeypatch)
    source = _source()
    _fake(source).beats = [True]

    [beat] = _run(source, 1)
    clock[0] += 0.25  # half a beat

    assert _run(source, 1) == [pytest.approx(beat + 0.5)]


@pytest.mark.parametrize("then", ["dropout", "beats"])
def test_after_a_hold_across_the_beat_the_fallback_continues_from_it(
    monkeypatch: pytest.MonkeyPatch, then: str
) -> None:
    clock = [1000.0]
    monkeypatch.setattr("timeit.default_timer", lambda: clock[0])
    # 0.97 after 0.02 is held at 1.02, though its raw wrap goes back a beat.
    source = _phase_source(monkeypatch, [0.98, 0.02, 0.97, 0.0])

    values = _run(source, 3)
    if then == "beats":
        source._phase_oscillator = False
    clock[0] += 0.05
    values += _run(source, 1)

    assert values[:3] == pytest.approx([0.98, 1.02, 1.02])
    # The beat counting runs on from 1.02: 0.05 s at a 0.5 s beat is 0.1.
    assert values[3] == pytest.approx(1.12)


@pytest.mark.parametrize("then", ["dropout", "beats"])
def test_the_fallback_does_not_count_the_time_a_value_was_held(
    monkeypatch: pytest.MonkeyPatch, then: str
) -> None:
    clock = [1000.0]
    monkeypatch.setattr("timeit.default_timer", lambda: clock[0])
    # 0.25 after 0.30 is held at 0.30 for 0.05 s.
    source = _phase_source(monkeypatch, [0.30, 0.25, 0.0])

    values = _run(source, 1)
    clock[0] += 0.05
    values += _run(source, 1)
    if then == "beats":
        source._phase_oscillator = False
    clock[0] += 0.05
    values += _run(source, 1)

    assert values[:2] == pytest.approx([0.30, 0.30])
    # From the held 0.30, 0.05 s at a 0.5 s beat is 0.1 on.
    assert values[2] == pytest.approx(0.40)


def test_a_large_step_back_across_the_beat_takes_the_count_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _phase_source(monkeypatch, [0.7, 0.95, 0.1, 0.8, 0.95, 0.2])

    values = _run(source, 6)

    # 0.1 -> 0.8 is 0.3 of a beat back: a re-sync, followed.
    assert values == pytest.approx([0.7, 0.95, 1.1, 0.8, 0.95, 1.2])


def test_without_a_phase_the_beat_count_takes_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # No tempo yet (phase and pulse 0), then a phase, then silence again.
    source = _phase_source(monkeypatch, [0.0, 0.0, 0.25, 0.5, 0.0, 0.0])
    _fake(source).beats = [False, True, False, False, False, True]

    values = _run(source, 6)

    # The first reported beat counts while there is no phase.
    assert values[1] == 1
    assert values[2:4] == pytest.approx([1.25, 1.5])
    # Silence: the count runs on from where the phase left it, at its period,
    # until the next reported beat.
    assert 1.5 <= values[4] < 2
    assert values[5] == 2


# ---- the real aubio ---------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "centre"),
    [
        ({}, AUBIO_DEFAULT_TEMPO_PRIOR_BPM),
        ({"tempo_range": "slow"}, 90.0),
        ({"tempo_range": "house"}, 128.0),
        ({"tempo_range": "fast"}, 170.0),
        ({"tempo_range": "custom", "tempo_bpm": 100}, 100.0),
    ],
)
def test_real_tracker_takes_each_preset(
    changes: dict[str, object], centre: float
) -> None:
    source = _source(**changes)

    assert source._tempo.get_prior() == pytest.approx(centre)
    assert source._tempo.get_prior_width() == pytest.approx(1.0)


@pytest.mark.parametrize("advance_ms", [0, 26, 200])
def test_real_tracker_takes_the_advance(advance_ms: int) -> None:
    tempo = _source(beat_advance_ms=advance_ms)._tempo

    assert tempo.get_phase_advance_ms() == pytest.approx(advance_ms)


def test_real_tracker_keeps_aubios_fast_response() -> None:
    """LedFx leaves fast_response to aubio, whichever way its default goes."""
    stock = aubio.tempo("specflux", *FFT_PARAMS)

    variants: list[dict[str, object]] = [
        {},
        {"tempo_range": "fast", "beat_oscillator_source": "phase"},
    ]
    for changes in variants:
        tempo = _source(**changes)._tempo
        assert tempo.get_fast_response() == stock.get_fast_response()
