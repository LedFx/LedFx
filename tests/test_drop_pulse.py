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
    SECTIONS_WIN,
    AudioAnalysisSource,
    SongSection,
)
from ledfx.effects.demand import READ_WITHIN_BLOCKS
from ledfx.effects.drop_pulse import DropPulse
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.test_utilities.fake_ledfx import fake_ledfx

HOP = MIC_RATE // 60


class _OldSections:
    """Stands in for aubio.sections on a build with no drop start: counts its
    calls, reports a breakdown."""

    built: ClassVar[list[tuple[int, ...]]] = []

    def __init__(self, *params: int) -> None:
        _OldSections.built.append(params)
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


class _FakeSections(_OldSections):
    """Stands in for aubio.sections, with a drop start."""

    def get_drop_start(self) -> bool:
        return False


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
    _OldSections.built = []
    monkeypatch.setattr(audio_module.aubio, "sections", _FakeSections, raising=False)
    source = _source(monkeypatch)

    for _ in range(5):  # nothing reads it: nothing is built or fed
        _next_block(source)
    assert _OldSections.built == []

    got = source.sections()
    assert _OldSections.built == [(SECTIONS_WIN, HOP, MIC_RATE)]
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


def test_the_tracker_gets_its_trained_window_not_the_analysis_fft_size(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _OldSections.built = []
    monkeypatch.setattr(audio_module.aubio, "sections", _FakeSections, raising=False)
    source = _source(monkeypatch)
    assert source._config.fft_size == FFT_SIZE == 4096

    source.sections()
    assert _OldSections.built == [(1024, HOP, MIC_RATE)] and SECTIONS_WIN == 1024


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
    section: SongSection | None,
    beat: bool = False,
    kick: bool | None = None,
    snare: bool | None = None,
) -> SimpleNamespace:
    """What DropPulse reads from AudioAnalysisSource; the drum triggers only
    when given, as on a LedFx that has them."""
    data = SimpleNamespace(sections=lambda: section, bpm_beat_now=lambda: beat)
    if kick is not None:
        data.kick_filtered_now = lambda: kick
    if snare is not None:
        data.snare_now = lambda: snare
        data.hat_now = lambda: False
    return data


def _run(effect: SimpleNamespace, data: SimpleNamespace, blocks: int = 1) -> np.ndarray:
    for _ in range(blocks):
        DropPulse.audio_data_updated(
            cast(DropPulse, effect), cast(AudioAnalysisSource, data)
        )
        DropPulse.render(cast(DropPulse, effect))
    return effect.pixels


BREAKDOWN = SongSection(SECTION_BREAKDOWN, 0.2, 0.0, False)
DROP = SongSection(SECTION_DROP, 0.8, 0.0, False)


