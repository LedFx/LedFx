"""Health check metadata must not determine whether HTTP can start."""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from urllib.request import Request

import pytest
from aiohttp import web

from ledfx.http_manager import HttpServer


async def test_scoped_listener_and_unwritable_health_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    site = AsyncMock()
    monkeypatch.setattr("ledfx.http_manager.web.TCPSite", MagicMock(return_value=site))
    server = object.__new__(HttpServer)
    server.host = "fe80::1234%eth0"
    server.port = 0
    server.runner = MagicMock(
        spec=web.AppRunner, addresses=[("fe80::1234", 9876, 0, 12)]
    )
    address = tmp_path / "address"
    monkeypatch.setenv("LEDFX_HTTP_ADDRESS_FILE", str(address))
    await server.start_tcpsite()
    assert (
        Request(f"http://{address.read_text()}/api/info").host == "[fe80::1234%12]:9876"
    )

    monkeypatch.setenv("LEDFX_HTTP_ADDRESS_FILE", str(tmp_path))
    await server.start_tcpsite()
    assert site.start.await_count == 2
