"""Drop Pulse and the section tracker it reads (AudioAnalysisSource.sections).

These check LedFx's wiring to aubio-ledfx's section tracker, with a stand-in
tracker: when it is built, that it is only fed while read, and what the effect
draws for what the tracker reports. Not aubio's results."""

import timeit
from collections.abc import Callable
from types import SimpleNamespace
from typing import ClassVar, cast

import numpy as np
import pytest

from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import (
    SECTION_BREAKDOWN,
    SECTION_BUILDUP,
    SECTION_DROP,
    SECTION_OTHER,
    SECTIONS_WIN,
    AudioAnalysisSource,
    SongSection,
)
from ledfx.effects.demand import READ_WITHIN_BLOCKS
from ledfx.effects.drop_pulse import DropPulse
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.drop_pulse_helpers import (
    BREAKDOWN,
    DROP,
    RISING,
    Clock,
    count_hits,
    flat_melbank,
    make_data,
    make_effect,
    no_bass,
    play,
    run,
    uneven_times,
)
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


def test_block_time_is_the_engine_clock_when_the_block_came(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The clock Effect.now reads, taken once a block: every effect reading it
    for this block gets the same time."""
    clock = Clock()
    monkeypatch.setattr(timeit, "default_timer", clock)
    source = AudioAnalysisSource.__new__(AudioAnalysisSource)
    source._ledfx = fake_ledfx({"melbanks": {}})
    source._config = AudioConfig.model_validate({})
    source.initialise_analysis()
    came = source.block_time()
    clock.t += 0.01
    assert source.block_time() == came == 100.0
    source._invalidate_caches()  # the next block
    assert source.block_time() == clock.t


def test_sections_is_read_once_a_block_and_anew_in_the_next(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every reader of one block gets the tracker's one reading of it; the audio
    thread's cache clearing between blocks has the next read feed it again."""
    monkeypatch.setattr(audio_module.aubio, "sections", _FakeSections, raising=False)
    source = AudioAnalysisSource.__new__(AudioAnalysisSource)
    source._ledfx = fake_ledfx({"melbanks": {}})
    source._config = AudioConfig.model_validate({})
    source.initialise_analysis()
    monkeypatch.setattr(
        source, "audio_sample", lambda raw=False: np.zeros(HOP, dtype=np.float32)
    )

    first = source.sections()
    assert source.sections() is first
    tracker = cast(_FakeSections, source._sections)
    assert tracker.calls == 1
    source._invalidate_caches()  # the next block
    assert source.sections() is not first
    assert tracker.calls == 2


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


def test_blocks_longer_than_the_trackers_window_give_no_sections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """At an audio sample_rate of 20 a block is 1500 samples, more than the 1024
    aubio's tracker takes: no tracker, and None, so Drop Pulse goes by the bass."""
    _OldSections.built = []
    monkeypatch.setattr(audio_module.aubio, "sections", _FakeSections, raising=False)
    source = _source(monkeypatch)
    source._config = AudioConfig.model_validate({"sample_rate": 20})

    assert source.sections() is None
    _next_block(source)
    assert source.sections() is None
    assert _OldSections.built == [] and source._sections is None


def test_a_tracker_without_drop_start_reports_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(audio_module.aubio, "sections", _OldSections, raising=False)
    source = _source(monkeypatch)

    got = source.sections()
    assert got is not None and got.drop_start is False


# ---- the effect --------------------------------------------------------------


def _dropped(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """An effect seven seconds into a drop, its bass steady."""
    effect = make_effect(monkeypatch)
    run(effect, make_data(SongSection(SECTION_BREAKDOWN, 0.2, 0.5, False)), 180)
    run(effect, make_data(SongSection(SECTION_DROP, 0.8, 0.0, True)))
    run(effect, make_data(DROP, kick=False), 360)  # the bass settles at its level
    return effect


def test_without_sections_it_still_pulses_on_the_beat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = make_effect(monkeypatch)
    quiet = run(effect, make_data(None), 30).copy()
    on_beat = run(effect, make_data(None, beat=True))
    assert on_beat.max() > quiet.max() > 0  # brighter on the beat, never dark
    assert not effect.drop_look


# ---- the drop -----------------------------------------------------------------


def test_a_drop_start_hits_with_a_white_shockwave_that_lasts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = make_effect(monkeypatch)
    run(effect, make_data(SongSection(SECTION_BREAKDOWN, 0.2, 0.5, False)), 180)
    hit = run(effect, make_data(SongSection(SECTION_DROP, 0.8, 0.0, True))).copy()
    assert (hit.min(-1) > 200).all()  # the whole strip, white
    mid_hit = run(effect, make_data(DROP), 8).copy()  # about 0.15 s on
    assert mid_hit.min(-1).mean() > 40  # still a white hit, not one frame
    later = run(effect, make_data(DROP, beat=True), 30)  # 0.65 s on: over
    assert effect.drop_look and (later[:, 0] >= later[:, 2]).all()  # hot: red over blue
    assert later.min(-1).max() < 40  # no white left


def test_in_the_drop_each_kick_sends_a_ring_out_from_a_dark_strip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _dropped(monkeypatch)
    n = effect.pixel_count
    dark = effect.pixels.copy()
    assert dark.max() < 20  # dark between kicks
    on_kick = run(effect, make_data(DROP, kick=True)).copy()
    # bright at once, from the middle
    assert on_kick.max() > 0.4 * 255 and on_kick[n // 2].max() > 0.4 * 255
    # once the kick's flash has faded (KICK_S), its ring is still running out
    near = run(effect, make_data(DROP, kick=False), 19).max(-1)
    far = run(effect, make_data(DROP, kick=False), 4).max(-1)
    middle = (n - 1) / 2
    out_near, out_far = (abs(x[: n // 2].argmax() - middle) for x in (near, far))
    assert out_far > out_near  # moving out
    gone = run(effect, make_data(DROP, kick=False), 20)
    assert gone.max() < 20  # dark again before the next kick


def test_a_drops_kicks_all_show_however_unevenly_frames_go_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each kick lights the strip up as much as the others."""
    effect = make_effect(monkeypatch, 144)
    kicks = [0, 24, 48, 72, 96]  # 150 bpm

    def rising(i: int) -> SimpleNamespace:
        effect.melbank = flat_melbank(0.6 if i % 24 < 4 else 0.15)
        return make_data(RISING, beat=i % 24 == 0, kick=False)

    def dropped(i: int) -> SimpleNamespace:
        effect.melbank = flat_melbank(0.9 if i % 24 < 5 else 0.1)
        return make_data(DROP, beat=i in kicks, kick=i in kicks)

    play(effect, 600, rising)
    at, _, _ = uneven_times(np.random.default_rng(0), 300)
    drawn = np.array(play(effect, 120, dropped, times=at))
    level, at = drawn.max(-1).mean(1), at[: len(drawn)]
    peaks = [level[(at >= k / 60) & (at < k / 60 + 0.1)].max() for k in kicks[1:]]
    assert min(peaks) > 0.7 * max(peaks)


def test_later_kicks_all_show_where_the_bass_comes_after_the_kick(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two kicks 0.27 s apart, as in a breakbeat, whose bass takes 50 ms to come."""
    effect = make_effect(monkeypatch, 144)
    kicks = [k for bar in range(30, 720, 72) for k in (bar, bar + 16)]
    bass = [0.1, 0.3, 0.6, 0.9, 0.9, 0.9, 0.7, 0.5, 0.4, 0.3, 0.2, 0.1]

    def rising(i: int) -> SimpleNamespace:
        effect.melbank = flat_melbank(0.6 if i % 24 < 4 else 0.15)
        return make_data(RISING, beat=i % 24 == 0, kick=False)

    def dropped(i: int) -> SimpleNamespace:
        since = min((i - k for k in kicks if i >= k), default=len(bass))
        level = bass[since] if since < len(bass) else 0.02
        effect.melbank = flat_melbank(0.9 if i < 5 else level)
        section = DROP if i else SongSection(SECTION_DROP, 0.9, 0.0, True)
        return make_data(section, beat=i in kicks, kick=i in kicks or i == 0)

    play(effect, 600, rising)
    at, _, _ = uneven_times(np.random.default_rng(0), 1500)
    drawn = np.array(play(effect, 720, dropped, times=at))
    level, at = drawn.max(-1).mean(1), at[: len(drawn)]
    later = [k / 60 for k in kicks if 240 <= k < 700]
    peaks = [level[(at >= k) & (at < k + 0.1)].max() for k in later]
    assert min(peaks) > 0.7 * max(peaks)


def _build_then_drop(
    effect: SimpleNamespace, kicks: range
) -> Callable[[int], SimpleNamespace]:
    """Ten seconds of a build with a beat, then a drop at block 600 with kicks."""

    def heard(i: int) -> SimpleNamespace:
        if i < 600:
            effect.melbank = flat_melbank(0.6 if i % 24 < 4 else 0.15)
            return make_data(RISING, beat=i % 24 == 0, kick=False)
        on = i < 605 or any(0 <= i - k < 5 for k in kicks)
        effect.melbank = flat_melbank(0.9 if on else 0.1)
        section = SongSection(SECTION_DROP, 0.9, 0.0, True) if i == 600 else DROP
        return make_data(section, beat=i in kicks, kick=i in kicks, snare=i % 12 == 6)

    return heard


def test_the_same_music_looks_alike_at_30_60_and_120_frames_a_second(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It moves by the time between frames, not by the frame: at the same times,
    the strip is as bright, and the kicks come at the same moments as bright."""
    kicks = range(630, 900, 24)
    drawn = {}
    for fps in (30, 60, 120):
        effect = make_effect(monkeypatch, 144)
        frames = np.array(play(effect, 900, _build_then_drop(effect, kicks), fps))
        drawn[fps] = frames[:: fps // 30][:450]  # every 1/30 s
    at = np.arange(450) / 30
    build, drop = at < 10, at >= 10
    level = {fps: x.max(-1).mean(1) for fps, x in drawn.items()}
    for fps in (60, 120):
        # the drop is drawn from the time alone: the same
        np.testing.assert_array_equal(drawn[fps][drop], drawn[30][drop])
        # the bars follow each audio block's level, which other frame rates catch
        # at other moments: for a frame or two at a beat, up to a tenth. Smoothed
        # by the frame, not by the time, they were 1.3 and 1.8 apart on average
        apart = np.abs(level[fps] - level[30])[build]
        assert apart.max() < 0.1 * 255 and apart.mean() < 1.0
    for k in kicks:
        after = (at >= k / 60) & (at < k / 60 + 0.1)
        peaks = [
            (at[after][np.argmax(x[after])], x[after].max()) for x in level.values()
        ]
        assert len(set(peaks)) == 1  # the same moment, as bright


def test_frames_the_engine_draws_move_by_its_frame_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real Drop Pulse, its frames drawn by Effect._render, which sets
    Effect.now from timeit.default_timer, and its blocks timed by
    AudioAnalysisSource.block_time on that clock: at 30 and 120 frames a second
    it draws what the stand-in draws at the same times."""
    kicks = range(630, 900, 24)
    drawn = {}
    for fps in (30, 120):
        clock = Clock()  # as the stand-in's, so that the sums come out the same
        monkeypatch.setattr(timeit, "default_timer", clock)
        effect = DropPulse(fake_ledfx(), DropPulse.Config())
        effect.pixels = np.zeros((144, 3))
        effect.on_activate(144)
        effect._active = True
        heard = _build_then_drop(cast(SimpleNamespace, effect), kicks)
        frames: list[np.ndarray] = []
        start, at = clock.t, np.arange(900 * fps // 60 + 1) / fps
        for i in range(900):
            clock.t = start + i / 60
            data = heard(i)
            data.block_time = timeit.default_timer
            effect.audio_data_updated(cast(AudioAnalysisSource, data))
            for f in at[(at >= i / 60) & (at < (i + 1) / 60)]:
                clock.t = start + f
                effect._render()
                frames.append(effect.pixels.copy())
        effect._active = False
        drawn[fps] = np.array(frames)[:: fps // 30][:450]  # every 1/30 s
        stand_in = make_effect(monkeypatch, 144)
        same = play(stand_in, 900, _build_then_drop(stand_in, kicks), fps)
        np.testing.assert_array_equal(frames, same[: len(frames)])
    drop = np.arange(450) / 30 >= 10
    np.testing.assert_array_equal(drawn[120][drop], drawn[30][drop])


@pytest.mark.parametrize("n", [2, 4])
def test_the_bass_bar_shows_in_the_middle_of_a_light_of_few_leds(
    monkeypatch: pytest.MonkeyPatch, n: int
) -> None:
    """In the drop, a surge of bass lights the middle of a light of 2 or 4 LEDs as
    it lights a long strip's middle."""
    middles = []
    for leds in (n, 64):
        effect = make_effect(monkeypatch, leds)
        effect.melbank = flat_melbank(0.3)
        run(effect, make_data(BREAKDOWN), 180)
        run(effect, make_data(SongSection(SECTION_DROP, 0.8, 0.0, True)))
        run(effect, make_data(DROP, kick=False), 360)
        effect.melbank = flat_melbank(0.9)  # the bass surges, with no kick
        px = run(effect, make_data(DROP, kick=False), 3)
        assert effect.drop_look and effect.bass > 0.5
        middles.append(px[(leds - 1) // 2 : leds // 2 + 1].max(-1).min())
    assert middles[0] > 0.8 * middles[1] > 0


# ---- the settings -------------------------------------------------------------


def test_riser_floor_is_where_the_riser_starts_to_show(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    builds = []
    for floor in (0.05, 0.9):
        effect = make_effect(monkeypatch, riser_floor=floor)
        run(effect, make_data(RISING), 240)  # four seconds of a riser at 0.7
        builds.append(effect.build)
    # over the floor the riser takes the build up; under it only the time does
    assert builds[0] > 0.4
    assert 0 < builds[1] < 0.25


@pytest.mark.parametrize(("surge", "is_drop"), [(4.0, True), (20.0, False)])
def test_surge_is_how_far_the_bass_must_jump_to_start_a_drop(
    monkeypatch: pytest.MonkeyPatch, surge: float, is_drop: bool
) -> None:
    effect = make_effect(monkeypatch, surge=surge)
    for level, blocks in [(0.5, 300), (0.0, 150)]:
        effect.melbank = flat_melbank(level)
        run(effect, make_data(RISING), blocks)
    effect.melbank = flat_melbank(0.8)
    assert count_hits(effect, make_data(RISING), 6) == is_drop


@pytest.mark.parametrize(("hit_s", "white_at_0_3_s"), [(0.1, False), (1.0, True)])
def test_drop_hit_s_is_how_long_the_shockwave_lasts(
    monkeypatch: pytest.MonkeyPatch, hit_s: float, white_at_0_3_s: bool
) -> None:
    effect = make_effect(monkeypatch, drop_hit_s=hit_s)
    run(effect, make_data(BREAKDOWN), 180)
    hit = run(effect, make_data(SongSection(SECTION_DROP, 0.8, 0.0, True))).copy()
    assert (hit.min(-1) > 200).all()
    later = run(effect, make_data(DROP, kick=False), 18)  # 0.3 s on
    assert (later.min(-1).mean() > 40) == white_at_0_3_s


def test_snares_sparkle_white_in_the_drop(monkeypatch: pytest.MonkeyPatch) -> None:
    effect = _dropped(monkeypatch)
    px = run(effect, make_data(DROP, kick=False, snare=True))
    assert (px.min(-1) > 200).sum() >= 1  # a few white LEDs
    assert (px.min(-1) > 200).sum() < effect.pixel_count // 4  # a sparkle, not a flash


def _song(effect: SimpleNamespace, *parts: tuple[float, int]) -> np.ndarray:
    """Plays (bass level, frames) parts, every melbank band at that level, no
    section tracker; the last frame drawn."""
    px = effect.pixels
    for level, frames in parts:
        effect.melbank = flat_melbank(level)
        px = run(effect, make_data(None), frames)
    return px


def test_the_bass_coming_back_after_a_breakdown_is_the_drop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = make_effect(monkeypatch)
    _song(effect, (0.5, 180))  # three seconds with bass
    assert not effect.drop_look
    _song(effect, (0.0, 900))  # fifteen without: a breakdown
    assert not effect.drop_look
    assert effect.build > 0.5  # and the build climbs
    hit = _song(effect, (0.5, 5)).copy()  # the bass is back
    assert effect.drop_look and hit.min(-1).mean() > 100  # the shockwave
    _song(effect, (0.5, 120))
    assert effect.drop_look  # it goes on
    _song(effect, (0.02, 300))
    assert not effect.drop_look  # the bass has gone again


def test_bass_after_a_while_of_music_without_it_is_a_drop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = make_effect(monkeypatch)
    _song(effect, (0.0, 60))  # silence: no music yet
    effect.melbank = no_bass
    run(effect, make_data(None), 600)  # ten seconds of music with no bass
    assert not effect.drop_look
    hit = _song(effect, (0.5, 3)).copy()
    assert effect.drop_look and hit.min(-1).mean() > 100  # the shockwave


def test_the_first_bass_of_a_song_after_a_short_intro_is_no_drop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A noisy line before the music, or a few seconds of intro."""
    effect = make_effect(monkeypatch)
    effect.melbank = no_bass
    run(effect, make_data(BREAKDOWN), 180)
    effect.melbank = flat_melbank(0.5)
    run(effect, make_data(BREAKDOWN), 30)
    assert not effect.drop_look


@pytest.mark.parametrize(("section", "is_drop"), [(RISING, True), (BREAKDOWN, False)])
def test_a_short_gap_in_the_bass_is_a_drop_only_after_a_riser(
    monkeypatch: pytest.MonkeyPatch, section: SongSection, is_drop: bool
) -> None:
    effect = make_effect(monkeypatch)
    for level, blocks in [(0.5, 300), (0.0, 150)]:
        effect.melbank = flat_melbank(level)
        run(effect, make_data(section), blocks)
    effect.melbank = flat_melbank(0.8)
    assert count_hits(effect, make_data(section), 6) == is_drop


def test_bass_from_the_start_is_no_drop(monkeypatch: pytest.MonkeyPatch) -> None:
    effect = make_effect(monkeypatch)
    _song(effect, (0.0, 60), (0.5, 300))
    assert not effect.drop_look


def test_a_soft_thump_in_a_breakdown_is_no_drop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = make_effect(monkeypatch)
    _song(effect, (0.5, 180), (0.0, 420), (0.15, 5), (0.0, 120))
    assert not effect.drop_look
    _song(effect, (0.5, 5))
    assert effect.drop_look


def test_silence_after_a_faint_drop_ends_the_drop_look(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bass reference sinks under MIN_BASS before the silence has lasted
    STARVED_S: the silence still ends the drop, though the tracker says DROP."""
    effect = make_effect(monkeypatch)
    effect.melbank = flat_melbank(0.021)  # just over MIN_BASS
    run(effect, make_data(BREAKDOWN), 180)
    run(effect, make_data(SongSection(SECTION_DROP, 0.8, 0.0, True)))
    drop = make_data(DROP, kick=False)
    run(effect, drop, 60 * 60)  # a minute: the reference settles at the bass
    assert effect.drop_look
    effect.melbank = flat_melbank(0.0)
    run(effect, drop, 60 * 6)
    assert not effect.drop_look


def test_one_drop_hits_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """The bass comes back in kicks with gaps, and the tracker calls the drop a
    second late: one shockwave."""
    effect = make_effect(monkeypatch)
    build = make_data(RISING)
    effect.melbank = flat_melbank(0.5)
    run(effect, make_data(DROP), 180)
    effect.melbank = flat_melbank(0.02)
    run(effect, build, 600)
    hits = 0
    for kick in range(16):  # eight seconds of kicks
        effect.melbank = flat_melbank(0.5)
        hits += count_hits(effect, build if kick < 2 else make_data(DROP), 6)
        effect.melbank = flat_melbank(0.02)
        hits += count_hits(effect, build, 23)
        if kick == 2:
            hits += count_hits(
                effect, make_data(SongSection(SECTION_DROP, 0.8, 0.0, True)), 1
            )
    assert hits == 1


def test_a_breakdown_the_tracker_hears_ends_the_drop_look_so_the_next_drop_hits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = _dropped(monkeypatch)
    assert effect.drop_look
    run(effect, make_data(BREAKDOWN), 60 * 5)  # its bass goes on
    assert not effect.drop_look
    run(effect, make_data(BREAKDOWN), 60 * 5)
    assert effect.build > 0.2  # so the next build shows
    assert (
        count_hits(effect, make_data(SongSection(SECTION_DROP, 0.8, 0.0, True)), 1) == 1
    )


@pytest.mark.parametrize(("back_at", "is_drop"), [(0.33, False), (0.8, True)])
def test_a_tracker_that_hears_no_breakdown_only_raises_the_bar(
    monkeypatch: pytest.MonkeyPatch, back_at: float, is_drop: bool
) -> None:
    effect = make_effect(monkeypatch)
    other = make_data(SongSection(SECTION_OTHER, 0.5, 0.0, False))
    for level, blocks in [(0.5, 180), (0.02, 420), (back_at, 10)]:
        effect.melbank = flat_melbank(level)
        run(effect, other, blocks)
    assert effect.drop_look == is_drop


def test_the_tracker_turning_to_drop_is_a_drop(monkeypatch: pytest.MonkeyPatch) -> None:
    effect = make_effect(monkeypatch)
    run(effect, make_data(BREAKDOWN), 180)
    assert count_hits(effect, make_data(DROP), 60) == 1


def test_starting_in_the_middle_of_a_drop_shows_it_without_a_hit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = make_effect(monkeypatch)
    effect.melbank = flat_melbank(0.5)
    run(effect, make_data(SongSection(SECTION_OTHER, 0.5, 0.0, False)), 90)
    assert (
        count_hits(effect, make_data(SongSection(SECTION_DROP, 0.8, 0.0, True)), 1) == 0
    )
    assert effect.drop_look


def test_a_drop_after_a_breakdown_only_the_riser_showed_still_hits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Started in a drop; the tracker says other, not breakdown, before the next."""
    effect = make_effect(monkeypatch)
    effect.melbank = flat_melbank(0.5)
    run(effect, make_data(DROP), 600)
    assert effect.drop_look
    run(effect, make_data(SongSection(SECTION_BUILDUP, 0.5, 0.5, False)), 180)
    run(effect, make_data(SongSection(SECTION_OTHER, 0.5, 0.5, False)), 90)
    assert (
        count_hits(effect, make_data(SongSection(SECTION_DROP, 0.8, 0.0, True)), 1) == 1
    )
