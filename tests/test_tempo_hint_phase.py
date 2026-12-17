"""The tempo range hint and the beat-phase oscillator (aubio-ledfx 0.5.0+)."""

import logging
from collections.abc import Iterable
from types import SimpleNamespace

import numpy as np
import pytest
from pydantic import ValidationError

from ledfx.api.utils import PERMITTED_KEYS
from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    TEMPO_RANGE_BPM,
    AudioAnalysisSource,
    AudioInputSource,
    apply_tempo_prior,
    phase_oscillator_enabled,
    tempo_phase_supported,
    tempo_prior_bpm,
    tempo_prior_supported,
)
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.test_utilities.fake_ledfx import fake_ledfx

HOP = MIC_RATE // 60
FFT_PARAMS = (FFT_SIZE, HOP, MIC_RATE)

needs_prior = pytest.mark.skipif(
    not tempo_prior_supported(),
    reason="the installed aubio-ledfx has no tempo prior (needs 0.5.0+)",
)
needs_phase = pytest.mark.skipif(
    not tempo_phase_supported(),
    reason="the installed aubio-ledfx has no beat phase (needs 0.5.0+)",
)


class _OldTempo:
    """aubio.tempo before 0.5.0: beats only. Plays back a script of beats."""

    def __init__(self, method: str = "default", *params: int) -> None:
        self.method = method
        self.params = params
        self.beats: list[bool] = []
        self.period_s = 0.5

    def __call__(self, sample: object) -> list[float]:
        return [1.0 if self.beats and self.beats.pop(0) else 0.0]

    def get_period_s(self) -> float:
        return self.period_s


class _NewTempo(_OldTempo):
    """aubio.tempo 0.5.0+: a prior, and a phase per hop."""

    def __init__(self, method: str = "default", *params: int) -> None:
        super().__init__(method, *params)
        self.prior = (120.0, 1.0)
        self.prior_calls: list[tuple[float, float]] = []
        self.phases: list[float] = []
        self.phase = 0.0
        self.phase_calls = 0

    def __call__(self, sample: object) -> list[float]:
        if self.phases:
            self.phase = self.phases.pop(0)
        return super().__call__(sample)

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

    def get_phase(self) -> float:
        self.phase_calls += 1
        return self.phase

    def get_pulse(self) -> float:
        # 0 with no tempo: the script uses a phase of exactly 0 for that.
        return max(np.cos(2 * np.pi * self.phase), 0.0) if self.phase else 0.0


@pytest.fixture(autouse=True)
def _fresh_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audio_module, "_tempo_warnings", set())


def _use(monkeypatch: pytest.MonkeyPatch, tempo_class: type[_OldTempo]) -> None:
    monkeypatch.setattr(audio_module.aubio, "tempo", tempo_class)


def _config(**changes: object) -> AudioConfig:
    return AudioConfig.model_validate(changes)


def _source(**changes: object) -> AudioAnalysisSource:
    source = AudioAnalysisSource.__new__(AudioAnalysisSource)
    source._ledfx = fake_ledfx({})
    source._config = _config(**changes)
    source.initialise_analysis()
    return source


