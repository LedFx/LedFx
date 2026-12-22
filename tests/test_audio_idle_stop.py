"""The audio stream stops 5 s after its last subscriber leaves (#2031).

The deferred stop is a loop timer, not a threading.Timer: a non-daemon
timer thread kept LedFx from exiting for up to 5 s after an audio effect
ran. The fake loop runs nothing by itself: run_ready runs the hand-offs, and
advance moves the clock and fires due timers. The stop then runs right there:
test_audio_off_the_loop.py has a real loop, which it must not hold up.
"""

import threading
from collections.abc import Callable, Iterator
from functools import partial
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import AudioConfig, LedFxConfig
from ledfx.effects.audio import AudioInputSource, SilenceObserver
from ledfx.events import Events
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


def test_the_stream_stops_after_the_window(
    source: AudioInputSource, core: FakeCore, stream: MagicMock
) -> None:
    source.unsubscribe(an_effect_callback)
    core.loop.advance(5.0)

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


class SlowChange:
    """A change to the stream that is under way until let go."""

    def __init__(self) -> None:
        self.began = threading.Event()
        self.let_go = threading.Event()

    def __call__(self) -> None:
        self.began.set()
        self.let_go.wait(timeout=10)


def test_a_stop_still_waiting_for_its_turn_spares_a_new_idle_window(
    source: AudioInputSource,
    core: FakeCore,
    stream: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    under_way = SlowChange()
    monkeypatch.setattr(source, "_open_if_wanted", under_way)
    opening = threading.Thread(target=source.open_stream, daemon=True)
    opening.start()
    assert under_way.began.wait(timeout=5)
    source.unsubscribe(an_effect_callback)
    core.loop.advance(5.0)  # the stop is queued behind the open

    # An effect comes and goes before the stop has its turn, and before the
    # loop has run their hand-offs.
    source.subscribe(an_effect_callback)
    source.unsubscribe(an_effect_callback)
    under_way.let_go.set()
    opening.join(timeout=5)

    assert stream_is_open(stream)
    core.loop.advance(5.0)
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

    assert stream_is_open(stream)
    core.loop.advance(5.0)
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


async def test_shutdown_stops_an_idle_stream_without_waiting_out_the_window(
    source: AudioInputSource, core: FakeCore, stream: MagicMock
) -> None:
    source.unsubscribe(an_effect_callback)
    core.loop.run_ready()
    core.stopping = True

    await source.close_for_shutdown()

    assert core.loop.armed_timers == []
    stream.close.assert_called_once_with()


async def test_no_thread_is_left_to_hold_the_exit(
    source: AudioInputSource, core: FakeCore
) -> None:
    threads_before = set(threading.enumerate())

    source.unsubscribe(an_effect_callback)
    core.loop.run_ready()
    core.stopping = True
    await source.close_for_shutdown()

    assert new_non_daemon_threads(threads_before) == []


async def test_shutdown_closes_the_stream_an_effect_still_listens_to(
    source: AudioInputSource, core: FakeCore, stream: MagicMock
) -> None:
    """The effect lets go of the stream later, and asks nothing of the
    executor, which may have shut down."""
    core.stopping = True

    await source.close_for_shutdown()
    stream.close.assert_called_once_with()
    source.unsubscribe(an_effect_callback)
    core.loop.run_ready()

    assert core.loop.armed_timers == []
    assert core.loop.executor_jobs == []
    stream.close.assert_called_once_with()


def test_no_idle_stop_is_armed_while_ledfx_stops(
    source: AudioInputSource, core: FakeCore, stream: MagicMock
) -> None:
    """The stream may still be open: its close can take seconds. A timer
    armed now would run on the loop of a stopped core."""
    core.stopping = True

    source.unsubscribe(an_effect_callback)
    core.loop.run_ready()

    assert stream_is_open(stream)
    assert core.loop.armed_timers == []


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
            # stream lock; with the lock it waits for the stop.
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
    core.loop.run_ready()
    racing = SubscribeDuringTheIdleCheck(source)
    monkeypatch.setattr(source, "_is_idle", racing)

    core.loop.advance(5.0)
    assert racing.render_thread is not None
    racing.render_thread.join(timeout=5)

    assert an_effect_callback in source._callbacks
    assert AudioInputSource._audio_stream_active


SENDSPIN_CONFIG: dict[str, object] = {"audio_device_name": "SENDSPIN: kitchen"}


def keep_config_and_open(source: AudioInputSource, config: dict[str, object]) -> None:
    """Stands in for AudioInputSource.update_config: keeps the config and,
    as the real one does, opens the stream if something wants it."""
    keep_config(source, config)
    if source.wants_stream() and not AudioInputSource._audio_stream_active:
        source.activate()


class AlwaysOnBackDuringTheClose:
    """Stands in for the source's deactivate: while the idle stop closes the
    stream, Sendspin's always-on is switched back on and the service hands
    the source its config again from the loop, then the close goes on."""

    def __init__(self, source: AudioInputSource, core: FakeCore) -> None:
        self.source = source
        self.core = core
        self.real_deactivate = source.deactivate
        self.loop_thread: threading.Thread | None = None

    def __call__(self) -> None:
        if self.loop_thread is None:
            self.core.config = LedFxConfig.model_validate({"sendspin_always_on": True})
            self.loop_thread = threading.Thread(
                target=self.source.update_config_in_turn,
                args=(SENDSPIN_CONFIG,),
                daemon=True,
            )
            self.loop_thread.start()
            self.loop_thread.join(timeout=0.2)
        self.real_deactivate()


def test_always_on_switched_back_on_during_the_stop_keeps_a_stream(
    source: AudioInputSource,
    core: FakeCore,
    stream: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The last decision wins: always-on off starts a stop, always-on on
    while it closes the stream opens a new one once the close is done."""
    monkeypatch.setattr(AudioInputSource, "update_config", keep_config_and_open)
    monkeypatch.setattr(AudioInputSource, "activate", reopen_stream)
    keep_config(source, SENDSPIN_CONFIG)
    source.unsubscribe(an_effect_callback)
    core.loop.run_ready()
    racing = AlwaysOnBackDuringTheClose(source, core)
    monkeypatch.setattr(source, "deactivate", racing)

    source.release_unused_stream()  # always-on is off: stop now
    assert racing.loop_thread is not None
    racing.loop_thread.join(timeout=5)

    stream.close.assert_called_once_with()
    assert AudioInputSource._audio_stream_active


class ServerChangeDuringTheOpen:
    """Stands in for the source's activate: while an effect's subscribe
    opens the stream, the audio service applies a Sendspin server change
    from the loop (change: the source's reopen_stream or close_stream),
    then the open goes on. Keeps every stream it opens."""

    def __init__(self, change: Callable[[], None]) -> None:
        self.change = change
        self.opened: list[MagicMock] = []
        self.loop_thread: threading.Thread | None = None

    def __call__(self) -> None:
        if self.loop_thread is None:
            self.loop_thread = threading.Thread(target=self.change, daemon=True)
            self.loop_thread.start()
            self.loop_thread.join(timeout=0.2)
        opened = MagicMock()
        self.opened.append(opened)
        AudioInputSource._stream = opened
        AudioInputSource._audio_stream_active = True


def a_subscribe_opens_the_stream_during(
    source: AudioInputSource,
    core: FakeCore,
    racing: ServerChangeDuringTheOpen,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With the stream closed and nobody listening, an effect subscribes
    and its open races the server change."""
    source.unsubscribe(an_effect_callback)
    core.loop.run_ready()
    monkeypatch.setattr(AudioInputSource, "_stream", None)
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", False)
    monkeypatch.setattr(source, "activate", racing)

    source.subscribe(an_effect_callback)
    assert racing.loop_thread is not None
    racing.loop_thread.join(timeout=5)


@pytest.mark.usefixtures("stream")
def test_a_server_changed_while_a_subscribe_opens_the_stream_reopens_it(
    source: AudioInputSource, core: FakeCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reopen waits for the open, then closes that stream and opens one
    with the new settings. Before, it found no stream to close, opened its
    own, and the subscribe's open replaced it: a stream left open and the
    old settings kept."""
    racing = ServerChangeDuringTheOpen(source.reopen_stream)

    a_subscribe_opens_the_stream_during(source, core, racing, monkeypatch)

    first, reopened = racing.opened
    first.close.assert_called_once_with()
    assert AudioInputSource._stream is reopened


@pytest.mark.usefixtures("stream")
def test_a_server_removed_while_a_subscribe_opens_the_stream_closes_it(
    source: AudioInputSource, core: FakeCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The close waits for the open, then closes the stream. Before, it
    found no stream to close, and the subscribe then opened one on the
    removed server."""
    monkeypatch.setattr(AudioInputSource, "_last_device_name", "SENDSPIN: kitchen")
    racing = ServerChangeDuringTheOpen(
        partial(source.close_stream, "SENDSPIN: kitchen")
    )

    a_subscribe_opens_the_stream_during(source, core, racing, monkeypatch)

    [opened] = racing.opened
    opened.close.assert_called_once_with()
    assert not AudioInputSource._audio_stream_active
