"""Getting covers from their addresses, for every source that has one."""

import asyncio
from collections.abc import Callable
from functools import partial
from time import monotonic

from ledfx.loop_thread import on_a_daemon_thread

# Gets a cover's bytes and content type, or (None, None) when it can't. It blocks, and
# has a time limit of its own.
Download = Callable[[str], tuple[bytes, str] | tuple[None, None]]

# How long an address is left alone after it failed: twice as long each time.
_FIRST_WAIT_S = 5.0
_LONGEST_WAIT_S = 300.0
_MOST_FAILURES = 32


class CoverDownloads:
    """One download at a time, and none of an address that failed just now: a source can
    tell the same address many times a second. Loop only."""

    def __init__(self) -> None:
        self._running: asyncio.Task[tuple[bytes, str] | None] | None = None
        # When each address that failed may be tried again, and how long that wait is.
        self._failures: dict[str, tuple[float, float]] = {}

    async def get(self, url: str, download: Download) -> tuple[bytes, str] | None:
        """None when it failed, or when its next try isn't due yet."""
        # A cancelled caller can't stop the download, which is in a thread. So the next
        # one waits for that, for as long as its time limit at most.
        while self._running is not None and not self._running.done():
            await asyncio.shield(self._running)
        if self.has_to_wait(url):
            return None
        self._running = asyncio.create_task(self._get(url, download))
        return await asyncio.shield(self._running)

    async def _get(self, url: str, download: Download) -> tuple[bytes, str] | None:
        failures = self._failures
        data, content_type = await on_a_daemon_thread(
            partial(download, url), "Cover download"
        )
        if data and content_type is not None:
            return data, content_type
        if failures is self._failures:  # else they were forgotten meanwhile
            self.failed(url)
        return None

    def has_to_wait(self, url: str) -> bool:
        """It failed, and its next try isn't due yet."""
        return self.seconds_to_wait(url) > 0

    def seconds_to_wait(self, url: str) -> float:
        may_try_at, _ = self._failures.get(url, (0, 0))
        return max(0, may_try_at - monotonic())

    def failed(self, url: str) -> None:
        """Also for a cover that was downloaded, and is no use."""
        _, last_wait = self._failures.pop(url, (0, _FIRST_WAIT_S / 2))
        wait = min(_LONGEST_WAIT_S, last_wait * 2)
        if len(self._failures) >= _MOST_FAILURES:
            del self._failures[next(iter(self._failures))]
        self._failures[url] = (monotonic() + wait, wait)

    def worked(self, url: str) -> None:
        self._failures.pop(url, None)

    def forget_failures(self) -> None:
        """The source connects anew: each address gets another chance."""
        self._failures = {}
