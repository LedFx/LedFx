"""An in-place restart leaves the audio stream to the new core.

POST /api/power with action restart, a config import and a reset stop the
core and start another in the same process (ledfx/__main__.py). The stream
is shared by the whole class, so one the old core left open looked open to
the new core, which then never opened its own: no audio until LedFx was
quit.
"""

import asyncio
import logging
import threading
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from typing_extensions import override

from ledfx.configuration.models import AudioConfig
from ledfx.core import LedFxCore
from ledfx.effects.audio import AudioInputSource
from ledfx.log_queue import LogQueue
from ledfx.sendspin import SENDSPIN_AVAILABLE
from tests.test_audio_config_change_stream import (
    MICROPHONE,
    SENDSPIN,
    an_effect_callback,
)
from tests.test_audio_stream_changes import SlowOpens, opens
from tests.test_missing_own_virtuals import write_config
from tests.test_sendspin_server_change import make_core, streams

__all__ = ["opens", "streams"]  # fixtures

RESTART = 4
QUIT = 3
# Long enough for a stop that does not wait for the open to have finished.
OPEN_TAKES = 0.5


class StartedCore(LedFxCore):
    """A real core that stops as soon as it has started."""

    exit_with = RESTART
    was_playing = False

    @override
    async def _start_output(self, pause_all: bool) -> None:
        await super()._start_output(pause_all)
        await self.when_started()
        self.was_playing = AudioInputSource.stream_active()
        self.stop(self.exit_with)

    async def when_started(self) -> None:
        """What happens between the start and the stop."""
        await a_stream_opens()


async def a_stream_opens() -> None:
    """The loop asks for a stream, and another thread opens it."""
    deadline = time.monotonic() + 5
    while not AudioInputSource.stream_active():
        if time.monotonic() > deadline:
            return  # the test sees that nothing plays
        await asyncio.sleep(0.01)


class CoreWithAnEffect(StartedCore):
    """An effect listens, and does not let go before the stop."""

    @override
    async def when_started(self) -> None:
        self.audio_service.subscribe(an_effect_callback)
        await a_stream_opens()


class CoreOpeningOffTheLoop(StartedCore):
    """An effect starts on a render thread, which is still opening the
    stream when the stop begins."""

    slow_opens: SlowOpens
    render_thread: threading.Thread

    @override
    async def when_started(self) -> None:
        self.slow_opens.blocking = True
        self.render_thread = threading.Thread(
            target=self.audio_service.subscribe,
            args=(an_effect_callback,),
            daemon=True,
        )
        self.render_thread.start()
        assert self.slow_opens.opening.wait(timeout=5)
        threading.Timer(OPEN_TAKES, self.slow_opens.let_go.set).start()


class CoreOpeningForAnEffectThatLeft(StartedCore):
    """An executor thread is still opening the stream when the stop begins,
    and the effect it opens for has left."""

    slow_opens: SlowOpens

    @override
    async def when_started(self) -> None:
        self.slow_opens.blocking = True
        self.loop.run_in_executor(
            self.thread_executor, self.audio_service.subscribe, an_effect_callback
        )
        assert self.slow_opens.opening.wait(timeout=5)
        self.audio_service.unsubscribe(an_effect_callback)
        threading.Timer(OPEN_TAKES, self.slow_opens.let_go.set).start()


