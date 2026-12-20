"""Color Chord and the note finder it reads (AudioAnalysisSource.held_notes).

These check LedFx's wiring to aubio-ledfx's note finder, with a stand-in: when
it is built, that it is fed the analysis's spectrum only while read, and what
the effect draws for the notes it reports. Not aubio's results."""

import colorsys
from types import SimpleNamespace
from typing import ClassVar, cast

import numpy as np
import pytest

from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import AudioAnalysisSource, HeldNotes
from ledfx.effects.color_chord import ColorChord
from ledfx.effects.demand import READ_WITHIN_BLOCKS
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.test_utilities.fake_ledfx import fake_ledfx

E, A = 4.0, 9.0  # positions on the circle of pitch classes


class _FakeNoteFinder:
    """Stands in for aubio.notefinder: holds E and A, counts its calls."""

    built: ClassVar[list[tuple[int, ...]]] = []

    def __init__(self, *params: int) -> None:
        _FakeNoteFinder.built.append(params)
        self.spectra: list[object] = []

    def __call__(self, spectrum: object) -> np.ndarray:
        self.spectra.append(spectrum)
        return np.zeros(12, dtype=np.float32)

    def get_positions(self) -> list[float]:
        return [E, A, -1.0, -1.0]

    def get_amplitudes(self) -> list[float]:
        return [0.6, 0.3, 0.0, 0.0]

    def get_slow_amplitudes(self) -> list[float]:
        return [0.5, 0.5, 0.0, 0.0]

    def get_ids(self) -> list[float]:
        return [3.0, 7.0, 0.0, 0.0]


def _source(monkeypatch: pytest.MonkeyPatch) -> AudioAnalysisSource:
    source = AudioAnalysisSource.__new__(AudioAnalysisSource)
    source._ledfx = fake_ledfx({"melbanks": {}})
    source._config = AudioConfig.model_validate({})
    source.initialise_analysis()
    source._frequency_domain = audio_module.aubio.cvec(
        FFT_SIZE
    )  # set by the audio stream
    return source


def _next_block(source: AudioAnalysisSource) -> None:
    source.held_notes.cache_clear()
    source._held_notes_compute.cache_clear()
    source._held_notes_tick()


def test_without_a_note_finder_held_notes_is_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(audio_module.aubio, "notefinder", raising=False)
    source = _source(monkeypatch)

    assert source.held_notes() is None
    _next_block(source)
    assert source._note_finder is None


def test_the_note_finder_is_built_on_the_first_read_and_fed_the_spectrum_while_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _FakeNoteFinder.built = []
    monkeypatch.setattr(
        audio_module.aubio, "notefinder", _FakeNoteFinder, raising=False
    )
    source = _source(monkeypatch)

    for _ in range(5):
        _next_block(source)
    assert _FakeNoteFinder.built == []

    notes = source.held_notes()
    assert _FakeNoteFinder.built == [(FFT_SIZE, MIC_RATE)]
    assert notes is not None and list(notes.positions[:2]) == [E, A]
    finder = source._note_finder
    assert isinstance(finder, _FakeNoteFinder)
    assert finder.spectra == [
        source._frequency_domain
    ]  # the spectrum this analysis computed

    _next_block(source)
    assert len(finder.spectra) == 2
    for _ in range(READ_WITHIN_BLOCKS + 3):
        _next_block(source)
    fed = len(finder.spectra)
    _next_block(source)
    assert len(finder.spectra) == fed  # no reader: not fed


# ---- the effect --------------------------------------------------------------


def _effect(n: int = 60) -> SimpleNamespace:
    effect = SimpleNamespace(
        pixel_count=n, pixels=np.zeros((n, 3)), config=ColorChord.Config(smoothing=0.0)
    )
    ColorChord.on_activate(cast(ColorChord, effect), n)
    return effect


def _notes(
    strengths: tuple[float, float], positions: tuple[float, float] = (E, A)
) -> HeldNotes:
    return HeldNotes(
        positions=np.array([*positions, -1.0], dtype=np.float32),
        strengths=np.array([*strengths, 0.0], dtype=np.float32),
        slow_strengths=np.array([0.5, 0.5, 0.0], dtype=np.float32),
        ids=np.array([3.0, 7.0, 0.0], dtype=np.float32),
    )


def _draw(effect: SimpleNamespace, notes: HeldNotes | None) -> np.ndarray:
    data = SimpleNamespace(held_notes=lambda: notes)
    ColorChord.audio_data_updated(
        cast(ColorChord, effect), cast(AudioAnalysisSource, data)
    )
    ColorChord.render(cast(ColorChord, effect))
    return effect.pixels


def _hue_class(rgb: np.ndarray) -> int:
    return round(colorsys.rgb_to_hsv(*(rgb / 255.0))[0] * 12) % 12


def test_each_held_note_is_a_segment_in_its_pitch_class_colour() -> None:
    px = _draw(_effect(), _notes((0.6, 0.6)))
    lit = px.max(-1) > 20
    assert lit[:5].all() and lit[-10:-5].all()
    assert _hue_class(px[2]) == 4 and _hue_class(px[-8]) == 9  # E, then A
    assert not lit[29]  # the dark gap between the two segments


def test_segments_keep_their_place_while_their_notes_last() -> None:
    effect = _effect()
    first = _draw(effect, _notes((0.6, 0.6))).copy()
    later = _draw(effect, _notes((0.3, 0.6)))
    assert _hue_class(first[2]) == _hue_class(later[2]) == 4  # E stays first


def test_a_fading_chord_lights_less_of_the_strip_and_silence_none() -> None:
    effect = _effect()
    loud = (_draw(effect, _notes((0.6, 0.6))).max(-1) > 20).sum()
    soft = (_draw(effect, _notes((0.15, 0.15))).max(-1) > 20).sum()
    assert soft < loud
    assert not (_draw(effect, None).max(-1) > 20).any()
