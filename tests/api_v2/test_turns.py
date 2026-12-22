"""Long work that lets the event loop run on."""

import asyncio

import pytest
from pydantic import TypeAdapter

from ledfx.api.v2.core import turns
from ledfx.api.v2.core.encode import encode, encode_in_turns
from ledfx.api.v2.core.turns import in_turns


async def test_the_loop_runs_on_between_two_turns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(turns, "TURN_S", 0.0)
    order: list[object] = []
    asyncio.get_running_loop().call_soon(order.append, "another")
    async for item in in_turns([1, 2]):
        order.append(item)
    assert order.index("another") < order.index(2)


async def test_short_work_takes_one_turn() -> None:
    order: list[object] = []
    asyncio.get_running_loop().call_soon(order.append, "another")
    async for item in in_turns([1, 2]):
        order.append(item)
    assert order == [1, 2]


@pytest.mark.parametrize("value", [[], [1], [1, 2, 3]])
async def test_a_list_encoded_in_turns_is_the_same_text(value: list[int]) -> None:
    adapter = TypeAdapter[object](list[int])
    assert await encode_in_turns(adapter, value) == encode(adapter, value)
