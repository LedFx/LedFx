"""One subscriber that fails does not cost the others their audio."""

import copy
import logging
import queue

import aubio
import numpy as np
import pytest

from ledfx.effects.audio import AudioAnalysisSource, AudioInputSource
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from tests.test_utilities.audio_core import keep_config
from tests.test_utilities.fake_ledfx import fake_ledfx

HOP = MIC_RATE // 60


class Subscriber:
    """Counts the blocks it is told of, and fails while told to."""

    def __init__(self) -> None:
        self.calls = 0
        self.failing = False

    def __call__(self) -> None:
        self.calls += 1
        if self.failing:
            raise ValueError("an effect failed")


@pytest.fixture
def source(monkeypatch: pytest.MonkeyPatch) -> AudioAnalysisSource:
    """A source fed through its audio callback, as a stream feeds it."""
    monkeypatch.setattr(
        AudioInputSource,
        "_volume_filter",
        copy.deepcopy(AudioInputSource._volume_filter),
    )
    monkeypatch.setattr(AudioInputSource, "update_config", keep_config)
    # The stream counts as open, so the source opens no device.
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
    core = fake_ledfx({})
    s = AudioAnalysisSource(core, {}, core.audio_service)
    # What _activate_inner sets up for a stream.
    s.delay_queue = None
    s.pre_emphasis = None
    s._phase_vocoder = aubio.pvoc(FFT_SIZE, HOP)
    s._frequency_domain_null = aubio.cvec(FFT_SIZE)
    return s


def play(source: AudioAnalysisSource, blocks: int) -> None:
    """PortAudio ends the stream if this raises."""
    for _ in range(blocks):
        source._audio_sample_callback(np.zeros(HOP, np.float32), HOP, None, None)


def errors_in(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.levelno == logging.ERROR]


def test_the_others_still_get_every_block(source: AudioAnalysisSource) -> None:
    broken, healthy = Subscriber(), Subscriber()
    broken.failing = True
    source._callbacks = (broken, healthy)

    play(source, 10)

    assert (broken.calls, healthy.calls) == (10, 10)


def test_one_that_leaves_during_a_block_costs_nobody_the_block(
    source: AudioAnalysisSource,
) -> None:
    """A transition's old effect leaves on a render thread, which can be
    while the audio thread goes through the subscribers. The one after it
    then missed a block."""
    before, after = Subscriber(), Subscriber()

    def leaves() -> None:
        source.unsubscribe(before)
        source.unsubscribe(leaves)

    for subscriber in (before, leaves, after):
        source.subscribe(subscriber)

    play(source, 10)

    assert (before.calls, after.calls) == (1, 10)


def test_the_source_lets_go_of_a_failed_subscriber_that_leaves(
    source: AudioAnalysisSource,
) -> None:
    subscriber = Subscriber()
    subscriber.failing = True
    source.subscribe(subscriber)
    play(source, 1)
    assert source._failing_callbacks == {subscriber}

    source.unsubscribe(subscriber)

    assert source._failing_callbacks == set()


def test_a_failure_is_logged_once_until_the_subscriber_works_again(
    source: AudioAnalysisSource, caplog: pytest.LogCaptureFixture
) -> None:
    subscriber = Subscriber()
    source._callbacks = (subscriber,)

    subscriber.failing = True
    play(source, 10)
    [first] = errors_in(caplog)
    assert first.exc_info is not None

    subscriber.failing = False
    play(source, 1)
    subscriber.failing = True
    play(source, 10)
    assert len(errors_in(caplog)) == 2


@pytest.mark.parametrize("delay_blocks", [0, 3])
def test_the_lights_are_due_once_all_have_heard_a_block(
    source: AudioAnalysisSource, monkeypatch: pytest.MonkeyPatch, delay_blocks: int
) -> None:
    """One time for each block that is told, and while the sound holds no lock: the
    drawing may ask for it at once."""
    if delay_blocks:
        source.delay_queue = queue.Queue(maxsize=delay_blocks)
    happened: list[str] = []

    def sound_came() -> None:
        assert source.block_lock.acquire(blocking=False)
        source.block_lock.release()
        happened.append("beat")

    monkeypatch.setattr(source._ledfx.drawing, "sound_came", sound_came)
    source._callbacks = tuple(
        lambda name=name: happened.append(name) for name in ("a", "b")
    )

    play(source, 5 + delay_blocks)

    assert happened == ["a", "b", "beat"] * 5
