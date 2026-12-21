"""Shared by the route tests: the core behind v2_client, what it told its
listeners, and a typed check of Problem responses."""

from typing import NotRequired, TypedDict
from unittest.mock import MagicMock

from aiohttp import web
from aiohttp.client import ClientResponse
from aiohttp.test_utils import TestClient

from ledfx.api.v2.core.binding import LEDFX_KEY
from ledfx.api.v2.core.problem import PROBLEM_MEDIA_TYPE, PROBLEM_PREFIX
from ledfx.events import Event

Client = TestClient[web.Request, web.Application]
V = "/api/v2/virtuals"
BIRD = f"{V}/dj%20bird"  # the seeded virtual whose id has a space


class ProblemErrorJson(TypedDict):
    loc: list[str | int]
    msg: str
    type: str


class InUseByJson(TypedDict):
    kind: str
    id: str


class ProblemJson(TypedDict):
    type: str
    title: str
    status: int
    detail: str
    instance: str
    errors: NotRequired[list[ProblemErrorJson]]
    in_use_by: NotRequired[InUseByJson]


class EffectJson(TypedDict):
    """An effect as the routes show it (EffectState_<type> or UnknownPlugin)."""

    type: str
    config: dict[str, object]
    available: NotRequired[bool]


def core_of(client: Client) -> MagicMock:
    """The running_core() behind the client (the module's v2_ledfx)."""
    core = client.app[LEDFX_KEY]
    assert isinstance(core, MagicMock)
    return core


async def expect_problem(resp: ClientResponse, status: int, suffix: str) -> ProblemJson:
    assert resp.status == status, await resp.text()
    assert resp.content_type == PROBLEM_MEDIA_TYPE
    body: ProblemJson = await resp.json()
    assert body["type"] == PROBLEM_PREFIX + suffix
    return body


def told(client: Client) -> list[tuple[object, ...]]:
    """What the manager told the listeners: resource, id and change."""
    events = [c.args[0] for c in core_of(client).events.fire_event.call_args_list]
    return [
        (event.resource, event.id, event.change)
        for event in events
        if event.event_type == Event.RESOURCE_CHANGED
    ]