def _run(source: AudioAnalysisSource, frames: int) -> list[float]:
    """The bar oscillator after each of frames silent audio frames."""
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
    ],
)
def test_bad_values_are_rejected(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        AudioConfig.model_validate(changes)


def test_the_new_settings_are_settable_through_the_api() -> None:
    for key in ("tempo_range", "tempo_bpm", "beat_oscillator_source"):
        assert key in PERMITTED_KEYS["audio"]


def test_presets_lie_inside_the_custom_bounds() -> None:
    bounds = AudioConfig.model_fields["tempo_bpm"].metadata
    low = next(m.ge for m in bounds if hasattr(m, "ge"))
    high = next(m.le for m in bounds if hasattr(m, "le"))
    assert all(low <= bpm <= high for bpm in TEMPO_RANGE_BPM.values())


# ---- the tempo prior with an older and a newer aubio ------------------------


def test_auto_on_a_fresh_tracker_calls_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(monkeypatch, _NewTempo)
    tempo = _NewTempo()
    apply_tempo_prior(tempo, _config())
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
    _use(monkeypatch, _NewTempo)
    tempo = _NewTempo()
    apply_tempo_prior(tempo, _config(**changes))
    assert tempo.prior_calls == [(centre, 1.0)]


def test_back_to_auto_restores_aubios_prior(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, _NewTempo)
    tempo = _NewTempo()
    apply_tempo_prior(tempo, _config(tempo_range="slow"))
    apply_tempo_prior(tempo, _config(tempo_range="slow"))
    apply_tempo_prior(tempo, _config())
    assert tempo.prior_calls == [(90.0, 1.0), (120.0, 1.0)]


def test_a_centre_aubio_refuses_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _use(monkeypatch, _NewTempo)
    tempo = _NewTempo()
    # As if a lower audio frame rate had narrowed the tracker's range.
    monkeypatch.setitem(TEMPO_RANGE_BPM, "fast", 2000.0)
    with caplog.at_level(logging.WARNING, logger="ledfx.effects.audio"):
        apply_tempo_prior(tempo, _config(tempo_range="fast"))
    assert tempo.prior == (120.0, 1.0)
    assert "Could not centre the tempo prior on 2000.0 bpm" in caplog.text


def test_older_aubio_ignores_the_range_and_warns_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _use(monkeypatch, _OldTempo)
    assert not tempo_prior_supported()
    with caplog.at_level(logging.WARNING, logger="ledfx.effects.audio"):
        apply_tempo_prior(_OldTempo(), _config(tempo_range="fast"))
        apply_tempo_prior(_OldTempo(), _config(tempo_range="slow"))
    assert caplog.text.count("tempo_range needs aubio-ledfx 0.5.0") == 1


def test_older_aubio_on_auto_logs_nothing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _use(monkeypatch, _OldTempo)
    with caplog.at_level(logging.WARNING, logger="ledfx.effects.audio"):
        source = _source()
    assert isinstance(source._tempo, _OldTempo)
    assert not source._phase_oscillator
    assert caplog.text == ""


def test_analysis_applies_the_range_to_its_tracker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use(monkeypatch, _NewTempo)
    source = _source(tempo_range="house")
    assert source._tempo.params == FFT_PARAMS
    assert source._tempo.prior_calls == [(128.0, 1.0)]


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
    _use(monkeypatch, _NewTempo)
    return _source(**changes)


def test_a_range_change_keeps_the_running_tracker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _live_source(monkeypatch)
    tracker = source._tempo

    source.update_config({"tempo_range": "fast"})
    source.update_config({"tempo_range": "custom", "tempo_bpm": 95})

    assert source._tempo is tracker
    assert tracker.prior_calls == [(170.0, 1.0), (95.0, 1.0)]


def test_an_oscillator_source_change_keeps_the_running_tracker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _live_source(monkeypatch)
    tracker = source._tempo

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
    tracker = source._tempo

    source.update_config(changes)

    assert source._tempo is not tracker
    if changes:
        assert source._tempo.prior_calls == [(170.0, 1.0)]


# ---- the bar and beat oscillators -------------------------------------------


def test_phase_needs_the_setting_and_a_newer_aubio(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _use(monkeypatch, _NewTempo)
    assert not phase_oscillator_enabled(_config())
    assert phase_oscillator_enabled(_config(beat_oscillator_source="phase"))

    _use(monkeypatch, _OldTempo)
    with caplog.at_level(logging.WARNING, logger="ledfx.effects.audio"):
        assert not phase_oscillator_enabled(_config(beat_oscillator_source="phase"))
        assert not phase_oscillator_enabled(_config(beat_oscillator_source="phase"))
    assert caplog.text.count("'phase' needs aubio-ledfx 0.5.0") == 1


def test_beats_mode_never_reads_the_phase(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, _NewTempo)
    source = _source()
    source._tempo.beats = [False, True, False, True]
    source._tempo.phases = [0.3, 0.6, 0.9, 0.2]

    values = _run(source, 4)

    assert source._tempo.phase_calls == 0
    # Each reported beat starts the next one exactly.
    assert values[1] == 1
    assert values[3] == 2


def _phase_source(monkeypatch: pytest.MonkeyPatch, phases: Iterable[float]):
    _use(monkeypatch, _NewTempo)
    source = _source(beat_oscillator_source="phase")
    source._tempo.phases = list(phases)
    return source


def test_phase_drives_the_oscillator_and_counts_its_wraps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    phases = [0.2, 0.5, 0.8, 0.1, 0.4, 0.7, 0.05, 0.35, 0.7, 0.95, 0.3, 0.6, 0.9, 0.2]
    source = _phase_source(monkeypatch, phases)
    # Reported beats no longer move the count.
    source._tempo.beats = [True] * len(phases)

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


@pytest.mark.parametrize("then", ["dropout", "beats"])
def test_after_a_hold_across_the_beat_the_fallback_continues_from_it(
    monkeypatch: pytest.MonkeyPatch, then: str
) -> None:
    clock = [1000.0]
    monkeypatch.setattr(audio_module, "time", SimpleNamespace(time=lambda: clock[0]))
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
    monkeypatch.setattr(audio_module, "time", SimpleNamespace(time=lambda: clock[0]))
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
    source._tempo.beats = [False, True, False, False, False, True]

    values = _run(source, 6)

    # The first reported beat counts while there is no phase.
    assert values[1] == 1
    assert values[2:4] == pytest.approx([1.25, 1.5])
    # Silence: the count runs on from where the phase left it, at its period,
    # until the next reported beat.
    assert 1.5 <= values[4] < 2
    assert values[5] == 2


# ---- the real aubio ---------------------------------------------------------


def _accented_clicks(bpm: float, weak: float, seconds: float = 20.0) -> np.ndarray:
    """Noise bursts at bpm, every other one at weak times the level. The
    strong bursts alone run at half of bpm, so the tempo is either."""
    n = int(seconds * MIC_RATE)
    signal = np.zeros(n, dtype=np.float32)
    rng = np.random.default_rng(0)
    burst = int(0.02 * MIC_RATE)
    envelope = np.exp(-np.arange(burst) / (0.004 * MIC_RATE))
    for k, start in enumerate(np.arange(0, n - burst, 60.0 * MIC_RATE / bpm)):
        i = round(start)
        level = 1.0 if k % 2 == 0 else weak
        signal[i : i + burst] += rng.standard_normal(burst) * envelope * level
    return signal


def _final_bpm(source: AudioAnalysisSource, signal: np.ndarray) -> float:
    for frame in range(signal.size // HOP):
        source._raw_audio_sample = signal[frame * HOP : (frame + 1) * HOP]
        source._invalidate_caches()
        source.bar_oscillator()
    return source._tempo.get_bpm()


@needs_prior
@pytest.mark.parametrize(
    ("bpm", "weak", "tempo_range", "expected"),
    [
        # 170 bpm drum and bass with a weak backbeat: auto reads 85.
        (170.0, 0.3, "fast", 170.0),
        # 90 bpm with strong half-beats: auto reads 180.
        (180.0, 0.5, "slow", 90.0),
    ],
)
def test_the_hint_finds_the_right_octave(
    bpm: float, weak: float, tempo_range: str, expected: float
) -> None:
    signal = _accented_clicks(bpm, weak)

    hinted = _final_bpm(_source(tempo_range=tempo_range), signal)
    default = _final_bpm(_source(), signal)

    assert hinted == pytest.approx(expected, rel=0.02)
    # The signal really is an octave trap for aubio's default prior.
    assert default != pytest.approx(expected, rel=0.02)


@needs_phase
def test_real_phase_wraps_on_each_click() -> None:
    period = 0.5
    rng = np.random.default_rng(0)
    signal = 0.001 * rng.standard_normal(12 * MIC_RATE)
    starts = np.arange(0.25, 12, period)
    decay = np.exp(-np.arange(MIC_RATE // 20) / (MIC_RATE * 0.005))
    for start in starts:
        i = int(start * MIC_RATE)
        n = min(decay.size, signal.size - i)
        signal[i : i + n] += 0.5 * decay[:n] * rng.standard_normal(n)
    source = _source(beat_oscillator_source="phase")

    values = []
    for frame in range(signal.size // HOP):
        source._raw_audio_sample = signal[frame * HOP : (frame + 1) * HOP].astype(
            np.float32
        )
        source._invalidate_caches()
        values.append(source.bar_oscillator())

    assert all(0 <= v < 4 for v in values)
    # Once the tempo is found (well inside 4 s), the beat moves on once per
    # click, one count at a time, within two audio frames of it.
    first = int(4 * MIC_RATE / HOP)
    steps = [
        (frame, int(values[frame]) - int(values[frame - 1]))
        for frame in range(first, len(values))
        if int(values[frame]) != int(values[frame - 1])
    ]
    assert all(step in (1, -3) for _, step in steps)
    assert len(steps) == np.count_nonzero(starts > (first + 1) * HOP / MIC_RATE)
    for frame, _ in steps:
        heard = (frame + 1) * HOP / MIC_RATE
        assert min(abs(heard - starts)) <= 2 * HOP / MIC_RATE
