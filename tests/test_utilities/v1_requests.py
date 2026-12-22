"""Requests to v1's endpoints without a server."""

import json
from unittest.mock import AsyncMock, MagicMock

from aiohttp import web

from ledfx.api import RestEndpoint


def v1_request(method: str, body: object = None, raw: str | None = None) -> MagicMock:
    """A request with body as its JSON, or raw as text that is no JSON."""
    request = MagicMock(spec=web.Request, method=method, path="/api/test")
    request.headers = dict[str, str]()
    request.has_body = True
    request.content_type = "application/json"
    if raw is None:
        request.json = AsyncMock(return_value=body)
    else:
        request.json = AsyncMock(side_effect=json.JSONDecodeError("bad", raw, 0))
        request.text = AsyncMock(return_value=raw)
    return request


async def call_v1(
    endpoint: RestEndpoint,
    method: str,
    body: object = None,
    raw: str | None = None,
    **match_info: str,
):
    """The status and the JSON of the answer. It goes through
    RestEndpoint.handler, like a real request."""
    request = v1_request(method, body, raw)
    request.match_info = match_info
    response = await endpoint.handler(request)
    return response.status, json.loads(response.text or "")


def v1_reason(answer: dict[str, dict[str, str]]) -> str:
    """The text that v1 shows the user."""
    return answer["payload"]["reason"]