def _dropped(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """An effect seven seconds into a drop, its bass steady."""
    effect = _effect(monkeypatch)
    _run(effect, _data(SongSection(SECTION_BREAKDOWN, 0.2, 0.5, False)), 30)
    _run(effect, _data(SongSection(SECTION_DROP, 0.8, 0.0, True)))
    _run(effect, _data(DROP, kick=False), 360)  # the bass settles at its level
    return effect


def test_without_sections_it_still_pulses_on_the_beat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    quiet = _run(effect, _data(None), 30).copy()
    on_beat = _run(effect, _data(None, beat=True))
    assert on_beat.max() > quiet.max() > 0  # brighter on the beat, never dark
    assert not effect.drop_look


def test_a_breakdown_is_calm_and_dark(monkeypatch: pytest.MonkeyPatch) -> None:
    effect = _effect(monkeypatch)
    beats = [i % 30 == 0 for i in range(120)]
    frames = [_run(effect, _data(BREAKDOWN, beat=b)).copy() for b in beats]
    assert max(px.max() for px in frames) < 0.25 * 255  # never bright
    assert not effect.drop_look


def test_a_rising_riser_fills_in_white_from_both_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    rising = SongSection(SECTION_BREAKDOWN, 0.2, 0.2, False)
    low = _run(effect, _data(rising), 60).copy()
    px = _run(effect, _data(SongSection(SECTION_BREAKDOWN, 0.2, 0.9, False)), 600)
    white = px.min(-1) > 30  # all three channels lit
    assert white[:4].all() and white[-4:].all()  # the ends
    assert not white[len(px) // 2]  # not the middle
    assert px.mean() > 2 * low.mean()  # fuller and brighter as the riser climbs
    assert px.max() < 0.5 * 255  # dimmer than the drop


def test_a_drop_start_hits_with_a_white_shockwave_that_lasts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    _run(effect, _data(SongSection(SECTION_BREAKDOWN, 0.2, 0.5, False)), 30)
    hit = _run(effect, _data(SongSection(SECTION_DROP, 0.8, 0.0, True))).copy()
    assert (hit.min(-1) > 200).all()  # the whole strip, white
    mid_hit = _run(effect, _data(DROP), 8).copy()  # about 0.15 s on
    assert mid_hit.min(-1).mean() > 40  # still a white hit, not one frame
    later = _run(effect, _data(DROP, beat=True), 30)  # 0.65 s on: over
    assert effect.drop_look and (later[:, 0] >= later[:, 2]).all()  # hot: red over blue
    assert later.min(-1).max() < 40  # no white left


def test_in_the_drop_each_kick_sends_a_ring_out_from_a_dark_strip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _dropped(monkeypatch)
    n = effect.pixel_count
    dark = effect.pixels.copy()
    assert dark.max() < 20  # dark between kicks
    on_kick = _run(effect, _data(DROP, kick=True)).copy()
    # bright at once, from the middle
    assert on_kick.max() > 0.4 * 255 and on_kick[n // 2].max() > 0.4 * 255
    # once the kick's flash has faded (KICK_S), its ring is still running out
    near = _run(effect, _data(DROP, kick=False), 19).max(-1)
    far = _run(effect, _data(DROP, kick=False), 4).max(-1)
    middle = (n - 1) / 2
    out_near, out_far = (abs(x[: n // 2].argmax() - middle) for x in (near, far))
    assert out_far > out_near  # moving out
    gone = _run(effect, _data(DROP, kick=False), 20)
    assert gone.max() < 20  # dark again before the next kick


def test_snares_sparkle_white_in_the_drop(monkeypatch: pytest.MonkeyPatch) -> None:
    effect = _dropped(monkeypatch)
    px = _run(effect, _data(DROP, kick=False, snare=True))
    assert (px.min(-1) > 200).sum() >= 1  # a few white LEDs
    assert (px.min(-1) > 200).sum() < effect.pixel_count // 4  # a sparkle, not a flash


def _song(effect: SimpleNamespace, *parts: tuple[float, int]) -> np.ndarray:
    """Plays (bass level, frames) parts, every melbank band at that level, no
    section tracker; the last frame drawn."""
    px = effect.pixels
    for level, frames in parts:
        effect.melbank = _melbank(level)
        px = _run(effect, _data(None), frames)
    return px


def test_the_bass_coming_back_after_a_breakdown_is_the_drop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    _song(effect, (0.5, 180))  # three seconds with bass
    assert not effect.drop_look
    build = _song(effect, (0.02, 900)).copy()  # fifteen without: a breakdown
    assert not effect.drop_look
    assert (
        build[:2].max() > 1.5 * build[len(build) // 2].max()
    )  # filling in from the ends
    hit = _song(effect, (0.5, 5)).copy()  # the bass is back
    assert effect.drop_look and hit.min(-1).mean() > 100  # the shockwave
    _song(effect, (0.5, 120))
    assert effect.drop_look  # it stays: confirmed
    _song(effect, (0.02, 300))
    assert not effect.drop_look  # the bass has gone again


def test_bass_after_a_while_of_music_without_it_is_a_drop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    _song(effect, (0.0, 60))  # silence: no music yet

    def no_bass(filtered: bool, size: int) -> np.ndarray:
        return np.r_[np.zeros(4), np.full(size - 4, 0.1)]

    effect.melbank = no_bass
    _run(effect, _data(None), 300)  # five seconds of music with no bass
    assert not effect.drop_look
    hit = _song(effect, (0.5, 3)).copy()
    assert effect.drop_look and hit.min(-1).mean() > 100  # the shockwave


def test_bass_from_the_start_is_no_drop(monkeypatch: pytest.MonkeyPatch) -> None:
    effect = _effect(monkeypatch)
    _song(effect, (0.0, 60), (0.5, 300))
    assert not effect.drop_look


def test_a_bass_hit_that_does_not_stay_is_no_drop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _effect(monkeypatch)
    _song(effect, (0.5, 180), (0.02, 300), (0.5, 5))
    assert effect.drop_look  # the drop look starts at once
    _song(effect, (0.02, 90))  # but the bass does not stay
    assert not effect.drop_look
