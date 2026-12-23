"""A WLED's HTTP answers, without a network."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Protocol

import aiohttp
import requests


class Get(Protocol):
    """What the WLED answers: a blocking function, like requests.get."""

    def __call__(self, url: str, *, timeout: float) -> requests.Response: ...


def http_answered_by(
    get: Get,
) -> Callable[..., Awaitable[tuple[int, bytes]]]:
    """Patch ledfx.utils.WLED._http with this."""

    async def http(
        method: str,
        url: str,
        timeout: float,
        sent: object = None,
        form: object = None,
    ) -> tuple[int, bytes]:
        assert method == "GET"
        assert (sent, form) == (None, None)
        try:
            reply = await asyncio.to_thread(get, url, timeout=timeout)
        except requests.RequestException as error:
            raise aiohttp.ClientError(str(error)) from error
        return reply.status_code, reply.content

    return http