@pytest.fixture
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Where the cores find their config. They open no port, look for no
    device and watch no desktop."""
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    http = MagicMock(start=AsyncMock(), stop=AsyncMock())
    monkeypatch.setattr("ledfx.core.HttpServer", MagicMock(return_value=http))
    for name in (
        "init_image_cache",
        "SMTCNowPlayingProvider",
        "MPRISNowPlayingProvider",
        "ZeroConfRunner",
        # The sources are shared by every test.
        "register_enum_source",
    ):
        monkeypatch.setattr(f"ledfx.core.{name}", MagicMock())
    # Without one, as where the platform has none, the stop is at its
    # shortest: it may reach the executor before the shutdown event's
    # listeners have run.
    monkeypatch.setattr("ledfx.core.create_monitor", MagicMock(return_value=None))
    return tmp_path


def configure(config_dir: Path, always_on: bool, audio: AudioConfig) -> None:
    write_config(
        config_dir,
        {
            "sendspin_always_on": always_on,
            "scan_on_startup": False,
            "audio": audio.model_dump(),
        },
    )


def run(core: LedFxCore) -> int | None:
    """Start the core and run it until it has stopped, as entry_point does."""
    try:
        return core.start()
    finally:
        core.loop.close()
        asyncio.set_event_loop(None)


@pytest.mark.skipif(
    not SENDSPIN_AVAILABLE, reason="Sendspin needs Python 3.12+ and aiosendspin"
)
def test_an_always_on_stream_opens_again_after_a_restart(
    opens: SlowOpens, config_dir: Path
) -> None:
    configure(config_dir, always_on=True, audio=SENDSPIN)
    first = StartedCore(str(config_dir), offline_mode=True)
    assert run(first) == RESTART
    assert first.was_playing
    assert not AudioInputSource.stream_active()

    second = StartedCore(str(config_dir), offline_mode=True)
    second.exit_with = QUIT
    assert run(second) == QUIT

    assert second.was_playing
    assert len(opens.devices) == 2


def test_an_effect_hears_audio_again_after_a_restart(
    opens: SlowOpens, config_dir: Path
) -> None:
    configure(config_dir, always_on=False, audio=MICROPHONE)
    assert run(CoreWithAnEffect(str(config_dir), offline_mode=True)) == RESTART
    assert not AudioInputSource.stream_active()

    second = CoreWithAnEffect(str(config_dir), offline_mode=True)
    second.exit_with = QUIT
    assert run(second) == QUIT

    assert second.was_playing
    assert len(opens.devices) == 2


def test_a_stop_waits_for_an_open_on_a_render_thread_and_closes_the_stream(
    opens: SlowOpens, config_dir: Path
) -> None:
    """Before, the open finished after the stop, and left its stream open
    for the new core to find."""
    configure(config_dir, always_on=False, audio=MICROPHONE)
    core = CoreOpeningOffTheLoop(str(config_dir), offline_mode=True)
    core.slow_opens = opens

    assert run(core) == RESTART
    finished_before_the_stop = opens.let_go.is_set()
    core.render_thread.join(timeout=5)

    assert finished_before_the_stop
    assert len(opens.devices) == 1
    assert not AudioInputSource.stream_active()


def test_a_stream_opened_during_a_stop_asks_nothing_of_the_executor(
    opens: SlowOpens, config_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The executor is already shutting down when the open ends. Before,
    the idle check after it failed with "cannot schedule new futures after
    shutdown", and the stream stayed open."""
    configure(config_dir, always_on=False, audio=MICROPHONE)
    core = CoreOpeningForAnEffectThatLeft(str(config_dir), offline_mode=True)
    core.slow_opens = opens

    with caplog.at_level(logging.ERROR):
        assert run(core) == RESTART

    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR] == []
    assert not AudioInputSource.stream_active()


# ---- a driver that hangs: the stop goes on, and the next core keeps its stream ----


class Hang:
    """A driver call that hangs until the test lets it go, and may then fail."""

    def __init__(self) -> None:
        self.began = threading.Event()
        self.let_go = threading.Event()
        self.ended = threading.Event()
        self.fails = False

    def __call__(self) -> None:
        self.began.set()
        self.let_go.wait(timeout=10)
        self.ended.set()
        if self.fails:
            raise OSError("the driver gave up")


def stop_audio(core: MagicMock) -> None:
    """What a stop does to the audio stream."""
    core.stopping = True
    asyncio.run(core.audio_service.close())


@pytest.fixture
def short_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ledfx.effects.audio.SHUTDOWN_CLOSE_SECONDS", 0.05)


class CoreWhoseCloseHangs(CoreWithAnEffect):
    """The driver hangs as the stop closes the effect's stream."""

    hang: Hang

    @override
    async def when_started(self) -> None:
        await super().when_started()
        stream = AudioInputSource._stream
        assert isinstance(stream, MagicMock)
        stream.close.side_effect = self.hang


class CoreWhoseIdleCloseHangs(CoreWhoseCloseHangs):
    """The driver already hangs when the stop begins: the effect has left,
    and the idle stop is closing its stream."""

    @override
    async def when_started(self) -> None:
        await super().when_started()
        self.audio_service.unsubscribe(an_effect_callback)
        assert await asyncio.to_thread(self.hang.began.wait, 5)


@pytest.mark.usefixtures("opens", "short_wait")
@pytest.mark.parametrize("a_core", [CoreWhoseCloseHangs, CoreWhoseIdleCloseHangs])
def test_a_stop_does_not_wait_forever_for_a_close_that_hangs(
    config_dir: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    a_core: type[CoreWhoseCloseHangs],
) -> None:
    """Neither for the close itself nor again for the executor."""
    monkeypatch.setattr("ledfx.effects.audio.STREAM_IDLE_SECONDS", 0.0)
    configure(config_dir, always_on=False, audio=MICROPHONE)
    core = a_core(str(config_dir), offline_mode=True)
    core.hang = Hang()

    assert run(core) == RESTART
    still_hanging = core.hang.began.is_set() and not core.hang.ended.is_set()
    core.hang.let_go.set()

    assert still_hanging
    assert "The audio stream is still busy" in caplog.text


