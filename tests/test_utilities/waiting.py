"""Waiting for what a timer, a thread or another connection does."""

import asyncio
from collections.abc import Callable

# More than a busy machine needs. A test whose condition comes true doesn't wait
# it out.
TIMEOUT_S = 15


async def until(condition: Callable[[], object]) -> None:
    """Wait until condition() is true. After a fixed sleep it may not be yet: on a
    busy machine a timer of 0.25 s has fired once in 0.9 s."""
    async with asyncio.timeout(TIMEOUT_S):
        while not condition():
            await asyncio.sleep(0.005)
