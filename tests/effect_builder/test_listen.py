"""What a built effect hears, from the real audio analysis fed with made-up
sound."""

import copy
from collections.abc import Collection, Iterator
from unittest.mock import call

import aubio
import numpy as np
import pytest

from ledfx.effect_builder.description import read_description
from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.frame import Floats, Grid
from ledfx.effect_builder.listen import Listener
from ledfx.effect_builder.program import Memory, compile_program
from ledfx.effect_builder.sources import SOURCES, SourceKind, SourceName
from ledfx.effects.audio import AudioAnalysisSource, AudioInputSource
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.test_utilities.audio_core import keep_config
from tests.test_utilities.fake_ledfx import fake_ledfx

HOP = MIC_RATE // 60
SPECTRUM: Floats = np.zeros(24, np.float32)


@pytest.fixture
def audio(monkeypatch: pytest.MonkeyPatch) -> AudioAnalysisSource:
    """A source with its whole analysis, that opens no device."""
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


def _hear(
    audio: AudioAnalysisSource, sound: Floats, sources: Collection[SourceName]
) -> Iterator[Signals]:
    """What a listener hears in each block of sound."""
    listener = Listener()
    for start in range(0, len(sound) - HOP + 1, HOP):
        audio._audio_sample_callback(sound[start : start + HOP], HOP, None, None)
        yield listener.hear(audio, sources, SPECTRUM)


def _tone(frequency: float, seconds: float = 1) -> Floats:
    times = np.arange(int(seconds * MIC_RATE)) / MIC_RATE
    return (0.3 * np.sin(2 * np.pi * frequency * times)).astype(np.float32)


