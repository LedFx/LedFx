"""The live beat network beside the beat tracker: which of them LedFx goes by.

What the network hears in music is aubio-ledfx's to test, so these have a stand-in for
it.
"""

import itertools
import threading
import time
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest

from ledfx import smoke_test
from ledfx.configuration.fields import X_LABELS
from ledfx.configuration.models import AudioConfig
from ledfx.configuration.schema import export_schema, strip_backend_keys
from ledfx.effects import audio as audio_module
from ledfx.effects import live_beat as live_beat_module
from ledfx.effects.audio import (
    LIVE_BEAT,
    TEMPO_METHODS,
    AudioAnalysisSource,
    AudioInputSource,
    known_tempo_method,
)
from ledfx.effects.live_beat import FRESH_S, Answer, LiveBeat
from ledfx.effects.melbank import MIC_RATE
from ledfx.messages import Message
from tests.test_tempo_silence_restart import (
    HOP,
    RESTART_FRAMES,
    _music,
    _silence,
    source,  # noqa: F401
)
from tests.test_utilities.sentences import key_of

EVERY = 30  # blocks from beat to beat: half a second


class _Network:
    """aubio.livebeat: a beat at every 30th block, from the 30th on."""

    gate = threading.Event()

    def __init__(self, model: bytes, hop: int, rate: int) -> None:
        self.blocks = 0
        self.resets = 0
        self.calls = 0
        self.last_block = np.zeros(0)
        self.hold_s = 0.0
        self.holds = False

    def set_hold_s(self, seconds: float) -> None:
        self.hold_s = seconds

    def is_holding(self) -> bool:
        return self.holds

    def __call__(self, block: np.ndarray) -> bool:
        assert self.gate.wait(10)
        self.blocks += 1
        self.calls += 1
        self.last_block = block
        return self.blocks % EVERY == 0

    def reset(self) -> None:
        self.blocks = 0
        self.resets += 1

    def get_count(self) -> int:
        return self.blocks // EVERY

    def get_last(self) -> int:
        return self.get_count() * EVERY * HOP

    def get_position(self) -> float:
        return max(0.0, self.blocks / EVERY - 1)

    def get_period_s(self) -> float:
        return 0.5 if self.get_count() > 2 else 0.0

    def get_bpm(self) -> float:
        return 120.0 if self.get_count() > 2 else 0.0

    def get_confidence(self) -> float:
        return 1.0 if self.get_count() > 2 else 0.0


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(live_beat_module.aubio, "livebeat", _Network)
    _Network.gate.set()
    yield
    _Network.gate.set()


def _live_beat(told: list[None] | None = None) -> LiveBeat:
    on_problem = partial((told if told is not None else []).append, None)
    return LiveBeat(HOP, MIC_RATE, 2.0, on_problem)


def _choose(source: AudioAnalysisSource, **settings: object) -> LiveBeat:  # noqa: F811
    source._config = source._config.model_copy(
        update={"tempo_method": LIVE_BEAT, **settings}
    )
    source.initialise_analysis()
    assert source._live_beat is not None
    return source._live_beat


def _caught_up(live: LiveBeat) -> None:
    end = time.monotonic() + 10
    while live.answer.blocks < live._handed_over:
        assert time.monotonic() < end, "the network's thread doesn't answer"
        time.sleep(0.0005)


def _beats(
    source: AudioAnalysisSource,  # noqa: F811
    blocks: list[np.ndarray],
    live: LiveBeat | None,
) -> list[int]:
    """The blocks with a beat, counted from 1."""
    beats = []
    for i, block in enumerate(blocks, 1):
        source._audio_sample_callback(block, HOP, None, None)
        if source.bpm_beat_now():
            beats.append(i)
        if live is not None:
            _caught_up(live)
    return beats


def test_aubio_takes_the_weights() -> None:
    smoke_test.check_live_beat()


