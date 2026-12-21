"""Drop Pulse and the section tracker it reads (AudioAnalysisSource.sections).

These check LedFx's wiring to aubio-ledfx's section tracker, with a stand-in
tracker: when it is built, that it is only fed while read, and what the effect
draws for what the tracker reports. Not aubio's results."""

from collections.abc import Callable
from types import SimpleNamespace
from typing import ClassVar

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
from ledfx.effects.flash_guard import MAX_FLASHES, FlashGuard
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.drop_pulse_helpers import (
    BREAKDOWN,
    DROP,
    RISING,
    count_hits,
    flat_melbank,
    make_data,
    make_effect,
    most_flashes,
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


def test_a_breakdown_is_calm_and_dark(monkeypatch: pytest.MonkeyPatch) -> None:
    effect = make_effect(monkeypatch)
    beats = [i % 30 == 0 for i in range(120)]
    frames = [run(effect, make_data(BREAKDOWN, beat=b)).copy() for b in beats]
    assert max(px.max() for px in frames) < 0.25 * 255  # never bright
    assert not effect.drop_look


def test_a_rising_riser_fills_in_white_from_both_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = make_effect(monkeypatch)
    rising = SongSection(SECTION_BREAKDOWN, 0.2, 0.2, False)
    low = run(effect, make_data(rising), 60).copy()
    px = run(effect, make_data(SongSection(SECTION_BREAKDOWN, 0.2, 0.9, False)), 600)
    white = px.min(-1) > 30  # all three channels lit
    assert white[:4].all() and white[-4:].all()  # the ends
    assert not white[len(px) // 2]  # not the middle
    assert px.mean() > 2 * low.mean()  # fuller and brighter as the riser climbs
    assert px.max() < 0.5 * 255  # dimmer than the drop


# ---- flash safety ------------------------------------------------------------


def _strobe(i: int, n: int) -> np.ndarray:
    return np.full((n, 3), 255.0 * (i // 4 % 2))


def _red_bar(i: int, n: int) -> np.ndarray:
    lit = np.abs(np.arange(n) - n / 2) < n / 2 * (i * 7 % 10) / 10
    return lit[:, None] * np.array([255.0, 0.0, 0.0])


def _solid_block(i: int, n: int) -> np.ndarray:
    """Just under a quarter of the strip, in the middle, eight times a second."""
    lit = np.abs(np.arange(n) - (n - 1) / 2) < n * 0.12
    return lit[:, None] * np.full(3, 255.0 * (i % 8 < 4))


def _lit_then_strobe(i: int, n: int) -> np.ndarray:
    """Dim and drifting for two seconds, as before a drop, then ten a second."""
    at = i % 180
    level = 0.16 + 0.035 * np.sin(at / 9) if at < 120 else float(at % 6 < 3)
    return np.full((n, 3), 255.0 * level)


def _corner(i: int, n: int) -> np.ndarray:
    """A solid block of a 16-wide matrix, its top left quarter; on a strip, dots."""
    at = np.arange(n)
    lit = (at % 16 < 8) & (at // 16 < 8)
    return lit[:, None] * np.full(3, 255.0 * (i % 8 < 4))


def _sweep(i: int, n: int) -> np.ndarray:
    lit = np.abs(np.arange(n) - i * n / 12 % n) < n / 6
    return lit[:, None] * np.array([0.0, 0.0, 255.0])


@pytest.mark.parametrize(
    "draw", [_strobe, _red_bar, _solid_block, _lit_then_strobe, _corner, _sweep]
)
@pytest.mark.parametrize(("n", "rows"), [(30, 1), (144, 1), (256, 16)])
def test_the_flash_guard_holds_large_flashes_to_three_a_second(
    draw: Callable[[int, int], np.ndarray], n: int, rows: int
) -> None:
    raw = [draw(i, n) for i in range(360)]
    assert most_flashes(raw, rows=rows) > 3
    guard = FlashGuard(n, rows)
    held = [guard.apply(px, i / 60, MAX_FLASHES) for i, px in enumerate(raw)]
    assert 1 <= most_flashes(held, rows=rows) <= 3


@pytest.mark.parametrize(("n", "rows"), [(1, 1), (30, 1), (150, 1), (256, 16)])
def test_the_flash_guard_lets_nothing_past_the_count(n: int, rows: int) -> None:
    """Noise at every pace and size of patch, at odd frame rates."""
    for seed in range(4):
        rng = np.random.default_rng(seed)
        fps = int(rng.choice([30, 60, 90]))
        guard = FlashGuard(n, rows)
        level = np.zeros((n, 3))
        frames = []
        for i in range(6 * fps):
            if rng.random() < 0.4:
                a, b = sorted(rng.integers(0, n + 1, 2))
                level[a:b] = rng.uniform(0, 255) * rng.uniform(0, 1, 3)
            level *= rng.choice([1.0, 0.9])
            frames.append(guard.apply(level, i / fps, MAX_FLASHES))
        assert most_flashes(frames, fps, rows) <= 3


@pytest.mark.parametrize(
    "draw", [_strobe, _red_bar, _solid_block, _lit_then_strobe, _corner, _sweep]
)
@pytest.mark.parametrize(("n", "rows"), [(30, 1), (256, 16)])
def test_the_flash_guard_holds_when_frames_go_out_unevenly(
    draw: Callable[[int, int], np.ndarray], n: int, rows: int
) -> None:
    """At a real run's intervals, with frames that reach the LEDs up to 10 ms late,
    and one in fifty never."""
    for seed in range(3):
        rng = np.random.default_rng(seed)
        at, shown, kept = uneven_times(rng, 600, late=0.01, lost=0.02)
        guard = FlashGuard(n, rows)
        held = [guard.apply(draw(int(t * 60), n), t, MAX_FLASHES) for t in at]
        assert 1 <= most_flashes(np.array(held)[kept], 60, rows, shown[kept]) <= 3


def test_flashes_are_counted_by_the_clock_as_a_frame_goes_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Not as its drawing began, which on a busy computer is a while before."""
    effect = make_effect(monkeypatch)
    counted = []

    def slow_render(now: float) -> np.ndarray:
        effect.clock.t += 0.02
        return np.zeros((effect.pixel_count, 3))

    def apply(pixels: np.ndarray, now: float, most: int) -> np.ndarray:
        counted.append(now)
        return pixels

    monkeypatch.setattr(effect.guard, "apply", apply)
    monkeypatch.setattr(effect.style, "render", slow_render)
    run(effect, make_data(RISING))
    assert counted == [pytest.approx(effect.clock.t - effect.t0)]


def test_with_none_to_spare_the_flash_guard_lets_only_light_that_stays_through() -> (
    None
):
    guard = FlashGuard(64)
    dark, bright = np.full((64, 3), 20.0), np.full((64, 3), 120.0)
    # a flash every half second: none is let through, for as long as they go on
    beats = [guard.apply(bright if i % 30 < 6 else dark, i / 60, 0) for i in range(900)]
    assert np.max(beats[60:]) < 20 + 25.5  # under a tenth: no flash
    # light that comes up and stays shows, a while later
    glow = [guard.apply(bright, 15 + i / 60, 0) for i in range(360)]
    assert glow[0].max() < 50
    np.testing.assert_allclose(glow[-1], bright)


@pytest.mark.parametrize("dark_s, back", [(1.5, True), (0.5, False)])
def test_with_none_to_spare_light_comes_back_after_a_blackout(
    dark_s: float, back: bool
) -> None:
    """A build style may go black before the drop: its light returns at once after
    a second or more of black. After less, that is the flash that is held."""
    guard = FlashGuard(64)
    lit, black = np.full((64, 3), 120.0), np.zeros((64, 3))
    for i in range(120):
        guard.apply(lit, i / 60, 0)
    for i in range(round(dark_s * 60)):
        guard.apply(black, 2 + i / 60, 0)
    shown = [guard.apply(lit, 2 + dark_s + i / 60, 0) for i in range(30)]
    if back:
        np.testing.assert_allclose(shown, [lit] * 30)
    else:
        assert np.max(shown) < 25.5


def test_the_flash_guard_leaves_slow_music_alone() -> None:
    guard = FlashGuard(64)
    for i in range(300):  # a flash every half second, fading
        px = np.full((64, 3), 255.0 * max(0.0, 1 - (i % 30) / 20))
        np.testing.assert_allclose(guard.apply(px, i / 60, MAX_FLASHES), px)


@pytest.mark.parametrize("fast_flashes", [False, True])
def test_fast_loud_music_flashes_the_strip_at_most_three_times_a_second_by_default(
    monkeypatch: pytest.MonkeyPatch, fast_flashes: bool
) -> None:
    """Every part of a song at 200 bpm, its level jumping and a kick and a snare
    several times a second: build, drop, breakdown, build, drop."""
    assert make_effect(monkeypatch).config.fast_flashes is False  # opt-in
    effect = make_effect(monkeypatch, 256, fast_flashes=fast_flashes)
    rng = np.random.default_rng(1)
    rising = SongSection(SECTION_BUILDUP, 0.6, 0.6, False)
    start = SongSection(SECTION_DROP, 0.9, 0.0, True)
    frames = []
    for section, blocks in [
        (rising, 600),
        (start, 1),
        (DROP, 480),
        (BREAKDOWN, 300),
        (rising, 600),
        (start, 1),
        (DROP, 480),
    ]:
        for i in range(blocks):
            quiet = section.section == SECTION_BREAKDOWN
            level = 0.0 if quiet else rng.choice([0.05, 0.9])
            effect.melbank = flat_melbank(level)
            beat, kick, snare = i % 18 == 0, i % 9 == 0, i % 5 == 0
            data = make_data(section, beat=beat, kick=kick, snare=snare)
            frames.append(run(effect, data).copy())
    most = most_flashes(frames)
    assert most > 3 if fast_flashes else 1 <= most <= 3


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


@pytest.mark.parametrize("seed", range(4))
def test_a_drops_kicks_all_show_however_unevenly_frames_go_out(
    monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    """The bass bar coming up again after the shockwave, or a kick, had faded was
    a second flash, and left a later kick none."""
    effect = make_effect(monkeypatch, 144)
    kicks = [0, 24, 48, 72, 96]  # 150 bpm

    def rising(i: int) -> SimpleNamespace:
        effect.melbank = flat_melbank(0.6 if i % 24 < 4 else 0.15)
        return make_data(RISING, beat=i % 24 == 0, kick=False)

    def dropped(i: int) -> SimpleNamespace:
        effect.melbank = flat_melbank(0.9 if i % 24 < 5 else 0.1)
        return make_data(DROP, beat=i in kicks, kick=i in kicks)

    play(effect, 600, rising)
    at, _, _ = uneven_times(np.random.default_rng(seed), 300)
    drawn = np.array(play(effect, 120, dropped, times=at))
    level, at = drawn.max(-1).mean(1), at[: len(drawn)]
    peaks = [level[(at >= k / 60) & (at < k / 60 + 0.1)].max() for k in kicks[1:]]
    assert min(peaks) > 0.7 * max(peaks)


@pytest.mark.parametrize("seed", range(4))
def test_later_kicks_all_show_where_the_bass_comes_after_the_kick(
    monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    """Two kicks 0.27 s apart, as in a breakbeat, whose bass takes 50 ms to come:
    a bar held full from the first, let go and up again with that bass made two
    flashes, and left the second kick none."""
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
    at, _, _ = uneven_times(np.random.default_rng(seed), 1500)
    drawn = np.array(play(effect, 720, dropped, times=at))
    level, at = drawn.max(-1).mean(1), at[: len(drawn)]
    later = [k / 60 for k in kicks if 240 <= k < 700]
    peaks = [level[(at >= k) & (at < k + 0.1)].max() for k in later]
    assert min(peaks) > 0.7 * max(peaks)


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
    build = _song(effect, (0.0, 900)).copy()  # fifteen without: a breakdown
    assert not effect.drop_look
    assert (
        build[:2].max() > 1.5 * build[len(build) // 2].max()
    )  # filling in from the ends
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
