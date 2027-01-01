"""What moves with the beat stops soon after the music has, and follows it again when
it is back."""

import copy
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from itertools import pairwise
from typing import cast

import aubio
import numpy as np
import pytest

from ledfx.color import LEDFX_GRADIENT_IDS, LEDFX_GRADIENTS
from ledfx.configuration.models import AudioConfig
from ledfx.effect_builder.description import read_description
from ledfx.effect_builder.frame import Floats, Grid
from ledfx.effect_builder.listen import Listener
from ledfx.effect_builder.program import Memory, compile_program
from ledfx.effect_builder.recipes import RECIPES
from ledfx.effects.audio import AudioAnalysisSource, AudioInputSource
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from ledfx.effects.strobe import Strobe
from tests.test_utilities.audio_core import HOP, keep_config
from tests.test_utilities.fake_ledfx import fake_ledfx

FPS = MIC_RATE // HOP
BEAT_S = 0.5
MUSIC_S = 8
HOLD_S = AudioConfig().beat_hold_s
EACH_WAY = pytest.mark.parametrize("follows", ["beats", "phase"])


@dataclass
class Song:
    """A source that hears a click on each beat, or silence, as its clock goes on."""

    source: AudioAnalysisSource
    clock: list[float]
    bars: list[float] = field(default_factory=list)
    beats: list[bool] = field(default_factory=list)

    def _blocks(self, sound: Floats) -> Iterator[None]:
        for start in range(0, len(sound), HOP):
            self.clock[0] += 1 / FPS
            self.source._audio_sample_callback(
                sound[start : start + HOP], HOP, None, None
            )
            self.bars.append(self.source.bar_oscillator())
            self.beats.append(self.source.bpm_beat_now())
            yield

    def play(self, seconds: float = MUSIC_S) -> Iterator[None]:
        times = np.arange(int(BEAT_S * MIC_RATE)) / MIC_RATE
        click = 0.8 * np.sin(2 * np.pi * 1000 * times) * np.exp(-60 * times)
        beats = round(seconds / BEAT_S)
        return self._blocks(np.tile(click.astype(np.float32), beats))

    def silence(self, seconds: float) -> Iterator[None]:
        return self._blocks(np.zeros(round(seconds * FPS) * HOP, np.float32))


@pytest.fixture
def song_of(monkeypatch: pytest.MonkeyPatch) -> Callable[[str], Song]:
    """A song with this beat_oscillator_source, on a source that opens no device."""

    def make(follows: str) -> Song:
        clock = [1000.0]
        monkeypatch.setattr("timeit.default_timer", lambda: clock[0])
        monkeypatch.setattr(
            AudioInputSource,
            "_volume_filter",
            copy.deepcopy(AudioInputSource._volume_filter),
        )
        monkeypatch.setattr(AudioInputSource, "update_config", keep_config)
        monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
        core = fake_ledfx({})
        source = AudioAnalysisSource(
            core, {"beat_oscillator_source": follows}, core.audio_service
        )
        # What _activate_inner sets up for a stream.
        source.delay_queue = None
        source.pre_emphasis = None
        source._phase_vocoder = aubio.pvoc(FFT_SIZE, HOP)
        source._frequency_domain_null = aubio.cvec(FFT_SIZE)
        return Song(source, clock)

    return make


def _hear(sound: Iterator[None]) -> None:
    for _ in sound:
        pass


def _beats_moved(bars: list[float]) -> list[float]:
    """How far each block moved the oscillator, in beats: less than 0 is back."""
    return [(after - before + 2) % 4 - 2 for before, after in pairwise(bars)]


@EACH_WAY
def test_it_rests_at_the_end_of_a_beat(
    song_of: Callable[[str], Song], follows: str
) -> None:
    song = song_of(follows)
    _hear(song.play())
    _hear(song.silence(HOLD_S + 1))
    at_rest = song.bars[-1]
    assert at_rest % 1 == pytest.approx(0.999)

    _hear(song.silence(3))
    assert set(song.bars[-3 * FPS :]) == {at_rest}


