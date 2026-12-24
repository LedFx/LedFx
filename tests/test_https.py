"""LedFx over HTTPS, with real TLS on this computer: what it serves there."""

import asyncio
import signal
import ssl
import sys
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path

import aiohttp
import pytest
import requests

from tests.api_v2.live_client import greeted
from tests.test_utilities import mqtt_certificates as certificates
from tests.test_utilities.running_ledfx import Certificate, RunningLedFx, start_ledfx

HOST = "127.0.0.1"
GOOD = Certificate(certificates.FOR_LOCALHOST, certificates.SERVER_KEY)

starts_ledfx = pytest.mark.skipif(
    sys.platform == "win32", reason="the tests that start LedFx run on POSIX only"
)


def trusting() -> ssl.SSLContext:
    """As a browser that trusts the authority of these certificates."""
    return ssl.create_default_context(cadata=certificates.AUTHORITY)


@pytest.fixture(scope="module")
def ledfx(tmp_path_factory: pytest.TempPathFactory) -> Iterator[RunningLedFx]:
    running = start_ledfx(tmp_path_factory.mktemp("https"), certificate=GOOD)
    yield running
    running.kill()


@pytest.fixture(scope="module")
def authority(tmp_path_factory: pytest.TempPathFactory) -> str:
    return str(certificates.authority_file(tmp_path_factory.mktemp("authority")))


@pytest.fixture(scope="module")
def light(ledfx: RunningLedFx, authority: str) -> str:
    """The id of a light that shows an effect, made over HTTPS."""
    url = f"https://{HOST}:{ledfx.port_s}"
    device = {"type": "dummy", "config": {"name": "Shelf", "pixel_count": 20}}
    made = requests.post(
        f"{url}/api/devices", json=device, verify=authority, timeout=10
    )
    assert made.ok, made.text
    (virtual,) = requests.get(
        f"{url}/api/v2/virtuals", verify=authority, timeout=10
    ).json()
    light: str = virtual["id"]
    effect = requests.put(
        f"{url}/api/v2/virtuals/{light}/effect",
        json={"type": "rainbow"},
        verify=authority,
        timeout=10,
    )
    assert effect.ok, effect.text
    return light


@asynccontextmanager
async def websocket(
    ledfx: RunningLedFx, path: str, origin: str | None = None
) -> AsyncIterator[aiohttp.ClientWebSocketResponse]:
    async with (
        aiohttp.ClientSession() as session,
        session.ws_connect(
            f"wss://{HOST}:{ledfx.port_s}{path}", ssl=trusting(), origin=origin
        ) as socket,
    ):
        yield socket


async def first_binary(socket: aiohttp.ClientWebSocketResponse) -> bytes:
    async with asyncio.timeout(10):
        while True:
            message = await socket.receive()
            if message.type is aiohttp.WSMsgType.BINARY:
                data: bytes = message.data
                return data
            assert message.type is aiohttp.WSMsgType.TEXT, message


@starts_ledfx
@pytest.mark.timeout(120)
@pytest.mark.parametrize("path", ["/", "/api/info", "/api/v2/system"])
def test_https_answers_as_http_does(
    ledfx: RunningLedFx, authority: str, path: str
) -> None:
    plain = requests.get(f"http://{HOST}:{ledfx.port}{path}", timeout=10)
    secure = requests.get(
        f"https://{HOST}:{ledfx.port_s}{path}", verify=authority, timeout=10
    )

    assert plain.status_code != 404
    assert (secure.status_code, secure.text) == (plain.status_code, plain.text)


@starts_ledfx
@pytest.mark.timeout(120)
async def test_v1_sends_a_live_preview_over_wss(
    ledfx: RunningLedFx, light: str
) -> None:
    page = f"https://{HOST}:{ledfx.port_s}"
    async with websocket(ledfx, "/api/websocket", origin=page) as socket:
        await socket.send_json(
            {
                "id": 7,
                "type": "subscribe_event",
                "event_type": "visualisation_update",
                "event_filter": {"vis_id": light},
                "binary": True,
            }
        )
        frame = await first_binary(socket)

    header = 12
    assert len(frame) == header + 20 * 3


@starts_ledfx
@pytest.mark.timeout(120)
async def test_v2_sends_a_live_preview_over_wss(
    ledfx: RunningLedFx, light: str
) -> None:
    page = f"https://{HOST}:{ledfx.port_s}"
    async with websocket(ledfx, "/api/v2/websocket", origin=page) as socket:
        client = await greeted(socket)
        answer = await client.ask("subscribe_virtual_preview", 7, virtual_id=light)
        assert answer["type"] == "ok"
        frame = await first_binary(socket)

    header = 12
    assert len(frame) == header + 20 * 3


@starts_ledfx
@pytest.mark.timeout(120)
@pytest.mark.parametrize("path", ["/api/websocket", "/api/v2/websocket"])
async def test_a_page_of_another_site_gets_no_wss(
    ledfx: RunningLedFx, path: str
) -> None:
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        async with websocket(ledfx, path, origin="https://elsewhere.example"):
            pass

    assert refused.value.status == 403


@starts_ledfx
@pytest.mark.timeout(120)
async def test_https_is_there_after_a_restart_and_does_not_hold_up_a_stop(
    tmp_path: Path, authority: str
) -> None:
    ledfx = await asyncio.to_thread(start_ledfx, tmp_path, certificate=GOOD)
    try:
        async with websocket(ledfx, "/api/v2/websocket") as socket:
            await greeted(socket)
            restart = f"https://{HOST}:{ledfx.port_s}/api/v2/system/restart"
            answer = await asyncio.to_thread(
                requests.post, restart, verify=authority, timeout=10
            )
            assert answer.status_code == 202
            closed = await socket.receive(timeout=20)
            assert (closed.type, closed.data) == (aiohttp.WSMsgType.CLOSE, 1012)

        started = f"Started webinterface at https://localhost:{ledfx.port_s}"
        deadline = time.monotonic() + 60
        while ledfx.log().count(started) < 2:
            assert time.monotonic() < deadline, ledfx.log()
            await asyncio.sleep(0.2)
        async with websocket(ledfx, "/api/v2/websocket") as socket:
            await greeted(socket)
            ledfx.process.send_signal(signal.SIGTERM)
            assert await asyncio.to_thread(ledfx.process.wait, 15) == 0, ledfx.log()
    finally:
        ledfx.kill()
