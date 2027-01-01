"""The song sections come from beats that the section tracker's model learned from,
whatever settings the lights' beats have (AudioAnalysisSource.sections)."""

import copy
import threading
from dataclasses import dataclass

import aubio
import numpy as np
import pytest

from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    SECTIONS_WIN,
    AudioAnalysisSource,
    AudioInputSource,
    SongSection,
)
from ledfx.effects.demand import READ_WITHIN_BLOCKS
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.test_utilities.fake_ledfx import fake_ledfx

FPS = 60
# The shared volume filter as a new process has it.
_START_VOLUME_FILTER = copy.deepcopy(AudioInputSource._volume_filter)


def _music(seconds: float, fps: int = FPS, seed: int = 0) -> list[np.ndarray]:
    """Blocks of a kick at 126 bpm, a hi-hat between the kicks, and noise."""
    rng = np.random.default_rng(seed)
    at = np.arange(int(seconds * MIC_RATE)) / MIC_RATE
    beat = 60 / 126
    since_kick, since_hat = at % beat, (at + beat / 2) % beat
    sound = 0.5 * np.sin(2 * np.pi * 55 * since_kick) * np.exp(-since_kick * 18)
    noise = rng.standard_normal(len(at))
    sound += noise * (0.01 + 0.1 * np.exp(-since_hat * 60))
    hop = MIC_RATE // fps
    blocks = len(at) // hop
    return list(sound[: blocks * hop].astype(np.float32).reshape(blocks, hop))