@EACH_WAY
def test_it_goes_on_with_the_next_beat(
    song_of: Callable[[str], Song], follows: str
) -> None:
    song = song_of(follows)
    _hear(song.play())
    _hear(song.silence(HOLD_S + 3))
    before = len(song.bars) - 1
    _hear(song.play())

    # Less than one beat at a time, and then one with each of the music's.
    moved = _beats_moved(song.bars[before:])
    assert -0.5 <= min(moved) and max(moved) < 1
    assert sum(moved[-4 * FPS :]) == pytest.approx(4 / BEAT_S, abs=0.3)


@EACH_WAY
@pytest.mark.parametrize("break_s", [0.5, HOLD_S - 0.5])
def test_a_short_break_keeps_the_beat(
    song_of: Callable[[str], Song], follows: str, break_s: float
) -> None:
    song = song_of(follows)
    _hear(song.play())
    before = len(song.bars) - 1
    _hear(song.silence(break_s))
    _hear(song.play(2))

    moved = _beats_moved(song.bars[before:])
    assert -0.5 <= min(moved) and max(moved) < 0.5
    assert sum(moved) == pytest.approx((break_s + 2) / BEAT_S, abs=0.3)


class _PhaseThatRests:
    """aubio's beat tracker, but its phase is 0 once silence has lasted this long."""

    def __init__(self, tempo: aubio.tempo, after_s: float) -> None:
        self._tempo = tempo
        self._rests_after = after_s * FPS
        self._silent_blocks = 0

    def __getattr__(self, name: str) -> object:
        return getattr(self._tempo, name)

    def __call__(self, sound: Floats) -> object:
        self._silent_blocks = 0 if sound.any() else self._silent_blocks + 1
        return self._tempo(sound)

    def _rests(self) -> bool:
        return self._silent_blocks > self._rests_after

    def get_phase(self) -> float:
        return 0.0 if self._rests() else self._tempo.get_phase()

    def get_pulse(self) -> float:
        return 0.0 if self._rests() else self._tempo.get_pulse()


@pytest.mark.parametrize("phase_rests_after_s", [None, 0, 2])
@pytest.mark.parametrize(
    ("hold_s", "break_s"), [(2, 0.8), (10, 0.8), (10, 3), (10, 6), (10, 8)]
)
def test_the_bar_goes_on_after_a_break_in_which_the_phase_rests(
    song_of: Callable[[str], Song],
    hold_s: float,
    break_s: float,
    phase_rests_after_s: float | None,
) -> None:
    song = song_of("phase")
    song.source.update_config(
        {"beat_oscillator_source": "phase", "beat_hold_s": hold_s}
    )
    if phase_rests_after_s is not None:
        tracker = _PhaseThatRests(song.source._tempo, phase_rests_after_s)
        song.source._tempo = cast(aubio.tempo, tracker)
    _hear(song.play())
    before = len(song.bars) - 1
    _hear(song.silence(break_s))
    _hear(song.play(2))

    moved = _beats_moved(song.bars[before:])
    assert -0.5 <= min(moved) and max(moved) < 0.5
    assert sum(moved) == pytest.approx((break_s + 2) / BEAT_S, abs=0.3)


@EACH_WAY
@pytest.mark.parametrize("hold_s", [0.5, 4.0])
def test_a_new_time_to_hold_the_beat_counts_at_once(
    song_of: Callable[[str], Song], follows: str, hold_s: float
) -> None:
    song = song_of(follows)
    _hear(song.play())
    tracker = song.source._tempo
    song.source.update_config(
        {"beat_oscillator_source": follows, "beat_hold_s": hold_s}
    )
    assert song.source._tempo is tracker

    # The last click is over before its beat is.
    before = len(song.beats)
    _hear(song.silence(hold_s - BEAT_S))
    assert song.source.has_beat()
    _hear(song.silence(BEAT_S))
    assert not song.source.has_beat()
    assert sum(song.beats[before:]) == pytest.approx(hold_s / BEAT_S, abs=1)


