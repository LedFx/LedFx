"""LiveRouter: a message model and its handler become the websocket's messages."""

from collections.abc import Callable
from typing import Literal

import pytest
from aiohttp import web

from ledfx.api.v2.core.binding import BuildError, LedFxDep
from ledfx.api.v2.core.live import (
    LiveMessages,
    LiveRouter,
)
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.core.problem import ProblemError, problem_for
from ledfx.api.v2.models.live import ClientMessage, Ok, ServerMessage


class Ping(ClientMessage):
    type: Literal["ping"]
    word: str = "hello"


class OtherPing(ClientMessage):
    type: Literal["ping"]


class NoType(ClientMessage):
    pass


def ping(message: Ping, connection: Connection, ledfx: LedFxDep) -> Ok:
    """Say hello."""
    return Ok(id=message.id)


def routed(*handlers: Callable[..., ServerMessage | None]) -> LiveRouter:
    router = LiveRouter(tag="toys")
    for handler in handlers:
        router.on()(handler)
    return router


def test_a_message_is_checked_against_the_model_of_its_type() -> None:
    message = LiveMessages([routed(ping)]).parse('{"type": "ping", "id": 7}')
    assert message == Ping(type="ping", id=7)


@pytest.mark.parametrize(
    ("text", "status", "loc"),
    [
        ("{", 400, None),
        ('{"type": "ping", "id": NaN}', 400, None),
        ("[]", 422, []),
        ('{"id": 1}', 422, ["type"]),
        ('{"type": ["ping"], "id": 1}', 422, ["type"]),
        ('{"type": "pong", "id": 1}', 422, ["type"]),
        ('{"type": "ping"}', 422, ["id"]),
        ('{"type": "ping", "id": "1"}', 422, ["id"]),
        ('{"type": "ping", "id": true}', 422, ["id"]),
        ('{"type": "ping", "id": -1}', 422, ["id"]),
        ('{"type": "ping", "id": 4294967296}', 422, ["id"]),
        ('{"type": "ping", "id": 1, "loud": 1}', 422, ["loud"]),
    ],
)
def test_a_message_that_is_not_valid_is_a_problem(
    text: str, status: int, loc: list[str] | None
) -> None:
    with pytest.raises(ProblemError) as refused:
        LiveMessages([routed(ping)]).parse(text)
    assert refused.value.status == status
    errors = refused.value.errors
    assert (None if errors is None else errors[0].loc) == loc


def test_an_unknown_type_says_which_there_are() -> None:
    with pytest.raises(ProblemError) as refused:
        LiveMessages([routed(ping)]).parse('{"type": "pong", "id": 1}')
    [error] = refused.value.errors or []
    assert (error.type, error.params) == ("message_type_unknown", {"types": "ping"})


def test_a_message_over_64_kb_is_too_large() -> None:
    text = '{"type": "ping", "id": 1, "word": "' + "x" * 65_536 + '"}'
    with pytest.raises(ProblemError) as refused:
        LiveMessages([routed(ping)]).parse(text)
    assert refused.value.status == 413
    too_large_body = web.HTTPRequestEntityTooLarge(max_size=1, actual_size=2)
    assert refused.value.title == "Too large"
    assert problem_for(too_large_body, "req-1").title == "Too large"


def test_a_type_has_one_handler() -> None:
    def other(message: OtherPing, connection: Connection) -> Ok:
        return Ok(id=message.id)

    with pytest.raises(BuildError, match="'ping' is handled by ping and other"):
        LiveMessages([routed(ping), routed(other)])


def _no_message(connection: Connection) -> Ok:
    return Ok(id=1)


def _no_type(message: NoType) -> Ok:
    return Ok(id=1)


def _string_annotation(message: "Ping") -> Ok:
    return Ok(id=1)


def _unknown_parameter(message: Ping, limit: int) -> Ok:
    return Ok(id=1)


def _no_return(message: Ping):
    return Ok(id=1)


async def _coroutine(message: Ping) -> Ok:
    return Ok(id=1)


@pytest.mark.parametrize(
    ("handler", "reason"),
    [
        (_no_message, "takes no ClientMessage"),
        (_no_type, "needs a type"),
        (_string_annotation, "'message' needs a type annotation"),
        (_unknown_parameter, "cannot bind 'limit'"),
        (_no_return, "must return a ServerMessage or None"),
        (_coroutine, "must not be a coroutine"),
    ],
)
def test_a_handler_that_cannot_be_bound_stops_the_build(
    handler: Callable[..., Ok], reason: str
) -> None:
    with pytest.raises(BuildError, match=reason):
        LiveMessages([routed(handler)])