def _silence(seconds: float) -> list[np.ndarray]:
    return [np.zeros(MIC_RATE // FPS, np.float32)] * round(seconds * FPS)


@dataclass
class _Tracker:
    """A beat tracker of aubio, and what it was made with."""

    tempo: aubio.tempo
    method: str
    params: tuple[int, ...]

    def found(self) -> tuple[float, ...]:
        return _found(self.tempo)


def _found(tempo: aubio.tempo) -> tuple[float, ...]:
    """What the tracker makes of all the sound that it has heard."""
    return tempo.get_last(), tempo.get_bpm(), tempo.get_confidence(), tempo.get_phase()


@pytest.fixture
def trackers(monkeypatch: pytest.MonkeyPatch) -> list[_Tracker]:
    """Every beat tracker that LedFx makes in the test."""
    made: list[_Tracker] = []
    make = aubio.tempo

    def tempo(method: str, *params: int) -> aubio.tempo:
        made.append(_Tracker(make(method, *params), method, params))
        return made[-1].tempo

    monkeypatch.setattr(audio_module.aubio, "tempo", tempo)
    return made


def _source(monkeypatch: pytest.MonkeyPatch, **settings: object) -> AudioAnalysisSource:
    """An analysis that hears what _play gives it, as from a stream."""
    monkeypatch.setattr(
        AudioInputSource, "_volume_filter", copy.deepcopy(_START_VOLUME_FILTER)
    )
    source = AudioAnalysisSource.__new__(AudioAnalysisSource)
    source._ledfx = fake_ledfx({})
    source._silence_observer = source._ledfx.audio_service
    source._config = AudioConfig.model_validate(settings)
    _start(source)
    source.delay_queue = None
    source.pre_emphasis = None
    source._callbacks = (source.bar_oscillator, source._sections_tick)
    source._failing_callbacks = set()
    source.block_lock = threading.Lock()
    return source


def _start(source: AudioAnalysisSource) -> None:
    """Begin the analysis with the settings that the source has now."""
    fft_size = source._config.fft_size
    source.initialise_analysis()
    source._phase_vocoder = aubio.pvoc(fft_size, MIC_RATE // source._config.sample_rate)
    source._frequency_domain_null = aubio.cvec(fft_size)


def _play(
    source: AudioAnalysisSource, blocks: list[np.ndarray], *, read: bool = True
) -> list[SongSection | None]:
    """What sections() gives for each block, if something reads it."""
    heard = []
    for block in blocks:
        source._audio_sample_callback(block, len(block), None, None)
        if read:
            heard.append(source.sections())
    return heard


def _expected(blocks: list[np.ndarray]) -> list[SongSection]:
    """The sections as aubio gives them on the beats that its model learned from."""
    hop = len(blocks[0])
    tempo = aubio.tempo("specflux", FFT_SIZE, hop, MIC_RATE)
    finder = aubio.sections(SECTIONS_WIN, hop, MIC_RATE)
    out = []
    for block in blocks:
        tempo(block)
        finder(block, tempo)
        out.append(
            SongSection(
                section=finder.get_section(),
                intensity=float(finder.get_intensity()),
                riser=float(finder.get_riser()),
                drop_start=finder.get_drop_start(),
            )
        )
    return out


@pytest.mark.parametrize(
    "settings",
    [
        {"tempo_method": "beatnn"},
        {"tempo_method": "default"},
        {"tempo_method": "specflux"},
        {"tempo_method": "default", "tempo_range": "fast"},
        {"tempo_method": "default", "beat_advance_ms": 60},
        {"tempo_method": "default", "fft_size": 1024},
        {"tempo_method": "beatnn", "sample_rate": 40},
    ],
    ids=str,
)
def test_the_sections_dont_depend_on_the_settings_for_the_lights_beats(
    monkeypatch: pytest.MonkeyPatch, settings: dict[str, object]
) -> None:
    source = _source(monkeypatch, **settings)
    music = _music(20, fps=source._config.sample_rate)

    heard = _play(source, music)

    assert heard == _expected(music)
    assert len(set(heard)) > 5  # the beats were found, and gave it something to say


@pytest.mark.parametrize("hold_s", [3, 10])
@pytest.mark.parametrize("method", ["beatnn", "default"])
def test_the_sections_dont_count_the_beats_that_are_kept_in_silence(
    monkeypatch: pytest.MonkeyPatch, method: str, hold_s: float
) -> None:
    """Whether they have a beat tracker of their own or share the lights'."""
    source = _source(monkeypatch, tempo_method=method, beat_hold_s=hold_s)
    music = _music(20)
    sound = music[:720] + _silence(hold_s - 0.2) + music[720:]

    assert _play(source, sound) == _expected(sound)


def test_reading_the_sections_leaves_the_lights_beats_as_they_are(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def lights_beats(*, read: bool) -> list[tuple[bool, float, float]]:
        source = _source(monkeypatch, tempo_method="beatnn")
        beats = []
        for block in _music(15) + _silence(2) + _music(10, seed=1):
            _play(source, [block], read=read)
            tempo = source._tempo
            beats.append((source.bpm_beat_now(), source.tempo_bpm(), tempo.get_phase()))
        return beats

    alone = lights_beats(read=False)
    assert lights_beats(read=True) == alone
    assert sum(beat for beat, _, _ in alone) > 20


def test_a_second_tracker_runs_only_while_something_reads_the_sections(
    monkeypatch: pytest.MonkeyPatch, trackers: list[_Tracker]
) -> None:
    source = _source(monkeypatch, tempo_method="beatnn")
    _play(source, _music(2), read=False)
    assert len(trackers) == 1

    _play(source, _music(1))
    lights, own = trackers
    assert (own.method, own.params) == ("specflux", (FFT_SIZE, 500, MIC_RATE))

    _play(source, _music((READ_WITHIN_BLOCKS + 5) / FPS), read=False)
    before = own.found(), lights.found()
    _play(source, _music(1), read=False)
    assert own.found() == before[0]
    assert lights.found() != before[1]


@pytest.mark.parametrize("method", ["default", "specflux"])
def test_one_tracker_is_enough_when_the_lights_have_the_same_beats(
    monkeypatch: pytest.MonkeyPatch, trackers: list[_Tracker], method: str
) -> None:
    source = _source(monkeypatch, tempo_method=method)
    _play(source, _music(2))
    assert len(trackers) == 1


def test_after_silence_it_hears_the_music_from_its_first_block(
    monkeypatch: pytest.MonkeyPatch, trackers: list[_Tracker]
) -> None:
    source = _source(monkeypatch, tempo_method="beatnn")
    music = _music(12)
    hold_s = source._config.beat_hold_s
    _play(source, _silence(0.5) + music + _silence(hold_s + 1))
    _play(source, music)

    alone = aubio.tempo("specflux", FFT_SIZE, len(music[0]), MIC_RATE)
    for block in music:
        alone(block)
    own = [tracker for tracker in trackers if tracker.method == "specflux"]
    assert own[-1].found() == _found(alone)
    assert alone.get_bpm() > 0


def test_a_new_tempo_range_keeps_the_beat_that_the_sections_follow(
    monkeypatch: pytest.MonkeyPatch, trackers: list[_Tracker]
) -> None:
    def update_input(self: AudioInputSource, config: dict[str, object]) -> None:
        self._config = AudioConfig.model_validate(config)

    monkeypatch.setattr(AudioInputSource, "update_config", update_input)
    source = _source(monkeypatch, tempo_method="beatnn")
    music = _music(20)
    heard = _play(source, music[:600])
    source.update_config({"tempo_method": "beatnn", "tempo_range": "fast"})
    heard += _play(source, music[600:])

    assert len(trackers) == 2
    assert heard == _expected(music)


def test_another_rate_starts_the_sections_tracker_again(
    monkeypatch: pytest.MonkeyPatch, trackers: list[_Tracker]
) -> None:
    source = _source(monkeypatch, tempo_method="beatnn")
    _play(source, _music(1))
    source._config = AudioConfig.model_validate(
        {"tempo_method": "beatnn", "sample_rate": 40}
    )
    _start(source)
    _play(source, _music(1, fps=40))

    own = trackers[-1]
    assert (own.method, own.params) == ("specflux", (FFT_SIZE, 750, MIC_RATE))


def test_the_beats_of_ledfx_2_stay_whatever_aubio_calls_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """From aubio-ledfx 1.2.0 on, its "default" is another beat tracker."""
    make = aubio.tempo

    def tempo(method: str, *params: int) -> aubio.tempo:
        return make("beatnn" if method == "default" else method, *params)

    monkeypatch.setattr(audio_module.aubio, "tempo", tempo)
    source = _source(monkeypatch, tempo_method="default")
    alone = make("specflux", FFT_SIZE, MIC_RATE // FPS, MIC_RATE)
    other = make("beatnn", FFT_SIZE, MIC_RATE // FPS, MIC_RATE)

    music = _music(12)
    _play(source, music + _silence(source._config.beat_hold_s + 1), read=False)
    for block in music:
        _play(source, [block], read=False)
        alone(block)
        other(block)
        assert _found(source._tempo) == _found(alone)
    assert _found(other) != _found(alone)  # this sound tells the two apart
