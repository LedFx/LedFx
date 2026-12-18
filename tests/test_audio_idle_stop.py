"""The audio stream stops 5 s after its last subscriber leaves (#2031).

The deferred stop is a loop timer, not a threading.Timer: a non-daemon
timer thread kept LedFx from exiting for up to 5 s after an audio effect
ran. The fake loop runs nothing by itself: run_ready runs the hand-offs,
advance moves the clock and fires due timers, and run_executor_jobs runs
the work handed to the executor.
"""

import threading
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import AudioConfig, LedFxConfig
from ledfx.effects.audio import AudioInputSource, SilenceObserver
from ledfx.events import Events, LedFxShutdownEvent
from tests.test_utilities.fake_loop import FakeLoop


class FakeCore(SimpleNamespace):
    """The parts of LedFxCore an AudioInputSource uses."""

    loop: FakeLoop
    events: Events
    config: LedFxConfig
    stopping: bool
    thread_executor: None


def keep_config(source: AudioInputSource, config: dict[str, object]) -> None:
    """Stands in for AudioInputSource.update_config: no device lookups."""
    source._config = AudioConfig.model_validate(config)


def an_effect_callback() -> None:
    """A subscriber, as an audio effect's _audio_data_updated."""


@pytest.fixture
def stream(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """An open audio stream: the class-wide one every source shares."""
    open_stream = MagicMock()
    monkeypatch.setattr(AudioInputSource, "_stream", open_stream)
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
    return open_stream


@pytest.fixture
def core() -> FakeCore:
    core = FakeCore(
        loop=FakeLoop(),
        config=LedFxConfig.model_validate({"sendspin_always_on": False}),
        stopping=False,
        thread_executor=None,
    )
    core.events = Events(core)
    return core


@pytest.fixture
def source(
    monkeypatch: pytest.MonkeyPatch, core: FakeCore, stream: MagicMock
) -> Iterator[AudioInputSource]:
    monkeypatch.setattr(AudioInputSource, "update_config", keep_config)
    threads_before = set(threading.enumerate())
    audio = AudioInputSource(core, {}, MagicMock(spec=SilenceObserver))
    audio.subscribe(an_effect_callback)
    core.loop.run_ready()
    yield audio
    assert new_non_daemon_threads(threads_before) == []


def new_non_daemon_threads(before: set[threading.Thread]) -> list[threading.Thread]:
    """Threads started since ``before`` that would keep the process alive."""
    return [
        thread
        for thread in threading.enumerate()
        if thread not in before and not thread.daemon
    ]


def stream_is_open(stream: MagicMock) -> bool:
    return AudioInputSource._audio_stream_active and not stream.close.called


def test_the_stream_stays_open_for_5_s_after_the_last_subscriber_leaves(
    source: AudioInputSource, core: FakeCore, stream: MagicMock
) -> None:
    source.unsubscribe(an_effect_callback)
    core.loop.run_ready()

    [stop] = core.loop.armed_timers
    assert stop.when == core.loop.time() + 5.0
    core.loop.advance(4.9)
    assert core.loop.executor_jobs == []
    assert stream_is_open(stream)


def test_the_stream_stops_after_the_window_off_the_loop(
    source: AudioInputSource, core: FakeCore, stream: MagicMock
) -> None:
    source.unsubscribe(an_effect_callback)
    core.loop.advance(5.0)

    # Closing a stream blocks (a Sendspin stream joins its thread), so the
    # loop hands it to the executor.
    assert stream_is_open(stream)
    assert core.loop.run_executor_jobs() == 1
    assert not AudioInputSource._audio_stream_active
    stream.close.assert_called_once_with()


def test_a_resubscribe_inside_the_window_keeps_the_stream_open(
    source: AudioInputSource, core: FakeCore, stream: MagicMock
) -> None:
    source.unsubscribe(an_effect_callback)
    core.loop.advance(3.0)
    assert len(core.loop.armed_timers) == 1

    source.subscribe(an_effect_callback)
    core.loop.run_ready()

    assert core.loop.armed_timers == []
    core.loop.advance(10.0)
    assert core.loop.executor_jobs == []
    assert stream_is_open(stream)


def test_a_stop_still_queued_for_the_executor_spares_a_new_idle_window(
    source: AudioInputSource, core: FakeCore, stream: MagicMock
) -> None:
    source.unsubscribe(an_effect_callback)
    core.loop.advance(5.0)
    assert len(core.loop.executor_jobs) == 1  # waiting for a free worker

    # An effect comes and goes before the executor gets to the stop, and
    # before the loop has run their hand-offs.
    source.subscribe(an_effect_callback)
    source.unsubscribe(an_effect_callback)
    core.loop.run_executor_jobs()

    assert stream_is_open(stream)
    core.loop.advance(5.0)
    assert core.loop.run_executor_jobs() == 1
    stream.close.assert_called_once_with()


def test_a_due_timer_that_runs_after_a_new_idle_period_spares_it(
    source: AudioInputSource, core: FakeCore, stream: MagicMock
) -> None:
    source.unsubscribe(an_effect_callback)
    core.loop.run_ready()
    [stop] = core.loop.armed_timers

    # An effect comes and goes, then the due timer runs before the loop
    # gets to their hand-offs.
    source.subscribe(an_effect_callback)
    source.unsubscribe(an_effect_callback)
    stop.callback(*stop.args)
    stop.cancel()  # it has run: the fake loop must not run it again
    core.loop.run_executor_jobs()

    assert stream_is_open(stream)
    core.loop.advance(5.0)
    assert core.loop.run_executor_jobs() == 1
    stream.close.assert_called_once_with()


def test_an_unsubscribe_from_a_render_thread_arms_the_stop_on_the_loop(
    source: AudioInputSource, core: FakeCore
) -> None:
    # A transition's old effect is let go of on its virtual's render thread.
    render_thread = threading.Thread(
        target=source.unsubscribe, args=(an_effect_callback,), daemon=True
    )
    render_thread.start()
    render_thread.join(timeout=5)

    assert core.loop.armed_timers == []
    core.loop.run_ready()
    assert len(core.loop.armed_timers) == 1


def test_shutdown_stops_an_idle_stream_without_waiting_out_the_window(
    source: AudioInputSource, core: FakeCore, stream: MagicMock
) -> None:
    source.unsubscribe(an_effect_callback)
    core.loop.run_ready()
    core.stopping = True

    core.events.fire_event(LedFxShutdownEvent())
    core.loop.run_ready()

    assert core.loop.armed_timers == []
    assert core.loop.run_executor_jobs() == 1
    stream.close.assert_called_once_with()


def test_no_thread_is_left_to_hold_the_exit(
    source: AudioInputSource, core: FakeCore
) -> None:
    threads_before = set(threading.enumerate())

    source.unsubscribe(an_effect_callback)
    core.loop.run_ready()
    core.stopping = True
    core.events.fire_event(LedFxShutdownEvent())
    core.loop.run_ready()

    assert new_non_daemon_threads(threads_before) == []


def test_an_effect_that_leaves_during_shutdown_stops_the_stream_at_once(
    source: AudioInputSource, core: FakeCore, stream: MagicMock
) -> None:
    core.stopping = True
    core.events.fire_event(LedFxShutdownEvent())
    core.loop.run_ready()
    assert stream_is_open(stream)  # an effect still listens

    source.unsubscribe(an_effect_callback)
    core.loop.run_ready()

    assert core.loop.armed_timers == []
    assert core.loop.run_executor_jobs() == 1
    stream.close.assert_called_once_with()


class SubscribeDuringTheIdleCheck:
    """Stands in for the source's _is_idle: answers as the real one does,
    then has an effect subscribe from a render thread before the stop goes
    on to close the stream, the window CodeRabbit raised on #2238."""

    def __init__(self, source: AudioInputSource) -> None:
        self.source = source
        self.real_is_idle = source._is_idle
        self.render_thread: threading.Thread | None = None

    def __call__(self) -> bool:
        idle = self.real_is_idle()
        if self.render_thread is None:
            self.render_thread = threading.Thread(
                target=self.source.subscribe, args=(an_effect_callback,), daemon=True
            )
            self.render_thread.start()
            # Give the subscribe the time to finish, as it did before the
            # subscription lock; with the lock it waits for the stop.
            self.render_thread.join(timeout=0.2)
        return idle


def reopen_stream(source: AudioInputSource) -> None:
    """Stands in for AudioInputSource.activate: a new stream, no device."""
    AudioInputSource._stream = MagicMock()
    AudioInputSource._audio_stream_active = True


def test_an_effect_that_subscribes_while_the_stop_decides_keeps_a_stream(
    source: AudioInputSource,
    core: FakeCore,
    stream: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stop and a subscribe are one at a time: the subscribe either
    comes first and the stop spares the stream, or comes after and opens a
    new one. Before, the stop could close the stream the subscriber had
    just found open."""
    monkeypatch.setattr(AudioInputSource, "activate", reopen_stream)
    source.unsubscribe(an_effect_callback)
    core.loop.advance(5.0)
    racing = SubscribeDuringTheIdleCheck(source)
    monkeypatch.setattr(source, "_is_idle", racing)

    core.loop.run_executor_jobs()
    assert racing.render_thread is not None
    racing.render_thread.join(timeout=5)

    assert an_effect_callback in source._callbacks
    assert AudioInputSource._audio_stream_active
