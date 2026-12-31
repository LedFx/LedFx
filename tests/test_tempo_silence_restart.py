"""The beat tracker starts afresh when sound returns after silence.

aubio's tempo tracker carries its state from frame to frame, silent ones
included. When it ran on the silence before the music, where it locked on
depended on how many silent frames it had heard: the same clip on the rig
scored a beat F-measure from 0.04 to 0.84 depending on that count alone.
"""

import copy
import threading

import aubio
import numpy as np
import pytest

from ledfx.configuration.models import AudioConfig
from ledfx.effects import audio as audio_module
from ledfx.effects.audio import AudioAnalysisSource, AudioInputSource
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.test_utilities.fake_ledfx import fake_ledfx

HOP = MIC_RATE // 60
RESTART_FRAMES = round(AudioConfig().beat_hold_s * 60)
# The shared volume filter as a new process has it: test modules are imported
# before any test feeds audio through it.
_START_VOLUME_FILTER = copy.deepcopy(AudioInputSource._volume_filter)


class _RecordingTempo:
    """aubio.tempo: records every frame it is given, and never beats."""

    def __init__(self, method: str = "default", *params: int) -> None:
        self.heard: list[np.ndarray] = []
        self.forgotten: list[list[np.ndarray]] = []

    def __call__(self, sample: np.ndarray) -> list[float]:
        self.heard.append(np.array(sample, copy=True))
        return [0.0]

    def reset(self) -> None:
        self.forgotten.append(self.heard)
        self.heard = []

    def is_beat(self) -> bool:
        return False

    def set_prior(self, centre_bpm: float, width: float) -> int:
        return 0

    def get_prior(self) -> float:
        return 120.0

    def get_prior_width(self) -> float:
        return 1.0

    def set_phase_advance_ms(self, advance_ms: float) -> None:
        pass

    def set_hold_s(self, seconds: float) -> None:
        pass


@pytest.fixture
def source(monkeypatch: pytest.MonkeyPatch) -> AudioAnalysisSource:
    """An AudioAnalysisSource fed through its audio callback, as a stream
    feeds it, with a recording tempo tracker."""
    monkeypatch.setattr(audio_module.aubio, "tempo", _RecordingTempo)
    monkeypatch.setattr(
        AudioInputSource, "_volume_filter", copy.deepcopy(_START_VOLUME_FILTER)
    )
    s = AudioAnalysisSource.__new__(AudioAnalysisSource)
    s._ledfx = fake_ledfx({})
    s._silence_observer = s._ledfx.audio_service
    s._config = AudioConfig.model_validate({})
    s.initialise_analysis()
    # What _activate_inner sets up for a stream.
    s.delay_queue = None
    s.pre_emphasis = None
    s._phase_vocoder = aubio.pvoc(FFT_SIZE, HOP)
    s._frequency_domain_null = aubio.cvec(FFT_SIZE)
    # The analysis callback that runs the tracker on every frame. It returns
    # the bar phase, which the source drops.
    s._callbacks = (s.bar_oscillator,)
    s._failing_callbacks = set()
    s.block_lock = threading.Lock()
    return s


def _music(frames: int, seed: int = 0) -> list[np.ndarray]:
    rng = np.random.default_rng(seed)
    return [(0.1 * rng.standard_normal(HOP)).astype(np.float32) for _ in range(frames)]


def _silence(frames: int) -> list[np.ndarray]:
    return [np.zeros(HOP, np.float32) for _ in range(frames)]


def _play(source: AudioAnalysisSource, frames: list[np.ndarray]) -> None:
    for frame in frames:
        source._audio_sample_callback(frame, HOP, None, None)


def _recording(source: AudioAnalysisSource) -> _RecordingTempo:
    """The source's tracker, which the fixture made a _RecordingTempo."""
    assert isinstance(source._tempo, _RecordingTempo)
    return source._tempo


def _heard_the_music_only(tracker: _RecordingTempo, music: list[np.ndarray]) -> bool:
    return len(tracker.heard) == len(music) and all(
        np.array_equal(a, b) for a, b in zip(tracker.heard, music, strict=True)
    )


@pytest.mark.parametrize("silent_frames", [0, 1, 37, RESTART_FRAMES, 600])
def test_the_tracker_hears_the_music_from_its_first_frame(
    source: AudioAnalysisSource, silent_frames: int
) -> None:
    """However long LedFx was silent before the music, none included (the
    music is playing when LedFx starts), the tracker that follows the music
    has heard the music and nothing before it."""
    music = _music(90)
    _play(source, _silence(silent_frames) + music)

    assert _heard_the_music_only(_recording(source), music)


def test_after_silence_the_tracker_starts_afresh(
    source: AudioAnalysisSource,
) -> None:
    """The same clip played again after a pause is tracked as the first time:
    nothing of the first play or the pause reaches the tracker."""
    music = _music(90)
    _play(source, music + _silence(RESTART_FRAMES + 25) + music)

    tracker = _recording(source)
    assert _heard_the_music_only(tracker, music)
    # It heard the first clip and the silence before the restart.
    [first] = tracker.forgotten
    assert len(first) == len(music) + RESTART_FRAMES - 1


def test_a_short_gap_keeps_the_tracker(source: AudioAnalysisSource) -> None:
    """A pause shorter than beat_hold_s, a break in a song, keeps
    the beat the tracker found, and the tracker hears the gap."""
    music = _music(60)
    gap = RESTART_FRAMES - 1
    _play(source, music + _silence(gap) + music)

    tracker = _recording(source)
    assert len(tracker.heard) == 2 * len(music) + gap
    assert tracker.forgotten == []


def test_no_beat_is_reported_in_silence(source: AudioAnalysisSource) -> None:
    _play(source, _silence(RESTART_FRAMES * 2))

    assert _recording(source).heard == []
    assert source.bpm_beat_now() is False
