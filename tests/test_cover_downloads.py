"""Getting covers from their addresses (ledfx.nowplaying.cover_downloads)."""

import asyncio
import logging
import threading
import time
from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import pytest

from ledfx.errors import NotReady
from ledfx.messages import Message
from ledfx.nowplaying.cover_downloads import CoverDownloads

RED, BLUE = "http://music.test/red", "http://music.test/blue"
COVER = (b"a picture", "image/png")
NOT_THERE = NotReady(Message("gone", "Gone"))


def fails(_url: str) -> tuple[bytes, str]:
    raise NOT_THERE


class HeldDownload:
    """A download that ends when the test lets it. Use it in a `with`."""

    def __init__(self, outcome: tuple[bytes, str] | NotReady) -> None:
        self.asked_for: list[str] = []
        self._outcome = outcome
        self._loop = asyncio.get_running_loop()
        self._may_end = threading.Event()
        self._has_started = asyncio.Event()

    def __call__(self, url: str) -> tuple[bytes, str]:
        self.asked_for.append(url)
        self._loop.call_soon_threadsafe(self._has_started.set)
        assert self._may_end.wait(10)
        if isinstance(self._outcome, NotReady):
            raise self._outcome
        return self._outcome

    async def start(self, covers: CoverDownloads, url: str) -> asyncio.Task[object]:
        task: asyncio.Task[object] = asyncio.create_task(covers.get(url, self))
        async with asyncio.timeout(5):
            await self._has_started.wait()
        return task

    def end(self) -> None:
        self._may_end.set()


@pytest.fixture
def clock() -> Iterator[MagicMock]:
    with patch("ledfx.nowplaying.cover_downloads.monotonic", return_value=100) as clock:
        yield clock


async def test_it_gives_the_bytes_and_the_type_of_a_cover() -> None:
    assert await CoverDownloads().get(RED, lambda _: COVER) == COVER


async def test_the_next_download_starts_when_the_one_before_has_ended() -> None:
    """Also when nobody waits for that one any more: its thread goes on."""
    covers = CoverDownloads()
    download = HeldDownload(COVER)
    first = await download.start(covers, RED)
    first.cancel()
    second = asyncio.create_task(covers.get(BLUE, download))
    await asyncio.sleep(0.05)
    assert download.asked_for == [RED]

    download.end()
    assert await second == COVER
    assert download.asked_for == [RED, BLUE]


async def test_those_that_wait_do_not_start_together() -> None:
    covers = CoverDownloads()
    running = threading.Lock()

    def download(_: str) -> tuple[bytes, str]:
        assert running.acquire(blocking=False), "another one runs"
        time.sleep(0.02)
        running.release()
        return COVER

    assert (
        await asyncio.gather(
            *(covers.get(url, download) for url in (RED, BLUE, RED, BLUE))
        )
        == [COVER] * 4
    )


async def test_an_address_that_failed_is_left_alone_longer_each_time(
    clock: MagicMock,
) -> None:
    covers = CoverDownloads()
    download = MagicMock(side_effect=NOT_THERE)
    waits: list[int] = []
    for _ in range(4):
        assert await covers.get(RED, download) is None
        asked = download.call_count
        started = clock.return_value
        while covers.has_to_wait(RED):
            assert await covers.get(RED, download) is None
            clock.return_value += 1
        assert download.call_count == asked
        waits.append(clock.return_value - started)
    assert waits == [5, 60, 300, 300]


async def test_a_failure_holds_back_no_other_address(clock: MagicMock) -> None:
    covers = CoverDownloads()
    await covers.get(RED, fails)
    assert await covers.get(BLUE, lambda _: COVER) == COVER


async def test_a_picture_that_is_no_use_counts_as_a_failure(clock: MagicMock) -> None:
    covers = CoverDownloads()
    await covers.get(RED, lambda _: COVER)
    assert not covers.has_to_wait(RED)
    covers.failed(RED)
    assert covers.has_to_wait(RED)


async def test_the_wait_is_short_again_after_it_worked(clock: MagicMock) -> None:
    covers = CoverDownloads()
    covers.failed(RED)
    covers.failed(RED)
    covers.worked(RED)
    assert not covers.has_to_wait(RED)
    covers.failed(RED)
    clock.return_value += 5
    assert not covers.has_to_wait(RED)


async def test_a_failure_counts_also_when_nobody_waits_for_it() -> None:
    covers = CoverDownloads()
    download = HeldDownload(NOT_THERE)
    waiting = await download.start(covers, RED)
    waiting.cancel()
    download.end()
    assert await covers.get(BLUE, lambda _: COVER) == COVER
    assert covers.has_to_wait(RED)


async def test_a_failure_from_before_it_forgot_them_does_not_count() -> None:
    """The server connected again meanwhile, and may have the cover now."""
    covers = CoverDownloads()
    covers.failed(BLUE)
    download = HeldDownload(NOT_THERE)
    waiting = await download.start(covers, RED)
    covers.forget_failures()
    download.end()
    assert await waiting is None
    assert not covers.has_to_wait(RED)
    assert not covers.has_to_wait(BLUE)


async def test_it_remembers_the_latest_failures_only(clock: MagicMock) -> None:
    """A server can have a new address for each song."""
    covers = CoverDownloads()
    for number in range(33):
        covers.failed(str(number))
    assert not covers.has_to_wait("0")
    assert all(covers.has_to_wait(str(number)) for number in range(1, 33))


async def test_the_log_warns_once_of_a_cover_until_it_works_or_another_one_fails(
    clock: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    covers = CoverDownloads()

    async def warnings_of(url: str, tries: int) -> int:
        caplog.clear()
        for _ in range(tries):
            clock.return_value += 300
            assert await covers.get(url, fails) is None
        return sum(record.levelno >= logging.WARNING for record in caplog.records)

    assert await warnings_of(RED, tries=3) == 1
    covers.forget_failures()  # as after each loss of the connection
    assert await warnings_of(RED, tries=2) == 0
    assert await warnings_of(BLUE, tries=2) == 1
    covers.worked(BLUE)
    assert await warnings_of(BLUE, tries=2) == 1
