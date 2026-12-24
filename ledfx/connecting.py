"""Staying connected to another program, such as Soloist or QLC+."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import NoReturn


async def stay_connected(
    connection: Callable[[], Awaitable[None]],
    ended: Callable[[Exception | None], None],
    *,
    failures: tuple[type[Exception], ...],
    retry_after: float,
) -> NoReturn:
    """Connect, and again retry_after seconds after each end, until cancelled.

    connection connects, and returns once the connection has ended. ended hears of
    that at once, with None, or with the one of failures that connection raised. Any
    other error is a bug, and goes to the caller."""
    while True:
        failure = None
        try:
            await connection()
        except failures as error:
            failure = error
        ended(failure)
        await asyncio.sleep(retry_after)
