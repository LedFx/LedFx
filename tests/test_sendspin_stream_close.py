"""How a connection to a Sendspin server ends, and what comes after it.

Closing the stream disconnects the Sendspin client, which tells the stream's
disconnect listener, as a server drop does. Only a drop is worth a warning
and a reconnect; a close LedFx asked for logs at debug (#2247).
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

pytest.importorskip("aiosendspin", exc_type=ImportError)

from tests.test_utilities.fake_sendspin import (
    PCM,
    PIECE,
    FakeServer,
    hurry_the_watchdog,
    new_stream,
    open_stream,
    wait_until,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> FakeServer:
    return FakeServer(monkeypatch)


def warnings_logged(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("ledfx.sendspin")
        and record.levelno >= logging.WARNING
    ]


class Reasons:
    """A silence observer that keeps what it is told."""

    def __init__(self) -> None:
        self.told: list[str] = []

    def report_source_silence(self, reason: str) -> None:
        self.told.append(reason)

    def report_source_unknown(self, reason: str) -> None:
        self.told.append(reason)


def test_a_close_ledfx_asks_for_logs_no_warning(
    server: FakeServer, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    reasons = Reasons()
    with open_stream(server, silence_observer=reasons):
        pass

    assert warnings_logged(caplog) == []
    assert reasons.told[-1] == "sendspin_disconnected"


def test_a_server_drop_still_warns_and_reconnects(
    server: FakeServer, caplog: pytest.LogCaptureFixture
) -> None:
    with open_stream(server):
        tasks = server.running_tasks()
        server.tell("disconnect")
        server.wait_until_connected()
        assert server.running_tasks() == tasks  # none is left of the first

    assert warnings_logged(caplog)


def test_a_failed_playback_reconnects(
    server: FakeServer,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The scheduler hands the received audio to LedFx. When it failed, the
    connection stayed up, and LedFx heard nothing until it was closed."""

    def fails() -> int:
        raise ValueError("no clock")

    with open_stream(server):
        server.send(0.5, PIECE, server.clock_us + 1_000_000)
        monkeypatch.setattr(server, "now_us", fails)
        server.wait_until_connected()

    assert "no clock" in caplog.text