@EACH_WAY
@pytest.mark.parametrize("hold_s", [0.5, 2, 10])
@pytest.mark.parametrize("tempo_method", ["default", "beatnn"])
def test_each_beat_is_told_once_for_as_long_as_it_is_kept(
    song_of: Callable[[str], Song], follows: str, hold_s: float, tempo_method: str
) -> None:
    song = song_of(follows)
    song.source.update_config(
        {
            "beat_oscillator_source": follows,
            "beat_hold_s": hold_s,
            "tempo_method": tempo_method,
        }
    )
    _hear(song.play())
    start = len(song.beats)
    _hear(song.silence(hold_s + 3))

    beats = np.flatnonzero(song.beats)
    kept = beats[beats >= start - BEAT_S * FPS]
    assert np.diff(kept) == pytest.approx(BEAT_S * FPS, abs=3)
    end = start + hold_s * FPS
    assert end - (BEAT_S * FPS + 3) <= kept[-1] <= end


@pytest.mark.parametrize("tempo_method", ["default", "beatnn"])
def test_after_silence_the_tracker_finds_what_a_new_one_finds(
    song_of: Callable[[str], Song], tempo_method: str
) -> None:
    settings = {
        "tempo_method": tempo_method,
        "tempo_range": "fast",
        "beat_advance_ms": 40,
        "beat_hold_s": 1,
    }

    def found(song: Song) -> list[tuple[float, ...]]:
        tempo = song.source._tempo
        return [
            (tempo.is_beat(), tempo.get_last(), tempo.get_bpm(), tempo.get_phase())
            for _ in song.play()
        ]

    used, new = song_of("beats"), song_of("beats")
    for song in used, new:
        song.source.update_config(settings)
    _hear(used.play(5))
    _hear(used.silence(3))

    again = found(used)
    assert again == found(new)
    assert again[-1][2] > 0


@EACH_WAY
def test_the_shortest_time_is_longer_than_the_gap_between_two_beats(
    song_of: Callable[[str], Song], follows: str
) -> None:
    """Between two clicks it is silent."""
    song = song_of(follows)
    song.source.update_config({"beat_oscillator_source": follows, "beat_hold_s": 0.5})
    _hear(song.play())
    before = len(song.bars) - 1
    _hear(song.play(4))

    assert sum(_beats_moved(song.bars[before:])) == pytest.approx(8, abs=0.3)


@EACH_WAY
def test_without_any_music_no_beat_is_counted(
    song_of: Callable[[str], Song], follows: str
) -> None:
    song = song_of(follows)
    _hear(song.silence(10))
    assert max(song.bars) < 1


@EACH_WAY
def test_dancing_colors_stops_with_the_music(
    song_of: Callable[[str], Song], follows: str
) -> None:
    [recipe] = [recipe for recipe in RECIPES if recipe.id == "dancing-colors"]
    palette = {
        LEDFX_GRADIENT_IDS[name]: LEDFX_GRADIENTS[name] for name in LEDFX_GRADIENTS
    }
    program = compile_program(read_description(recipe.definition), Grid(1, 1), palette)
    song, listener, memory = song_of(follows), Listener(), Memory()

    def changes(sound: Iterator[None]) -> int:
        """In how many frames the light takes another color."""
        frames = [
            program.draw(
                memory,
                1 / FPS,
                listener.hear(song.source, program.sources, np.zeros(24, np.float32)),
            )
            for _ in sound
        ]
        return sum(not np.array_equal(a, b) for a, b in pairwise(frames))

    assert changes(song.silence(5)) == 0
    assert changes(song.play()) > 10
    changes(song.silence(HOLD_S + 0.1))
    assert changes(song.silence(5)) == 0
    assert changes(song.play()) > 10


@EACH_WAY
def test_strobe_rests_dark(song_of: Callable[[str], Song], follows: str) -> None:
    song = song_of(follows)
    strobe = Strobe(fake_ledfx({}), {})
    strobe.pixels = np.zeros((1, 3))
    strobe.on_activate(1)
    _hear(song.play())
    _hear(song.silence(HOLD_S + 1))
    for _ in song.silence(5):
        strobe.audio_data_updated(song.source)
        strobe.render()
        assert strobe.pixels.max() < 1
