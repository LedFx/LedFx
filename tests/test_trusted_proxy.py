"""The second port, for a server with a login of its own that shows LedFx's page."""

import asyncio
import contextlib
import sys
from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import aiohttp
import pytest

import ledfx.__main__ as cli
from ledfx.api.origin_policy import TrustedProxy
from ledfx.configuration.models import LedFxConfig
from ledfx.http_manager import HttpServer
from tests.test_utilities.ports import port_of_its_own

# A name that LedFx can't know, as people have one for their Home Assistant.
REMOTE_NAME = "home.example.org"


@contextlib.asynccontextmanager
async def ledfx_behind(proxy_address: str) -> AsyncIterator[HttpServer]:
    core = MagicMock(icon=None, loop=asyncio.get_running_loop(), config=LedFxConfig())
    proxy = TrustedProxy(proxy_address, port_of_its_own())
    server = HttpServer(core, "127.0.0.1", port_of_its_own(), 0, proxy)
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


async def status_at(port: int, headers: dict[str, str], method: str = "GET") -> int:
    async with (
        aiohttp.ClientSession() as session,
        session.request(
            method, f"http://127.0.0.1:{port}/no-such-page", headers=headers
        ) as response,
    ):
        return response.status


async def test_the_proxy_may_come_with_any_name_on_its_port_only() -> None:
    async with ledfx_behind("127.0.0.1") as server:
        assert server.proxy is not None
        headers = {"Host": REMOTE_NAME}

        assert await status_at(server.proxy.port, headers) == 404
        assert await status_at(server.port, headers) == 403


async def test_nobody_else_is_served_on_the_proxys_port() -> None:
    async with ledfx_behind("192.0.2.2") as server:
        assert server.proxy is not None
        local = {"Host": "localhost"}

        assert await status_at(server.proxy.port, local) == 403
        assert await status_at(server.port, local) == 404


async def test_another_site_is_refused_through_the_proxy_too() -> None:
    async with ledfx_behind("127.0.0.1") as server:
        assert server.proxy is not None
        port = server.proxy.port
        own = {"Host": REMOTE_NAME, "Origin": f"https://{REMOTE_NAME}"}
        other = {"Host": REMOTE_NAME, "Origin": "https://evil.example"}

        assert await status_at(port, own, "POST") == 404
        assert await status_at(port, other, "POST") == 403


@pytest.mark.parametrize(
    "options",
    [
        ["--trusted-proxy", "192.0.2.2"],
        ["--proxy-port", "8099"],
        ["--trusted-proxy", "", "--proxy-port", "8099"],
        ["--trusted-proxy", "home.example.org", "--proxy-port", "8099"],
        ["--trusted-proxy", "0.0.0.0/0", "--proxy-port", "8099"],
        ["--trusted-proxy", "192.0.2.0/24", "--proxy-port", "8099"],
        ["--trusted-proxy", "0.0.0.0", "--proxy-port", "8099"],
        ["--trusted-proxy", "::", "--proxy-port", "8099"],
        ["--trusted-proxy", "::ffff:0.0.0.0", "--proxy-port", "8099"],
        ["--trusted-proxy", "255.255.255.255", "--proxy-port", "8099"],
        ["--trusted-proxy", "fe80::1%eth0", "--proxy-port", "8099"],
        ["--trusted-proxy", "192.0.2.2", "--proxy-port", "0"],
        ["--trusted-proxy", "192.0.2.2", "--proxy-port", "65536"],
        ["--trusted-proxy", "192.0.2.2", "--proxy-port", "-1"],
    ],
)
def test_ledfx_does_not_start_without_the_address_of_one_proxy(
    monkeypatch: pytest.MonkeyPatch, options: list[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["ledfx", *options])
    with pytest.raises(SystemExit) as stopped:
        cli.parse_args()
    assert stopped.value.code == 2


@pytest.mark.parametrize(
    ("given", "address"),
    [("2001:DB8:0::2", "2001:db8::2"), ("::ffff:192.0.2.2", "192.0.2.2")],
)
def test_the_proxys_address_is_written_as_a_client_has_it(
    monkeypatch: pytest.MonkeyPatch, given: str, address: str
) -> None:
    options = ["--trusted-proxy", given, "--proxy-port", "8099"]
    monkeypatch.setattr(sys, "argv", ["ledfx", *options])
    assert cli.parse_args().trusted_proxy == address


async def test_ledfx_stops_when_the_proxy_gets_its_usual_port() -> None:
    """With an IPv6 proxy the system would open the same port a second time."""
    core = MagicMock(icon=None, loop=asyncio.get_running_loop(), config=LedFxConfig())
    port = port_of_its_own()
    server = HttpServer(core, "127.0.0.1", port, 0, TrustedProxy("2001:db8::2", port))
    await server.start()
    try:
        core.stop.assert_called_once_with(1)
    finally:
        await server.stop()