def test_the_watchdog_leaves_the_wait_for_the_next_attempt_alone(
    server: FakeServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No audio comes then, but nothing is wrong with that."""

    def refuse() -> None:
        raise ConnectionError("gone")

    hurry_the_watchdog(monkeypatch, timeout=0.5)  # the wait is 1 second
    reasons = Reasons()
    with open_stream(server, silence_observer=reasons):
        server.answer = refuse
        server.send(0.5, PIECE, server.clock_us)
        server.tell("disconnect")
        wait_until(lambda: server.attempts == 2)

    assert "sendspin_audio_timeout" not in reasons.told


def test_audio_that_comes_while_the_connection_closes_starts_no_watchdog(
    server: FakeServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LedFx closes one that still works when its playback failed. The watchdog
    would end the wait for the next attempt, and with it the stream."""

    def fails() -> int:
        raise ValueError("no clock")

    def refuse() -> None:
        raise ConnectionError("gone")

    hurry_the_watchdog(monkeypatch, timeout=0.5)  # the first wait is 1 second
    reasons = Reasons()
    with open_stream(server, silence_observer=reasons):
        server.answer = refuse
        server.last_words = ("audio_chunk", server.clock_us, bytes(1600), PCM, 0)
        monkeypatch.setattr(server, "now_us", fails)
        wait_until(lambda: server.attempts == 3)

    assert "sendspin_audio_timeout" not in reasons.told


class FailsAtATimeout:
    """A silence observer that can't take what the watchdog tells it."""

    def report_source_silence(self, reason: str) -> None:
        if reason == "sendspin_audio_timeout":
            raise ValueError("no watchdog")

    def report_source_unknown(self, reason: str) -> None: ...


def test_a_stream_the_server_starts_too_late_does_not_end_ledfxs_wait(
    server: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The watchdog has nothing to end between two attempts."""

    def refuse() -> None:
        raise ConnectionError("gone")

    hurry_the_watchdog(monkeypatch)
    with open_stream(server):
        server.answer = refuse
        server.tell("disconnect")
        server.start_stream()  # in the wait of 1 second
        wait_until(lambda: server.attempts == 3)


def test_the_watchdog_leaves_a_paused_stream_alone(
    server: FakeServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Music Assistant ends the stream for a pause."""
    hurry_the_watchdog(monkeypatch, timeout=60)
    reasons = Reasons()
    with open_stream(server, silence_observer=reasons):
        server.start_stream()
        server.tell("stream_end", ["player"])
        hurry_the_watchdog(monkeypatch)
        time.sleep(0.3)  # 6 times as long as the watchdog waits
    assert "sendspin_audio_timeout" not in reasons.told


def test_a_failed_watchdog_is_logged_while_the_stream_plays(
    server: FakeServer,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Nothing awaits it. asyncio told of the failure only once the stream
    was closed, maybe days later."""
    hurry_the_watchdog(monkeypatch)
    with open_stream(server, silence_observer=FailsAtATimeout()):
        server.start_stream()
        wait_until(lambda: "no watchdog" in caplog.text)


def test_now_playing_gets_the_covers_and_is_cleared_on_a_disconnect(
    server: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    now_playing = MagicMock()
    monkeypatch.setattr(
        "ledfx.sendspin.stream.SendspinNowPlayingProvider",
        MagicMock(return_value=now_playing),
    )
    with open_stream(
        server, ledfx=SimpleNamespace(config_dir=None, quitting=True)
    ) as stream:
        server.tell("artwork", 0, b"cover")
        now_playing.on_artwork.assert_called_once_with(0, b"cover")
        server.set_playback_speed(1000)
        now_playing.on_metadata.assert_called_once()
        now_playing.clear.assert_not_called()

        server.tell("disconnect")
        server.wait_until_connected()
        now_playing.clear.assert_called_once_with()
        now_playing.stop.assert_not_called()

    stream.close()
    assert now_playing.stop.call_count == 2


class HurriedAsyncio(SimpleNamespace):
    """asyncio as the stream has it, with a clock of the test's and no long waits."""

    def __init__(self) -> None:
        names = [name for name in dir(asyncio) if name[0] != "_"]
        super().__init__(**{name: getattr(asyncio, name) for name in names})
        self.now = 0.0
        self.waits: list[float] = []  # those of a second or more
        self.get_running_loop = lambda: SimpleNamespace(time=lambda: self.now)
        self.sleep = self._sleep
        self.wait_for = self._wait_for

    async def _sleep(self, seconds: float) -> None:
        if seconds >= 1:
            self.waits.append(seconds)
        await asyncio.sleep(min(seconds, 0.005))

    async def _wait_for(self, it: Awaitable[object], timeout: float) -> object:
        return await asyncio.wait_for(it, min(timeout, 0.005))


def drop(server: FakeServer) -> None:
    server.tell("disconnect")


def leave_without_audio(server: FakeServer) -> None:
    """The watchdog ends the connection."""
    server.start_stream()


@pytest.mark.parametrize("end", [drop, leave_without_audio])
def test_the_wait_grows_until_a_connection_lasts(
    server: FakeServer,
    end: Callable[[FakeServer], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The third connection lasts a minute. It ends as the server goes, or as the
    watchdog cancels it. All other attempts fail: the fifth gets no answer, for
    longer than the longest wait, and the rest fail at once."""
    hurried = HurriedAsyncio()
    monkeypatch.setattr("ledfx.sendspin.stream.asyncio", hurried)
    hurry_the_watchdog(monkeypatch)

    def answer() -> None:
        if server.attempts == 5:
            hurried.now += 31
            raise TimeoutError
        if server.attempts != 3:
            raise ConnectionError("gone")

    server.answer = answer
    with open_stream(server):
        hurried.now += 60
        end(server)
        wait_until(lambda: len(hurried.waits) >= 9)

    assert hurried.waits[:9] == [1, 2, 1, 2, 4, 8, 16, 30, 30]


@pytest.mark.parametrize("while_it", ["waits", "connects"])
def test_a_close_ends_the_thread_at_once(server: FakeServer, while_it: str) -> None:
    """While it waits to try again, and in an attempt that gets no answer."""

    def refuse() -> None:
        raise ConnectionError("gone")

    if while_it == "waits":
        server.answer = refuse
    server.is_silent = True
    stream = new_stream()
    stream.start()
    if while_it == "waits":
        # Between two attempts there is no client.
        wait_until(lambda: server.attempts == 2 and stream._client is None)
    else:
        wait_until(lambda: server.attempts == 1)
    attempts = server.attempts

    began = time.monotonic()
    stream.close()

    # It stops the loop by force after 7 seconds.
    assert time.monotonic() - began < 7
    assert "Audio: Sendspin" not in [thread.name for thread in threading.enumerate()]
    assert server.attempts == attempts


def test_a_stream_can_be_opened_again(server: FakeServer) -> None:
    with open_stream(server) as stream:
        stream.close()
        stream.start()
        server.wait_until_connected()
