"""Unit tests for Snapcast server management API endpoints and device listing."""

import json
from collections.abc import AsyncIterator
from unittest.mock import MagicMock, patch

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from ledfx import audio_devices
from ledfx.api.snapcast_server import SnapcastServerEndpoint
from ledfx.api.snapcast_servers import SnapcastServersEndpoint
from ledfx.effects.audio import (
    SNAPCAST_SERVERS,
    network_audio_source,
)
from ledfx.errors import Invalid
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.sentences import refused_with


class MockLedFx:
    def __init__(self, servers: dict[str, dict[str, object]] | None = None) -> None:
        fake = fake_ledfx({"snapcast_servers": servers or {}})
        self.config = fake.config
        self.config_store = fake.config_store
        self.audio_service = fake.audio_service
        self.snapcast_servers = fake.snapcast_servers


def servers_of(ledfx: MockLedFx) -> dict[str, dict[str, object]]:
    return {k: v.model_dump() for k, v in ledfx.config.snapcast_servers.items()}


Client = TestClient[web.Request, web.Application]
Api = tuple[Client, MockLedFx, MagicMock, MagicMock]

LIVING_ROOM = {"host": "192.168.1.20", "port": 1704, "client_name": "LedFx"}


@pytest.fixture
async def api() -> AsyncIterator[Api]:
    """Serve both endpoints against a MockLedFx with one server configured."""
    mock_ledfx = MockLedFx({"living-room": dict(LIVING_ROOM)})
    app = web.Application()
    app.router.add_route(
        "*",
        "/api/snapcast/servers",
        SnapcastServersEndpoint(mock_ledfx).handler,
    )
    app.router.add_route(
        "*",
        "/api/snapcast/servers/{server_id}",
        SnapcastServerEndpoint(mock_ledfx).handler,
    )
    client = TestClient(TestServer(app))
    await client.start_server()
    save = mock_ledfx.config_store.request_save
    yield client, mock_ledfx, save, save
    await client.close()


async def send(client: Client, method: str, path: str, payload: dict[str, object]):
    resp = await getattr(client, method)(
        path,
        data=json.dumps(payload),
        headers={"Content-Type": "application/json"},
    )
    assert resp.status == 200
    return await resp.json()


class TestListAndAdd:
    async def test_get(self, api: Api) -> None:
        client, *_ = api
        resp = await client.get("/api/snapcast/servers")
        data = await resp.json()
        assert data == {"servers": {"living-room": LIVING_ROOM}}

    async def test_add_with_defaults(self, api: Api) -> None:
        client, ledfx, save, _ = api
        data = await send(
            client,
            "post",
            "/api/snapcast/servers",
            {"id": "Kitchen", "host": " snapserver.local "},
        )
        assert data["status"] == "success"
        assert servers_of(ledfx)["kitchen"] == {
            "host": "snapserver.local",
            "port": 1704,
            "client_name": "LedFx",
        }
        save.assert_called_once()
        ledfx.snapcast_servers.load.assert_called_once()

    async def test_add_with_all_fields(self, api: Api) -> None:
        client, ledfx, *_ = api
        await send(
            client,
            "post",
            "/api/snapcast/servers",
            {
                "id": "garage",
                "host": "10.0.0.5",
                "port": 1705,
                "client_name": "Garage LEDs",
            },
        )
        assert servers_of(ledfx)["garage"] == {
            "host": "10.0.0.5",
            "port": 1705,
            "client_name": "Garage LEDs",
        }

    @pytest.mark.parametrize(
        ("settings", "key"),
        [
            ({}, "snapcast_host_not_given"),
            ({"host": ""}, "snapcast_host_missing"),
            ({"host": "tcp://10.0.0.5"}, "snapcast_host_is_url"),
            ({"host": "bad host"}, "snapcast_host_has_wrong_characters"),
            ({"host": "10.0.0.5\x00"}, "snapcast_host_has_wrong_characters"),
            ({"host": "../etc/passwd"}, "snapcast_host_has_wrong_characters"),
            ({"host": "10.0.0.5/x"}, "snapcast_host_has_wrong_characters"),
            ({"host": "192.0.2.10:1704"}, "snapcast_host_has_port"),
            ({"host": "[fe80::1]:1704"}, "snapcast_host_has_port"),
            ({"host": 5}, "snapcast_host_not_a_text"),
            ({"host": "h", "port": 70000}, "snapcast_port_out_of_range"),
            ({"host": "h", "port": "1704"}, "snapcast_port_not_a_number"),
            ({"host": "h", "client_name": " "}, "snapcast_client_name_missing"),
        ],
    )
    async def test_add_rejects_invalid(
        self, api: Api, settings: dict[str, object], key: str
    ) -> None:
        client, ledfx, save, _ = api
        with refused_with(Invalid, key):
            ledfx.snapcast_servers.add_unnamed("x", settings)
        data = await send(
            client, "post", "/api/snapcast/servers", {"id": "x", **settings}
        )
        assert data["status"] == "failed"
        assert list(servers_of(ledfx)) == ["living-room"]
        save.assert_not_called()

    async def test_add_needs_an_id(self, api: Api) -> None:
        client, ledfx, save, _ = api
        data = await send(client, "post", "/api/snapcast/servers", {"host": "10.0.0.5"})
        assert data["status"] == "failed"
        assert list(servers_of(ledfx)) == ["living-room"]
        save.assert_not_called()

    @pytest.mark.parametrize(
        "host",
        # Hosts are only passed to asyncio.open_connection, never used as a
        # path or filename, so reserved names, loopback and IPv6 zone ids
        # (which contain "%") are all legitimate.
        ["CON", "PRN", "NUL", "127.0.0.1", "fe80::1%eth0"],
    )
    async def test_add_accepts_unusual_valid_hosts(self, api: Api, host: str) -> None:
        client, ledfx, *_ = api
        data = await send(
            client, "post", "/api/snapcast/servers", {"id": "x", "host": host}
        )
        assert data["status"] == "success"
        assert servers_of(ledfx)["x"]["host"] == host

    async def test_add_takes_the_brackets_off_an_ipv6_host(self, api: Api) -> None:
        client, ledfx, *_ = api
        await send(
            client, "post", "/api/snapcast/servers", {"id": "x", "host": "[fe80::1]"}
        )
        assert servers_of(ledfx)["x"]["host"] == "fe80::1"

    async def test_add_duplicate(self, api: Api) -> None:
        client, ledfx, *_ = api
        data = await send(
            client,
            "post",
            "/api/snapcast/servers",
            {"id": "living-room", "host": "10.0.0.9"},
        )
        assert data["status"] == "failed"
        assert servers_of(ledfx) == {"living-room": LIVING_ROOM}

    async def test_add_warns_when_flac_cannot_be_played(self, api: Api) -> None:
        """Before the stream fails: flac is snapserver's default."""
        client, *_ = api
        with patch("ledfx.api.snapcast_servers.FLAC_AVAILABLE", False):
            data = await send(
                client, "post", "/api/snapcast/servers", {"id": "x", "host": "h"}
            )
        assert data["status"] == "success"
        assert data["payload"]["type"] == "warning"

    async def test_a_blank_id_is_default(self, api: Api) -> None:
        client, ledfx, *_ = api
        body = {"id": " ", "host": "192.0.2.9"}
        resp = await client.post("/api/snapcast/servers", json=body)
        assert (await resp.json())["status"] == "success"
        assert "default" in servers_of(ledfx)

    async def test_add_invalid_json(self, api: Api) -> None:
        client, *_ = api
        resp = await client.post("/api/snapcast/servers", data="{nope")
        data = await resp.json()
        assert resp.status == 400
        assert data["status"] == "failed"