@pytest.fixture(params=["missing", "empty", "no model", "half of it zeros"])
def bad_weights(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    good = live_beat_module.WEIGHTS.read_bytes()
    half = len(good) // 2
    there = tmp_path / "live-zero.bin"
    monkeypatch.setattr(live_beat_module, "WEIGHTS", there)
    if request.param != "missing":
        there.write_bytes(
            {
                "empty": b"",
                "no model": b"LIVEBEAT and no more",
                "half of it zeros": good[:half] + bytes(len(good) - half),
            }[request.param]
        )


@pytest.mark.usefixtures("bad_weights")
def test_an_app_without_its_weights_fails_the_smoke_test() -> None:
    with pytest.raises((OSError, ValueError)):
        smoke_test.check_live_beat()


def _the_form() -> dict[str, list[str]]:
    """What the settings page knows about the choice."""
    form = strip_backend_keys(AudioConfig.model_json_schema())
    assert isinstance(form, dict)
    return form["properties"]["tempo_method"]


def test_api_v1_keeps_its_list_and_the_settings_page_has_it_too() -> None:
    v1 = export_schema(AudioConfig)["properties"]["tempo_method"]
    assert v1["examples"] == TEMPO_METHODS
    v2 = _the_form()
    assert set(v2["examples"]) == {*TEMPO_METHODS, LIVE_BEAT}
    assert set(v2["examples"]) == set(v2[X_LABELS])
    assert known_tempo_method(LIVE_BEAT) == LIVE_BEAT


@pytest.mark.parametrize("method", TEMPO_METHODS)
def test_nothing_of_it_is_there_until_somebody_chooses_it(
    source: AudioAnalysisSource,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    method: str,
) -> None:
    made = MagicMock()
    monkeypatch.setattr(live_beat_module.aubio, "livebeat", made)
    monkeypatch.setattr(live_beat_module, "WEIGHTS", made.weights)
    before = set(threading.enumerate())
    source._config = source._config.model_copy(update={"tempo_method": method})
    source.initialise_analysis()
    _beats(source, _music(100), None)
    assert source._live_beat is None
    assert source.beat_problem() is None
    assert made.mock_calls == []
    assert set(threading.enumerate()) <= before


def test_it_reads_its_weights_only_when_there_is_sound(
    source: AudioAnalysisSource,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    made = MagicMock()
    monkeypatch.setattr(live_beat_module, "WEIGHTS", made)
    _choose(source)
    for block in _silence(30):
        source._audio_sample_callback(block, HOP, None, None)
        source.bpm_beat_now()
    assert made.mock_calls == []


def test_its_beats_are_told_in_the_next_block(
    source: AudioAnalysisSource,  # noqa: F811
    network: None,
) -> None:
    live = _choose(source)
    beats = _beats(source, _music(200), live)
    assert beats == [31, 61, 91, 121, 151, 181]
    assert source._tempo_method == "beatnn"  # beside it
    assert source.tempo_bpm() == 120.0
    assert source.tempo_confidence() == 1.0
    assert source.beat_period == 0.5


def test_the_oscillator_follows_the_networks_clock(
    source: AudioAnalysisSource,  # noqa: F811
    network: None,
) -> None:
    live = _choose(source)
    _beats(source, _music(EVERY * 5 + 14), live)
    source._audio_sample_callback(_music(1)[0], HOP, None, None)
    assert source.beat_oscillator() == pytest.approx(0.5)


def test_beats_are_told_early_when_asked_for(
    source: AudioAnalysisSource,  # noqa: F811
    network: None,
) -> None:
    live = _choose(source, beat_advance_ms=100)  # 6 blocks
    beats = _beats(source, _music(200), live)
    # known in the block after it, until the beat is steady
    assert beats == [31, 61, 91, 114, 144, 174]


def test_the_other_tracker_counts_while_it_has_no_answer(
    source: AudioAnalysisSource,  # noqa: F811
    network: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live = _choose(source)
    _beats(source, _music(100), live)
    assert source._live_beat_counts
    _Network.gate.clear()  # the network hangs
    monkeypatch.setattr(source._tempo, "is_beat", lambda: True, raising=False)
    most = round(FRESH_S * MIC_RATE / HOP)
    beats = _beats(source, _music(20), None)
    assert beats[0] <= most + 2
    assert beats == list(range(beats[0], 21))
    _Network.gate.set()
    _caught_up(live)
    # back with the first of its beats after 2 s, so that the lights jump once
    blocks = 0
    while not source._live_beat_counts:
        assert blocks < 200
        source._audio_sample_callback(_music(1)[0], HOP, None, None)
        _caught_up(live)
        blocks += 1
    assert blocks >= 120
    assert source.bpm_beat_now()


def test_a_beat_before_any_tempo_is_known(
    source: AudioAnalysisSource,  # noqa: F811
    network: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live = _choose(source)
    monkeypatch.setattr(source._tempo, "get_period_s", lambda: 0.0, raising=False)
    _beats(source, _music(35), live)
    assert not source._failing_callbacks
    assert source.beat_period > 0


@pytest.mark.usefixtures("bad_weights")
def test_without_good_weights_the_other_tracker_goes_on(
    source: AudioAnalysisSource,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    told = threading.Event()
    monkeypatch.setattr(source._ledfx, "stopping", False)

    def fire_event(event: object) -> None:
        told.set()

    monkeypatch.setattr(source._ledfx.events, "fire_event", fire_event)
    live = _choose(source)
    monkeypatch.setattr(source._tempo, "is_beat", lambda: True, raising=False)
    assert _beats(source, _music(10), None) == list(range(1, 11))
    assert told.wait(10)
    assert live._failed
    assert key_of(source.beat_problem()) == "live_beat_failed"
    assert _beats(source, _music(10), None) == list(range(1, 11))
    # and the page hears that it is over when somebody chooses another way
    told.clear()
    source._config = source._config.model_copy(update={"tempo_method": "beatnn"})
    source.initialise_analysis()
    assert source.beat_problem() is None
    assert told.is_set()
    # but not from a LedFx that stops
    told.clear()
    monkeypatch.setattr(source._ledfx, "stopping", True)
    source._tell_beat_problem()
    assert not told.is_set()


def test_it_starts_anew_after_silence(
    source: AudioAnalysisSource,  # noqa: F811
    network: None,
) -> None:
    live = _choose(source)
    first = _beats(source, _music(100), live)
    # the volume takes a moment to fall
    assert _beats(source, _silence(2 * RESTART_FRAMES), live)[-1] < RESTART_FRAMES + 30
    # as the first time
    assert _beats(source, _music(100), live) == first


def test_the_network_holds_the_beat_for_as_long_as_ledfx(
    source: AudioAnalysisSource,  # noqa: F811
    network: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # without what the change of a config does to the audio stream
    def update_config(self: AudioInputSource, config: dict[str, object]) -> None:
        self._config = self._config.model_copy(update=config)

    monkeypatch.setattr(AudioInputSource, "update_config", update_config)
    live = _choose(source, beat_hold_s=3.0)
    _beats(source, _music(5), live)
    assert live._tracker is not None
    assert live._tracker.hold_s == 3.0  # type: ignore[attr-defined]
    source.update_config({"beat_hold_s": 0.5})
    assert source._live_beat is live  # and it keeps the beat that it has found
    _beats(source, _music(5), live)
    assert live._tracker.hold_s == 0.5  # type: ignore[attr-defined]


def test_the_beats_of_a_hold_are_told_early_too(
    source: AudioAnalysisSource,  # noqa: F811
    network: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live = _choose(source, beat_advance_ms=100)
    _beats(source, _music(100), live)
    monkeypatch.setattr(_Network, "get_confidence", MagicMock(return_value=0.0))
    assert live._tracker is not None
    live._tracker.holds = True  # type: ignore[attr-defined]
    assert _beats(source, _music(50), live) == [14, 44]


def test_a_computer_that_is_too_slow_gives_up(
    network: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    live = _live_beat()
    slow = [live._is_too_slow(0.012) for _ in range(1200)]
    assert not any(slow[:120])  # not at once
    assert slow[-1]
    live = _live_beat()
    assert not any(live._is_too_slow(0.002) for _ in range(1200))

    told: list[None] = []
    live = _live_beat(told)
    monkeypatch.setattr(live, "_is_too_slow", MagicMock(return_value=True))
    live.hand_over(_music(1)[0])
    end = time.monotonic() + 10
    while not told:
        assert time.monotonic() < end
        time.sleep(0.001)
    assert key_of(live.problem) == "live_beat_too_slow"


def test_it_goes_on_after_a_pause_without_any_block(
    source: AudioAnalysisSource,  # noqa: F811
    network: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows sends none while nothing plays. The thread ends, and another one goes
    on."""
    monkeypatch.setattr(live_beat_module, "IDLE_S", 0.05)
    before = set(threading.enumerate())
    live = _choose(source)
    _beats(source, _music(20), live)
    (thread,) = set(threading.enumerate()) - before
    thread.join(5)
    assert not thread.is_alive()
    assert _beats(source, _music(100), live) == [11, 41, 71]
    assert source._live_beat_counts
    assert live.answer.blocks == 120


def test_it_starts_anew_when_too_much_waits(
    network: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As after the computer slept. What is from before isn't played."""
    monkeypatch.setattr(live_beat_module, "MOST_WAITING_S", 0.5)
    _Network.gate.clear()
    live = _live_beat()
    for block in _music(100):
        live.hand_over(block)
    assert live._handed_over < 40
    _Network.gate.set()
    _caught_up(live)
    assert isinstance(live._tracker, _Network)
    assert live._tracker.blocks == live._handed_over
    assert live._tracker.calls <= live._handed_over + 1


def test_it_gets_a_copy_of_the_sound(network: None) -> None:
    live = _live_beat()
    block = _music(1)[0]
    live.hand_over(block)
    _caught_up(live)
    assert isinstance(live._tracker, _Network)
    assert not np.shares_memory(live._tracker.last_block, block)


def test_the_bar_goes_on_without_a_jump_when_it_is_back(
    source: AudioAnalysisSource,  # noqa: F811
    network: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now, blocks = 1000.0, 0
    monkeypatch.setattr(audio_module.timeit, "default_timer", lambda: now)
    live = _choose(source)
    # the other tracker finds the same beats
    tempo = source._tempo
    monkeypatch.setattr(tempo, "get_period_s", lambda: 0.5, raising=False)
    monkeypatch.setattr(tempo, "is_beat", lambda: blocks % EVERY == 1, raising=False)
    bar: list[float] = []
    for stalls, many in ((False, 200), (True, 45), (False, 300), (True, 75)) * 2:
        (_Network.gate.clear if stalls else _Network.gate.set)()
        for _ in range(many):
            now += HOP / MIC_RATE
            blocks += 1
            source._audio_sample_callback(_music(1)[0], HOP, None, None)
            if not stalls:
                _caught_up(live)
            bar.append(source.bar_oscillator())
    steps = [(b - a + 2) % 4 - 2 for a, b in itertools.pairwise(bar[150:])]
    assert max(map(abs, steps)) < 0.2


def _hear(
    live: LiveBeat, since_beat_s: float, count: int, confidence: float = 1.0
) -> bool | None:
    """hear() with this answer, and beats told 0.1 s early."""
    live._handed_over += 1
    answer = Answer(
        blocks=live._handed_over,
        count=count,
        since_beat_s=since_beat_s - HOP / MIC_RATE,  # of the block before this one
        position=0.0,
        period_s=0.5,
        bpm=120.0,
        confidence=confidence,
    )
    live._answer = (live._start, answer)
    return live.hear(0.1)


def test_an_early_beat_is_told_once(network: None) -> None:
    live = _live_beat()
    assert _hear(live, 0.0, 1)
    assert not _hear(live, 0.39, 1)
    assert _hear(live, 0.41, 1)
    assert not _hear(live, 0.43, 1)
    assert not _hear(live, 0.0, 2)  # the same one
    # one that was told and didn't come doesn't cost the next one
    assert _hear(live, 0.41, 2)
    assert not _hear(live, 0.7, 2)
    assert _hear(live, 0.0, 3)


def test_a_beat_is_not_told_early_when_unsure_nor_late(network: None) -> None:
    live = _live_beat()
    assert _hear(live, 0.0, 1, confidence=0.3)
    assert not _hear(live, 0.45, 1, confidence=0.3)
    assert not _hear(live, FRESH_S + 0.05, 2, confidence=0.3)


def test_an_early_beat_before_a_stall_does_not_cost_the_first_one_after_it(
    network: None,
) -> None:
    live = _live_beat()
    assert _hear(live, 0.0, 1)
    assert _hear(live, 0.41, 1)
    live._handed_over += 20
    assert live.hear(0.1) is None
    for _ in range(200):
        assert _hear(live, 0.2, 2) is None
    assert _hear(live, 0.0, 3)


def test_the_phase_is_early_too(network: None) -> None:
    live = _live_beat()
    _hear(live, 0.1, 3)
    now, early = live.phase(0.0), live.phase(0.1)
    assert now is not None
    assert early == pytest.approx(now + 0.2)


def test_another_choice_closes_it(
    source: AudioAnalysisSource,  # noqa: F811
    network: None,
) -> None:
    before = set(threading.enumerate())
    live = _choose(source)
    _beats(source, _music(5), live)
    (thread,) = set(threading.enumerate()) - before
    source._config = source._config.model_copy(update={"tempo_method": "beatnn"})
    source.initialise_analysis()
    thread.join(5)
    assert not thread.is_alive()


def test_a_closed_one_tells_nothing(network: None) -> None:
    told: list[None] = []
    live = _live_beat(told)
    live.close()
    live._give_up(Message("live_beat_failed", "It doesn't work."))
    assert not told


def test_its_thread_ends_when_closed(network: None) -> None:
    before = set(threading.enumerate())
    live = _live_beat()
    live.hand_over(_music(1)[0])
    _caught_up(live)
    (thread,) = set(threading.enumerate()) - before
    live.close()
    thread.join(5)
    assert not thread.is_alive()


def test_the_time_of_a_beat_wraps_after_a_day_and_a_half(network: None) -> None:
    beat = _live_beat()
    assert beat._since(30000, 15000) == 0.5
    assert beat._since(30000, 30300) == -0.01  # it is told early
    late = 2**32 + 6000
    assert beat._since(late, (late - 15000) % 2**32) == 0.5
    assert beat._since(late, late + 300 - 2**32) == -0.01
