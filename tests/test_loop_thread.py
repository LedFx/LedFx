import asyncio
import threading
from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from ledfx.loop_thread import assert_loop_thread, call_on_loop, on_loop_thread


class LoopInThread:
    """An event loop running on a thread of its own."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="test loop")


@contextmanager
def loop_running_in_another_thread() -> Iterator[LoopInThread]:
    """Run a new event loop on its own thread until the block ends."""
    running = LoopInThread()
    started = threading.Event()
    running.loop.call_soon(started.set)
    running.thread.start()
    assert started.wait(timeout=5)
    try:
        yield running
    finally:
        running.loop.call_soon_threadsafe(running.loop.stop)
        running.thread.join(timeout=5)
        running.loop.close()


def test_assert_loop_thread_raises_off_the_running_loop() -> None:
    with (
        loop_running_in_another_thread() as running,
        pytest.raises(RuntimeError, match="event loop thread"),
    ):
        assert_loop_thread(running.loop)


async def test_assert_loop_thread_raises_on_another_running_loop() -> None:
    # The caller runs a loop of its own (as the Sendspin thread does).
    with (
        loop_running_in_another_thread() as running,
        pytest.raises(RuntimeError, match="event loop thread"),
    ):
        assert_loop_thread(running.loop)


async def test_assert_loop_thread_passes_on_the_loop() -> None:
    assert_loop_thread(asyncio.get_running_loop())


def test_assert_loop_thread_does_nothing_without_a_running_loop() -> None:
    loop_not_started = asyncio.new_event_loop()
    try:
        assert_loop_thread(loop_not_started)
    finally:
        loop_not_started.close()
    assert_loop_thread(loop_not_started)  # closed
    assert_loop_thread(None)  # no loop attached yet


async def test_on_loop_thread_tells_the_loop_thread_apart() -> None:
    assert on_loop_thread(asyncio.get_running_loop())
    with loop_running_in_another_thread() as running:
        assert not on_loop_thread(running.loop)


def test_call_on_loop_runs_the_call_on_the_loop_thread() -> None:
    called_on_threads: list[int | None] = []
    delivered = threading.Event()

    def record_thread(label: str) -> None:
        assert label == "hello"
        called_on_threads.append(threading.get_ident())
        delivered.set()

    with loop_running_in_another_thread() as running:
        call_on_loop(running.loop, record_thread, "hello")
        assert delivered.wait(timeout=5)
        loop_thread_id = running.thread.ident
    assert called_on_threads == [loop_thread_id]


async def test_call_on_loop_from_the_loop_runs_later_not_inline() -> None:
    calls: list[str] = []
    call_on_loop(asyncio.get_running_loop(), calls.append, "ran")
    assert calls == []  # never inside the caller
    await asyncio.sleep(0)
    assert calls == ["ran"]


def test_call_on_loop_drops_the_call_when_the_loop_is_closed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    closed_loop = asyncio.new_event_loop()
    closed_loop.close()
    calls: list[str] = []
    with caplog.at_level("DEBUG", logger="ledfx.loop_thread"):
        call_on_loop(closed_loop, calls.append, "ran")
    assert calls == []
    assert any("Event loop closed" in record.getMessage() for record in caplog.records)