class TestUpdateAndDelete:
    async def test_update(self, api: Api) -> None:
        client, ledfx, _, save = api
        with patch.object(ledfx.audio_service, "restart_server_stream") as restart:
            data = await send(
                client,
                "put",
                "/api/snapcast/servers/living-room",
                {"port": 1800},
            )
        assert data["status"] == "success"
        assert servers_of(ledfx)["living-room"] == {
            **LIVING_ROOM,
            "port": 1800,
        }
        save.assert_called_once()
        restart.assert_called_once_with("Snapcast", "living-room")

    async def test_update_without_change_keeps_stream(self, api: Api) -> None:
        client, ledfx, *_ = api
        with patch.object(ledfx.audio_service, "restart_server_stream") as restart:
            await send(
                client,
                "put",
                "/api/snapcast/servers/living-room",
                {"host": "192.168.1.20"},
            )
        restart.assert_not_called()

    async def test_update_rejects_invalid(self, api: Api) -> None:
        client, ledfx, _, save = api
        data = await send(
            client,
            "put",
            "/api/snapcast/servers/living-room",
            {"host": "a b"},
        )
        assert data["status"] == "failed"
        assert servers_of(ledfx)["living-room"] == LIVING_ROOM
        save.assert_not_called()

    async def test_update_unknown(self, api: Api) -> None:
        client, *_ = api
        data = await send(client, "put", "/api/snapcast/servers/nope", {"port": 1})
        assert data["status"] == "failed"

    async def test_delete(self, api: Api) -> None:
        client, ledfx, _, save = api
        with patch.object(ledfx.audio_service, "close_server_stream") as close:
            resp = await client.delete("/api/snapcast/servers/living-room")
        data = await resp.json()
        assert data["status"] == "success"
        assert servers_of(ledfx) == {}
        save.assert_called_once()
        close.assert_called_once_with("Snapcast", "living-room")

    async def test_delete_unknown(self, api: Api) -> None:
        client, *_ = api
        resp = await client.delete("/api/snapcast/servers/nope")
        data = await resp.json()
        assert resp.status == 200
        assert data["status"] == "failed"


class TestDeviceListing:
    @pytest.fixture(autouse=True)
    def servers(self):
        saved = dict(SNAPCAST_SERVERS)
        SNAPCAST_SERVERS.clear()
        SNAPCAST_SERVERS["living-room"] = dict(LIVING_ROOM)
        yield
        SNAPCAST_SERVERS.clear()
        SNAPCAST_SERVERS.update(saved)

    def test_configured_server_is_an_input_device(self):
        devices = audio_devices.input_devices()
        matches = [
            idx for idx, name in devices.items() if name == "SNAPCAST: living-room"
        ]
        assert len(matches) == 1
        device = audio_devices.query_devices()[matches[0]]
        assert device["snapcast_config"] == LIVING_ROOM

    @pytest.mark.parametrize(
        "name, expected",
        [
            ("SNAPCAST: living-room", ("Snapcast", "living-room")),
            ("SENDSPIN: kitchen", ("Sendspin", "kitchen")),
            ("ALSA: hw:0", None),
            ("", None),
        ],
    )
    def test_network_audio_source(
        self, name: str, expected: tuple[str, str] | None
    ) -> None:
        assert network_audio_source(name) == expected
