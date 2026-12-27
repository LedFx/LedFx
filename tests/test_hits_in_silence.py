"""No hit is reported while the volume isn't above min_volume, but the detectors
hear every block, so that they know the music when it is loud again."""

import copy
import threading

import aubio
import numpy as np
import pytest

from ledfx.configuration.models import AudioConfig
from ledfx.effects.audio import AudioAnalysisSource, AudioInputSource
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.test_utilities.fake_ledfx import fake_ledfx

HOP = MIC_RATE // 60
BLOCKS_PER_CLAP = 30
HITS = ("onset", "kick_now", "kick_filtered_now", "snare_now", "hat_now")
# The shared volume filter as a new process has it.
_START_VOLUME_FILTER = copy.deepcopy(AudioInputSource._volume_filter)


def _claps(count: int, loudness: float) -> np.ndarray:
    """Bursts of noise that die away, each at the start of half a second."""
    size = BLOCKS_PER_CLAP * HOP
    fading = np.exp(-np.arange(size) / (0.05 * MIC_RATE))
    noise = np.random.default_rng(0).standard_normal((count, size))
    return (loudness * noise * fading).astype(np.float32).ravel()


def _hits(
    monkeypatch: pytest.MonkeyPatch, sound: np.ndarray, min_volume: float
) -> dict[str, list[int]]:
    """The blocks of the sound with a hit, for each way to ask for one."""
    monkeypatch.setattr(
        AudioInputSource, "_volume_filter", copy.deepcopy(_START_VOLUME_FILTER)
    )
    source = AudioAnalysisSource.__new__(AudioAnalysisSource)
    source._ledfx = fake_ledfx({})
    source._silence_observer = source._ledfx.audio_service
    source._config = AudioConfig(min_volume=min_volume)
    source.initialise_analysis()
    # What _activate_inner sets up for a stream.
    source.delay_queue = None
    source.pre_emphasis = None
    source._phase_vocoder = aubio.pvoc(FFT_SIZE, HOP)
    source._frequency_domain_null = aubio.cvec(FFT_SIZE)
    source.block_lock = threading.Lock()
    source._callbacks = ()
    source._failing_callbacks = set()

    hits: dict[str, list[int]] = {name: [] for name in HITS}
    for number, block in enumerate(sound.reshape(-1, HOP)):
        source._audio_sample_callback(block, HOP, None, None)
        for name, blocks in hits.items():
            if getattr(source, name)():
                blocks.append(number)
    return hits


def test_nothing_hits_below_min_volume(monkeypatch: pytest.MonkeyPatch) -> None:
    claps = _claps(8, loudness=0.003)

    assert all(_hits(monkeypatch, claps, min_volume=0.2).values())
    assert not any(_hits(monkeypatch, claps, min_volume=0.6).values())


def test_the_detectors_hear_on_below_min_volume(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The hits of the loud part are those of a LedFx to which the quiet part
    is loud enough too."""
    quiet, loud = _claps(8, loudness=0.003), _claps(8, loudness=0.3)
    song = np.concatenate([quiet, loud])

    hits = _hits(monkeypatch, song, min_volume=0.5)

    heard_all = _hits(monkeypatch, song, min_volume=0.0)
    for name in ("onset", "kick_now", "kick_filtered_now"):
        in_the_loud_part = [b for b in heard_all[name] if b >= quiet.size // HOP]
        assert hits[name] == in_the_loud_part != []


@pytest.mark.parametrize("name", ["onset", "kick_now", "snare_now", "hat_now"])
def test_the_first_sound_after_silence_hits_at_once(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    silence = np.zeros(120 * HOP, np.float32)
    song = np.concatenate([silence, _claps(4, loudness=0.3)])

    assert _hits(monkeypatch, song, min_volume=0.2)[name][0] == 120
