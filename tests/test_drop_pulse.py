"""Drop Pulse and the section tracker it reads (AudioAnalysisSource.sections).

These check LedFx's wiring to aubio-ledfx's section tracker, with a stand-in
tracker: when it is built, that it is only fed while read, and what the effect
draws for what the tracker reports. Not aubio's results."""

from collections.abc import Callable
from types import SimpleNamespace
from typing import ClassVar, cast

import numpy as np
import pytest

from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects import drop_pulse as drop_pulse_module
from ledfx.effects.audio import (
    SECTION_BREAKDOWN,
    SECTION_DROP,
    SECTION_OTHER,
    AudioAnalysisSource,
    SongSection,
)
from ledfx.effects.demand import READ_WITHIN_BLOCKS
from ledfx.effects.drop_pulse import DropPulse
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.test_utilities.fake_ledfx import fake_ledfx

HOP = MIC_RATE // 60


class _FakeSections:
    """Stands in for aubio.sections: counts its calls, reports a breakdown."""

    built: ClassVar[list[tuple[int, ...]]] = []

    def __init__(self, *params: int) -> None:
        _FakeSections.built.append(params)
        self.calls = 0

    def __call__(self, samples: np.ndarray, tempo: object) -> np.ndarray:
        self.calls += 1
        return np.zeros(8, dtype=np.float32)

    def get_section(self) -> int:
        return SECTION_BREAKDOWN

    def get_intensity(self) -> float:
        return 0.2

    def get_riser(self) -> float:
        return 0.6

    def get_drop_start(self) -> bool:
        return False


class _OldSections(_FakeSections):
    """An aubio-ledfx build whose tracker has no drop start."""

    get_drop_start = None  # type: ignore[assignment]


def _source(monkeypatch: pytest.MonkeyPatch) -> AudioAnalysisSource:
    source = AudioAnalysisSource.__new__(AudioAnalysisSource)
    source._ledfx = fake_ledfx({"melbanks": {}})
    source._config = AudioConfig.model_validate({})
    source.initialise_analysis()
    monkeypatch.setattr(
        source, "audio_sample", lambda raw=False: np.zeros(HOP, dtype=np.float32)
    )
    monkeypatch.setattr(source, "bpm_beat_now", lambda: False)
    return source


def _next_block(source: AudioAnalysisSource) -> None:
    """What the audio thread does between two blocks: clear the caches, then
    run the subscribed callbacks (only the section tracker's here)."""
    source.sections.cache_clear()
    source._sections_compute.cache_clear()
    source._sections_tick()


def test_without_a_section_tracker_sections_is_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(audio_module.aubio, "sections", raising=False)
    source = _source(monkeypatch)

    assert source.sections() is None
    _next_block(source)  # and the audio thread's tick does nothing
    assert source._sections is None


def test_the_tracker_is_built_on_the_first_read_and_fed_only_while_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _FakeSections.built = []
    monkeypatch.setattr(audio_module.aubio, "sections", _FakeSections, raising=False)
    source = _source(monkeypatch)

    for _ in range(5):  # nothing reads it: nothing is built or fed
        _next_block(source)
    assert _FakeSections.built == []

    got = source.sections()
    assert _FakeSections.built == [(FFT_SIZE, HOP, MIC_RATE)]
    assert got == SongSection(
        section=SECTION_BREAKDOWN, intensity=0.2, riser=0.6, drop_start=False
    )
    finder = source._sections
    assert isinstance(finder, _FakeSections) and finder.calls == 1

    _next_block(source)
    assert finder.calls == 2  # fed on the next block, still within the read window
    assert source.sections() == got and finder.calls == 2  # once per block, cached

    for _ in range(READ_WITHIN_BLOCKS + 3):
        _next_block(source)
    fed = finder.calls
    _next_block(source)
    assert finder.calls == fed  # no reader any more: not fed


def test_a_tracker_without_drop_start_reports_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(audio_module.aubio, "sections", _OldSections, raising=False)
    source = _source(monkeypatch)

    got = source.sections()
    assert got is not None and got.drop_start is False


# ---- the effect --------------------------------------------------------------


def _melbank(level: float) -> Callable[[bool, int], np.ndarray]:
    """A flat melbank at level, as Effect.melbank(filtered, size) returns it."""

    def melbank(filtered: bool, size: int) -> np.ndarray:
        return np.full(size, level)

    return melbank


class _Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        self.t += 1 / 60
        return self.t


def _effect(monkeypatch: pytest.MonkeyPatch, n: int = 64) -> SimpleNamespace:
    """The state DropPulse reads and writes, without a LedFx core."""
    monkeypatch.setattr(drop_pulse_module.time, "monotonic", _Clock())
    effect = SimpleNamespace(
        pixel_count=n,
        pixels=np.zeros((n, 3)),
        config=DropPulse.Config(),
        melbank=_melbank(0.05),
    )
    DropPulse.on_activate(cast(DropPulse, effect), n)
    return effect


def _data(
    section: SongSection | None, beat: bool = False, low: float | None = None
) -> SimpleNamespace:
    return SimpleNamespace(sections=lambda: section, bpm_beat_now=lambda: beat)


def _run(effect: SimpleNamespace, data: SimpleNamespace, blocks: int = 1) -> np.ndarray:
    for _ in range(blocks):
        DropPulse.audio_data_updated(
            cast(DropPulse, effect), cast(AudioAnalysisSource, data)
        )
        DropPulse.render(cast(DropPulse, effect))
    return effect.pixels


def test_without_sections_it_still_pulses_on_the_beat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    quiet = _run(effect, _data(None), 30).copy()
    on_beat = _run(effect, _data(None, beat=True))
    assert on_beat.max() > quiet.max() > 0  # brighter on the beat, never dark
    assert not effect.drop_look


def test_a_rising_riser_fills_in_white_from_both_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    build = SongSection(
        section=SECTION_BREAKDOWN, intensity=0.2, riser=0.9, drop_start=False
    )
    px = _run(effect, _data(build), 60)
    white = px.min(-1) > 60  # all three channels lit
    assert white[:4].all() and white[-4:].all()  # the ends
    assert not white[len(px) // 2]  # not the middle
    assert px.max() < 255  # dimmer than a drop's flash


def test_a_drop_start_flashes_white_then_turns_hot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    _run(effect, _data(SongSection(SECTION_BREAKDOWN, 0.2, 0.5, False)), 30)
    flash = _run(effect, _data(SongSection(SECTION_DROP, 0.8, 0.0, True))).copy()
    assert (flash.min(-1) > 200).all()  # the whole strip, white
    later = _run(
        effect, _data(SongSection(SECTION_DROP, 0.8, 0.0, False), beat=True), 60
    )
    assert (
        effect.drop_look and (later[:, 0] > later[:, 2]).all()
    )  # hot colours: red over blue


def test_an_unconfirmed_low_end_surge_is_cancelled_after_two_beats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    build = SongSection(SECTION_BREAKDOWN, 0.2, 0.5, False)
    _run(effect, _data(build), 90)
    effect.melbank = _melbank(0.8)  # the low end jumps
    _run(effect, _data(SongSection(SECTION_OTHER, 0.2, 0.0, False)))
    assert effect.drop_look  # the drop look starts at once
    _run(
        effect, _data(SongSection(SECTION_OTHER, 0.2, 0.0, False)), 90
    )  # no drop start, no drop section
    assert not effect.drop_look
