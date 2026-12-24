"""Connecting again each time a connection ended or failed (ledfx.connecting)."""

import asyncio
from collections.abc import Callable
from unittest.mock import AsyncMock

import pytest

from ledfx.connecting import stay_connected


async def ends_of(
    connection: Callable[[], object], number: int, retry_after: float = 0
) -> list[Exception | None]:
    """How the first connections ended, while it stays connected."""
    ends: list[Exception | None] = []
    enough = asyncio.Event()

    def ended(error: Exception | None) -> None:
        ends.append(error)
        if len(ends) == number:
            enough.set()

    staying = asyncio.create_task(
        stay_connected(
            AsyncMock(side_effect=connection),
            ended,
            failures=(ConnectionError, TimeoutError),
            retry_after=retry_after,
        )
    )
    async with asyncio.timeout(5):
        await enough.wait()
    staying.cancel()
    await asyncio.wait([staying])
    assert staying.cancelled()
    return ends


async def test_it_connects_again_after_a_failure_and_after_an_end() -> None:
    refused, too_slow = ConnectionRefusedError(), TimeoutError()
    outcomes = iter([refused, too_slow, None, refused])

    def connection() -> None:
        if error := next(outcomes):
            raise error

    assert await ends_of(connection, 4) == [refused, too_slow, None, refused]


async def test_it_says_that_it_ended_before_it_waits() -> None:
    """People see at once that the connection is gone."""
    assert await ends_of(lambda: None, 1, retry_after=3600) == [None]


async def test_it_waits_before_it_connects_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        if len(waits) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr("ledfx.connecting.asyncio.sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await stay_connected(AsyncMock(), lambda _: None, failures=(), retry_after=5)
    assert waits == [5, 5]


async def test_an_error_that_nobody_expected_ends_it() -> None:
    told: list[Exception | None] = []
    with pytest.raises(KeyError):
        await stay_connected(
            AsyncMock(side_effect=KeyError("bug")),
            told.append,
            failures=(TimeoutError,),
            retry_after=0,
        )
    assert told == []