needs_sendspin = pytest.mark.skipif(
    not SENDSPIN_AVAILABLE, reason="Sendspin needs Python 3.12+ and aiosendspin"
)


class StreamsInOrder:
    """Stands in for SendspinAudioStream: a stream of its own for each open.
    The first hangs, while it is made or while it starts."""

    def __init__(self, hang: Hang, hangs_in: str) -> None:
        self.hang = hang
        self.hangs_in = hangs_in
        self.made: list[MagicMock] = []

    def __call__(self, *args: object, **kwargs: object) -> MagicMock:
        stream = MagicMock()
        first = not self.hang.began.is_set()
        if first and self.hangs_in == "start":
            stream.start.side_effect = self.hang
        elif first:
            self.hang()
        self.made.append(stream)
        return stream


@needs_sendspin
@pytest.mark.usefixtures("short_wait")
def test_an_open_that_fails_after_its_core_leaves_the_next_cores_stream_alone(
    streams: MagicMock,
) -> None:
    """The retries after a failed open close the stream first, and at the
    end too."""
    hang = Hang()
    hang.fails = True
    opened = StreamsInOrder(hang, "start")
    streams.side_effect = opened
    old_core = make_core(always_on=False)
    render_thread = threading.Thread(
        target=old_core.audio_service.subscribe,
        args=(an_effect_callback,),
        daemon=True,
    )
    render_thread.start()
    assert hang.began.wait(timeout=5)
    stop_audio(old_core)

    new_core = make_core(always_on=False)
    new_core.audio_service.subscribe(an_effect_callback)
    new_stream = AudioInputSource._stream
    hang.let_go.set()
    render_thread.join(timeout=5)

    assert isinstance(new_stream, MagicMock)
    new_stream.close.assert_not_called()
    assert AudioInputSource._stream is new_stream
    assert len(opened.made) == 2


@needs_sendspin
@pytest.mark.usefixtures("short_wait")
@pytest.mark.parametrize("hangs_in", ["the constructor", "start"])
def test_an_open_that_outlives_its_core_leaves_the_next_cores_stream_alone(
    streams: MagicMock, hangs_in: str
) -> None:
    """The stop gave up waiting for the old core's open. It ends once the
    new core has opened its own stream."""
    hang = Hang()
    opened = StreamsInOrder(hang, hangs_in)
    streams.side_effect = opened
    old_core = make_core(always_on=False)
    render_thread = threading.Thread(
        target=old_core.audio_service.subscribe,
        args=(an_effect_callback,),
        daemon=True,
    )
    render_thread.start()
    assert hang.began.wait(timeout=5)
    stop_audio(old_core)

    new_core = make_core(always_on=False)
    new_core.audio_service.subscribe(an_effect_callback)
    new_stream = AudioInputSource._stream
    hang.let_go.set()
    render_thread.join(timeout=5)

    assert isinstance(new_stream, MagicMock)
    new_stream.close.assert_not_called()
    assert AudioInputSource._stream is new_stream
    assert AudioInputSource.stream_active()
    [old_stream] = [stream for stream in opened.made if stream is not new_stream]
    old_stream.close.assert_called_once_with()


@needs_sendspin
def test_nothing_opens_a_stream_once_ledfx_stops(streams: MagicMock) -> None:
    core = make_core(always_on=False)
    core.stopping = True

    core.audio_service.subscribe(an_effect_callback)

    source = core.audio_service.source
    assert source is not None
    assert not source.wants_stream()
    streams.assert_not_called()


@needs_sendspin
@pytest.mark.usefixtures("short_wait")
def test_an_open_that_outlives_its_core_leaves_the_next_cores_device_alone(
    streams: MagicMock,
) -> None:
    """Both cores share the name of the device in use, which a hotplug
    recovers the stream by."""
    hang = Hang()
    streams.side_effect = StreamsInOrder(hang, "start")
    old_core = make_core(always_on=False)
    render_thread = threading.Thread(
        target=old_core.audio_service.subscribe,
        args=(an_effect_callback,),
        daemon=True,
    )
    render_thread.start()
    assert hang.began.wait(timeout=5)
    stop_audio(old_core)

    new_core = make_core(always_on=False)
    new_core.audio_service.apply_audio_config(
        AudioConfig(audio_device=1, audio_device_name="SENDSPIN: kitchen")
    )
    new_core.audio_service.subscribe(an_effect_callback)
    old_core.config_store.request_save.reset_mock()
    hang.let_go.set()
    render_thread.join(timeout=5)

    assert AudioInputSource.active_device_name() == "SENDSPIN: kitchen"
    # Its config is the old one: a save would replace the next core's.
    old_core.config_store.request_save.assert_not_called()
