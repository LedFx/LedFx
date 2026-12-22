"""Long work on the event loop, in turns with everything else that runs on it."""

import asyncio
import time
from collections.abc import AsyncIterator, Iterable
from typing import TypeVar

# How long the loop waits for one turn, and for the item that ends it.
TURN_S = 0.005

T = TypeVar("T")


async def in_turns(items: Iterable[T]) -> AsyncIterator[T]:
    """items, for work on each that takes long for all of them together. The
    rest of LedFx can change anything between two of them."""
    began = time.perf_counter()
    for item in items:
        if time.perf_counter() - began >= TURN_S:
            await asyncio.sleep(0)
            began = time.perf_counter()
        yield item
