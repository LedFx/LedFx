"""Health check metadata must not determine whether HTTP can start."""

import ssl
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from urllib.request import Request

import pytest
from aiohttp import web

from ledfx.http_manager import HttpServer


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> HttpServer:
    """A server whose listeners bind nothing."""
    site = MagicMock(return_value=AsyncMock())
    monkeypatch.setattr("ledfx.http_manager.web.TCPSite", site)
    server = object.__new__(HttpServer)
    server.host = "0.0.0.0"
    server.port = server.port_s = 0
    return server


@pytest.mark.parametrize(
    ("bound", "written"),
    [
        (("0.0.0.0", 9876), "127.0.0.1:9876"),
        (("::", 9876, 0, 0), "[::1]:9876"),
        (("192.0.2.7", 9876), "192.0.2.7:9876"),
    ],
)
async def test_the_health_address_is_one_a_client_can_connect_to(
    server: HttpServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bound: tuple[str | int, ...],
    written: str,
) -> None:
    address = tmp_path / "address"
    monkeypatch.setenv("LEDFX_HTTP_ADDRESS_FILE", str(address))

    await server.start_tcpsite(MagicMock(spec=web.AppRunner, addresses=[bound]))

    assert address.read_text() == written


@pytest.mark.parametrize(
    ("host", "url"),
    [
        ("0.0.0.0", "http://localhost:8888"),
        ("192.0.2.7", "http://192.0.2.7:8888"),
        ("::", "http://[::1]:8888"),
        ("2001:db8::7", "http://[2001:db8::7]:8888"),
    ],
)
async def test_the_url_ledfx_tells_is_one_a_browser_can_open(
    server: HttpServer, host: str, url: str
) -> None:
    server.host = host
    server.port = 8888

    await server.start_tcpsite(MagicMock(spec=web.AppRunner))

    assert server.base_url == url


async def test_the_tls_listener_writes_no_health_address(
    server: HttpServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    address = tmp_path / "address"
    monkeypatch.setenv("LEDFX_HTTP_ADDRESS_FILE", str(address))
    runner = MagicMock(spec=web.AppRunner, addresses=[("192.0.2.7", 9443)])

    await server.start_tcpsite(runner, ssl.create_default_context())

    assert not address.exists()


async def test_scoped_listener_and_unwritable_health_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    site = AsyncMock()
    monkeypatch.setattr("ledfx.http_manager.web.TCPSite", MagicMock(return_value=site))
    server = object.__new__(HttpServer)
    server.host = "fe80::1234%eth0"
    server.port = 0
    runner = MagicMock(spec=web.AppRunner, addresses=[("fe80::1234", 9876, 0, 12)])
    address = tmp_path / "address"
    monkeypatch.setenv("LEDFX_HTTP_ADDRESS_FILE", str(address))
    await server.start_tcpsite(runner)
    assert (
        Request(f"http://{address.read_text()}/api/info").host == "[fe80::1234%12]:9876"
    )

    monkeypatch.setenv("LEDFX_HTTP_ADDRESS_FILE", str(tmp_path))
    await server.start_tcpsite(runner)
    assert site.start.await_count == 2