def _drum_beats(count: int) -> Floats:
    """A bass drum, twice a second."""
    times = np.arange(MIC_RATE // 2) / MIC_RATE
    beat = np.sin(2 * np.pi * (50 * times - 5 * np.exp(-30 * times)))
    return np.tile((0.8 * beat * np.exp(-9 * times)).astype(np.float32), count)


def test_each_block_is_handed_to_who_watches(audio: AudioAnalysisSource) -> None:
    list(_hear(audio, _tone(440, 0.1), set()))
    assert audio._ledfx.signals.hear.call_args_list == [call(audio)] * 6


@pytest.mark.parametrize(
    ("frequency", "loudest"),
    [(50, "bass"), (90, "bass"), (180, "bass"), (1000, "mids"), (5000, "highs")],
)
def test_a_tone_is_heard_where_it_belongs(
    audio: AudioAnalysisSource, frequency: float, loudest: SourceName
) -> None:
    sources: set[SourceName] = {"bass", "mids", "highs"}
    *_, last = _hear(audio, _tone(frequency), sources)
    assert max(last.levels, key=last.levels.__getitem__) == loudest
    assert last.levels[loudest] > 0.1


def test_the_pitch_is_a_note(audio: AudioAnalysisSource) -> None:
    *_, last = _hear(audio, _tone(440), {"pitch"})
    assert last.levels["pitch"] == pytest.approx(69 / 127, abs=0.005)


def test_silence_is_0(audio: AudioAnalysisSource) -> None:
    quiet = np.full(MIC_RATE, 1e-5, np.float32)
    *_, last = _hear(audio, quiet, set(SOURCES))
    silent: set[SourceName] = {"bass", "lows", "mids", "highs", "volume", "pitch"}
    assert {name: last.levels[name] for name in silent} == dict.fromkeys(silent, 0)


def test_the_volume_starts_at_silence(audio: AudioAnalysisSource) -> None:
    listener = Listener()
    for volume, expected in ((audio.min_volume, 0), (0.6, 0.5), (1, 1)):
        audio._volume = volume
        heard = listener.hear(audio, {"volume"}, SPECTRUM)
        assert heard.levels["volume"] == pytest.approx(expected)


def test_each_beat_of_a_drum_is_counted_once(audio: AudioAnalysisSource) -> None:
    sources: set[SourceName] = {"kick", "onset"}
    counts = [heard.hits["kick"] for heard in _hear(audio, _drum_beats(6), sources)]
    assert counts == sorted(counts)
    assert 5 <= counts[-1] <= 7


@pytest.mark.parametrize(
    ("hit", "detector"),
    [
        ("onset", "onset"),
        ("kick", "kick_now"),
        ("snare", "snare_now"),
        ("hat", "hat_now"),
    ],
)
def test_each_hit_has_its_own_detector(
    audio: AudioAnalysisSource,
    monkeypatch: pytest.MonkeyPatch,
    hit: SourceName,
    detector: str,
) -> None:
    for name in ("onset", "kick_now", "snare_now", "hat_now"):
        monkeypatch.setattr(audio, name, lambda came=name == detector: came)
    heard = Listener().hear(audio, set(SOURCES) - {"pitch", "beat", "bar"}, SPECTRUM)
    assert [name for name, count in heard.hits.items() if count] == [hit]


def test_a_bar_has_four_beats(
    audio: AudioAnalysisSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(audio, "bar_oscillator", lambda: 2.5)
    heard = Listener().hear(audio, {"beat", "bar"}, SPECTRUM)
    assert heard.levels == {"beat": 0.5, "bar": 0.625}


def test_only_what_is_used_is_worked_out(audio: AudioAnalysisSource) -> None:
    *_, last = _hear(audio, _tone(100, 0.2), {"volume"})
    assert set(last.levels) == {"volume"}
    assert audio._drums is None
    assert audio._pitch_demand.lapsed
    assert audio._freq_power_demand.lapsed


def test_every_source_can_be_heard(audio: AudioAnalysisSource) -> None:
    *_, last = _hear(audio, _tone(100, 0.2), set(SOURCES))
    hits = {name for name, source in SOURCES.items() if source.kind is SourceKind.HIT}
    assert set(last.hits) == hits
    assert set(last.levels) == set(SOURCES) - hits


@pytest.mark.parametrize(
    ("reads", "expected"),
    [(float("nan"), 0), (float("inf"), 0), (-3, 0), (500, 1), (np.float32(0), 0)],
)
def test_a_level_is_always_a_number_from_0_to_1(
    audio: AudioAnalysisSource,
    monkeypatch: pytest.MonkeyPatch,
    reads: float,
    expected: float,
) -> None:
    monkeypatch.setattr(audio, "pitch", lambda: reads)
    heard = Listener().hear(audio, {"pitch"}, SPECTRUM)
    assert heard.levels["pitch"] == expected
    assert type(heard.levels["pitch"]) is float


def test_what_was_heard_does_not_change_later(
    audio: AudioAnalysisSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(audio, "onset", lambda: True)
    listener = Listener()
    shared = np.array([0.5, np.nan, np.inf, -np.inf], np.float32)
    first = listener.hear(audio, {"onset"}, shared)
    shared[:] = 9
    second = listener.hear(audio, {"onset"}, shared)
    np.testing.assert_array_equal(first.spectrum, np.array([0.5, 0, 1, 0], np.float32))
    assert (first.hits["onset"], second.hits["onset"]) == (1, 2)


def test_a_light_flashes_with_the_drum(audio: AudioAnalysisSource) -> None:
    kick = {"follow": "kick", "from": 0, "to": 1}
    node = {"id": "a", "type": "solid", "params": {"brightness": kick}}
    document = {"version": 1, "nodes": [node], "output": "a"}
    program = compile_program(read_description(document), Grid(1, 10), {})
    memory = Memory()
    light = [
        float(program.draw(memory, 1 / 60, heard).max())
        for heard in _hear(audio, _drum_beats(4), program.sources)
    ]
    # From the second beat on: dark just before each, bright just after it.
    for beat in (30, 60, 90):
        assert light[beat - 2] < 0.1
        assert max(light[beat : beat + 6]) == 1
