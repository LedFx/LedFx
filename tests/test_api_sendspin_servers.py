"""Unit tests for Sendspin server management API endpoints."""

import json
from collections.abc import Callable
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from ledfx.api.sendspin_discover import DiscoveredServer, SendspinDiscoverEndpoint
from ledfx.api.sendspin_server import SendspinServerEndpoint
from ledfx.api.sendspin_servers import SendspinServersEndpoint
from ledfx.configuration.models import SendspinServerConfig
from tests.test_utilities.fake_ledfx import fake_ledfx


class MockLedFx:
    """Minimal LedFx mock for Sendspin API tests."""

    def __init__(self):
        fake = fake_ledfx({"sendspin_servers": {}})
        self.config = fake.config
        self.config_store = fake.config_store
        self.config_dir = "/tmp/test_sendspin"
        self.audio_service = fake.audio_service
        self.load_sendspin_servers = fake.load_sendspin_servers
        self.sendspin_servers = fake.sendspin_servers


# ---------------------------------------------------------------------------
# GET /api/sendspin/servers
# ---------------------------------------------------------------------------


class TestGetSendspinServers:
    """Test GET /api/sendspin/servers."""

    @pytest.fixture(autouse=True)
    async def setup(self):
        self.mock_ledfx = MockLedFx()
        app = web.Application()
        endpoint = SendspinServersEndpoint(self.mock_ledfx)
        app.router.add_route("*", "/api/sendspin/servers", endpoint.handler)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        yield
        await self.client.close()

    @patch("ledfx.api.sendspin_servers._sendspin_available", return_value=True)
    async def test_get_empty(self, _):
        """Returns empty dict when no servers configured."""
        resp = await self.client.get("/api/sendspin/servers")
        assert resp.status == 200
        data = await resp.json()
        assert data == {"servers": {}}

    @patch("ledfx.api.sendspin_servers._sendspin_available", return_value=True)
    async def test_get_with_servers(self, _):
        """Returns all configured servers."""
        self.mock_ledfx.config.sendspin_servers = {
            "living-room": {
                "server_url": "ws://192.168.1.12:8927/sendspin",
                "client_name": "LedFx",
            }
        }
        resp = await self.client.get("/api/sendspin/servers")
        assert resp.status == 200
        data = await resp.json()
        assert "living-room" in data["servers"]
        assert (
            data["servers"]["living-room"]["server_url"]
            == "ws://192.168.1.12:8927/sendspin"
        )

    @patch("ledfx.api.sendspin_servers._sendspin_available", return_value=False)
    async def test_get_unavailable(self, _):
        """Returns error when Sendspin is not available."""
        resp = await self.client.get("/api/sendspin/servers")
        assert resp.status == 200
        data = await resp.json()
        assert data["status"] == "failed"
        assert (
            "aiosendspin" in data["payload"]["reason"]
            or "3.12" in data["payload"]["reason"]
        )


# ---------------------------------------------------------------------------
# POST /api/sendspin/servers
# ---------------------------------------------------------------------------


class TestPostSendspinServers:
    """Test POST /api/sendspin/servers."""

    @pytest.fixture(autouse=True)
    async def setup(self):
        self.mock_ledfx = MockLedFx()
        app = web.Application()
        endpoint = SendspinServersEndpoint(self.mock_ledfx)
        app.router.add_route("*", "/api/sendspin/servers", endpoint.handler)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        yield
        await self.client.close()

    @patch("ledfx.api.sendspin_servers._sendspin_available", return_value=True)
    async def test_add_server(self, _):
        """Successfully adds a new server."""
        payload = {
            "id": "living-room",
            "server_url": "ws://192.168.1.12:8927/sendspin",
        }
        resp = await self.client.post(
            "/api/sendspin/servers",
            data=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )
        assert resp.status == 200
        data = await resp.json()
        assert data["status"] == "success"
        assert "living-room" in self.mock_ledfx.config.sendspin_servers
        self.mock_ledfx.config_store.request_save.assert_called_once()
        self.mock_ledfx.load_sendspin_servers.assert_called_once()

    @patch("ledfx.api.sendspin_servers._sendspin_available", return_value=True)
    async def test_add_server_with_client_name(self, _):
        """Stores custom client_name when provided."""
        payload = {
            "id": "office",
            "server_url": "wss://192.168.1.55:8927/sendspin",
            "client_name": "LedFx-Office",
        }
        resp = await self.client.post(
            "/api/sendspin/servers",
            data=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )
        assert resp.status == 200
        stored = self.mock_ledfx.config.sendspin_servers["office"]
        assert stored.client_name == "LedFx-Office"
        assert stored.server_url == "wss://192.168.1.55:8927/sendspin"

    @patch("ledfx.api.sendspin_servers._sendspin_available", return_value=True)
    async def test_add_server_missing_id(self, _):
        """Rejects request missing 'id'."""
        payload = {"server_url": "ws://192.168.1.12:8927/sendspin"}
        resp = await self.client.post(
            "/api/sendspin/servers",
            data=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )
        assert resp.status == 200
        data = await resp.json()
        assert data["status"] == "failed"
        assert "id" in data["payload"]["reason"]

    @patch("ledfx.api.sendspin_servers._sendspin_available", return_value=True)
    async def test_add_server_missing_url(self, _):
        """Rejects request missing 'server_url'."""
        payload = {"id": "living-room"}
        resp = await self.client.post(
            "/api/sendspin/servers",
            data=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )
        assert resp.status == 200
        data = await resp.json()
        assert data["status"] == "failed"
        assert "server_url" in data["payload"]["reason"]

    @patch("ledfx.api.sendspin_servers._sendspin_available", return_value=True)
    async def test_add_server_invalid_url_scheme(self, _):
        """Rejects URLs that do not start with ws:// or wss://."""
        for bad_url in [
            "http://example.com",
            "ftp://example.com",
            "wss_example",
        ]:
            payload = {"id": "bad", "server_url": bad_url}
            resp = await self.client.post(
                "/api/sendspin/servers",
                data=json.dumps(payload),
                headers={"Content-Type": "application/json"},
            )
            data = await resp.json()
            assert data["status"] == "failed", f"Expected failure for url: {bad_url}"
            assert "must be ws or wss" in data["payload"]["reason"]

    @pytest.mark.parametrize("url", ["ws://me:12/pw@host/s", "ws://me:12?pw@host/s"])
    @patch("ledfx.api.sendspin_servers._sendspin_available", return_value=True)
    async def test_add_server_with_a_slash_in_its_login(self, _, url: str):
        """LedFx would connect to "me", and the log would tell the password."""
        resp = await self.client.post(
            "/api/sendspin/servers", json={"id": "bad", "server_url": url}
        )
        data = await resp.json()
        assert data["status"] == "failed"
        assert "%2F" in data["payload"]["reason"]
        assert "pw" not in data["payload"]["reason"]

    @patch("ledfx.api.sendspin_servers._sendspin_available", return_value=True)
    async def test_a_refused_url_is_not_logged(
        self, _, caplog: pytest.LogCaptureFixture
    ):
        """It can hold a password."""
        await self.client.post(
            "/api/sendspin/servers",
            json={"id": "bad", "server_url": "http://me:s3cret@192.0.2.7/"},
        )
        assert "invalid server_url" in caplog.text
        assert "s3cret" not in caplog.text

    @patch("ledfx.api.sendspin_servers._sendspin_available", return_value=True)
    async def test_a_duplicate_is_told_before_a_bad_client_name(self, _):
        server = {"id": "living-room", "server_url": "ws://192.0.2.7:8927/sendspin"}
        await self.client.post("/api/sendspin/servers", json=server)
        resp = await self.client.post(
            "/api/sendspin/servers", json={**server, "client_name": None}
        )
        assert resp.status == 200
        assert "already exists" in (await resp.json())["payload"]["reason"]

    @patch("ledfx.api.sendspin_servers._sendspin_available", return_value=True)
    async def test_add_duplicate_server(self, _):
        """Rejects adding a server with an ID that already exists."""
        self.mock_ledfx.config.sendspin_servers["living-room"] = SendspinServerConfig(
            server_url="ws://192.168.1.12:8927/sendspin", client_name="LedFx"
        )
        payload = {
            "id": "living-room",
            "server_url": "ws://192.168.1.99:8927/sendspin",
        }
        resp = await self.client.post(
            "/api/sendspin/servers",
            data=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )
        data = await resp.json()
        assert data["status"] == "failed"
        assert "already exists" in data["payload"]["reason"]

    @patch("ledfx.api.sendspin_servers._sendspin_available", return_value=True)
    async def test_add_server_id_is_slugified(self, _):
        """The 'id' field is run through generate_id (slugified)."""
        payload = {
            "id": "Living Room Server!",
            "server_url": "ws://192.168.1.12:8927/sendspin",
        }
        await self.client.post(
            "/api/sendspin/servers",
            data=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )
        # generate_id("Living Room Server!") => "living-room-server"
        assert "living-room-server" in self.mock_ledfx.config.sendspin_servers

    @patch("ledfx.api.sendspin_servers._sendspin_available", return_value=False)
    async def test_post_unavailable(self, _):
        """Returns error when Sendspin is not available."""
        payload = {
            "id": "test",
            "server_url": "ws://192.168.1.1:8927/sendspin",
        }
        resp = await self.client.post(
            "/api/sendspin/servers",
            data=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )
        data = await resp.json()
        assert data["status"] == "failed"


# ---------------------------------------------------------------------------
# PUT /api/sendspin/servers/{server_id}
# ---------------------------------------------------------------------------


class TestPutSendspinServer:
    """Test PUT /api/sendspin/servers/{server_id}."""

    @pytest.fixture(autouse=True)
    async def setup(self):
        self.mock_ledfx = MockLedFx()
        self.mock_ledfx.config.sendspin_servers = {
            "living-room": {
                "server_url": "ws://192.168.1.12:8927/sendspin",
                "client_name": "LedFx",
            }
        }
        app = web.Application()
        endpoint = SendspinServerEndpoint(self.mock_ledfx)
        app.router.add_route("*", "/api/sendspin/servers/{server_id}", endpoint.handler)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        yield
        await self.client.close()

    @patch("ledfx.api.sendspin_server._sendspin_available", return_value=True)
    async def test_edit_always_on_without_effects(self, _):
        path = "/api/sendspin/servers/living-room"
        with patch.object(
            self.mock_ledfx.audio_service, "restart_server_stream"
        ) as restart:
            await self.client.put(path, json={"client_name": "LedFx"})
            restart.assert_not_called()
            await self.client.put(path, json={"client_name": "New name"})
            await self.client.put(path, json={"server_url": "ws://ma:8927/sendspin"})
            assert restart.call_count == 2

    @patch("ledfx.api.sendspin_server._sendspin_available", return_value=True)
    async def test_update_url(self, _):
        """Updates server_url on an existing server."""
        payload = {"server_url": "ws://192.168.1.20:8927/sendspin"}
        resp = await self.client.put(
            "/api/sendspin/servers/living-room",
            data=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )
        assert resp.status == 200
        data = await resp.json()
        assert data["status"] == "success"
        assert (
            self.mock_ledfx.config.sendspin_servers["living-room"].server_url
            == "ws://192.168.1.20:8927/sendspin"
        )
        self.mock_ledfx.config_store.request_save.assert_called_once()
        self.mock_ledfx.load_sendspin_servers.assert_called_once()

    @patch("ledfx.api.sendspin_server._sendspin_available", return_value=True)
    async def test_update_client_name(self, _):
        """Updates client_name without touching server_url."""
        payload = {"client_name": "LedFx-Updated"}
        await self.client.put(
            "/api/sendspin/servers/living-room",
            data=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )
        server = self.mock_ledfx.config.sendspin_servers["living-room"]
        assert server.client_name == "LedFx-Updated"
        assert server.server_url == "ws://192.168.1.12:8927/sendspin"

    @patch("ledfx.api.sendspin_server._sendspin_available", return_value=True)
    async def test_a_stored_url_that_would_be_refused_now_can_stay(self, _):
        servers = self.mock_ledfx.config.sendspin_servers
        url = "ws://me:12/pw@host/s"
        servers["living-room"] = SendspinServerConfig(server_url=url)

        resp = await self.client.put(
            "/api/sendspin/servers/living-room",
            json={"server_url": url, "client_name": "Kitchen"},
        )
        assert (await resp.json())["status"] == "success"
        assert servers["living-room"].server_url == url
        assert servers["living-room"].client_name == "Kitchen"

        resp = await self.client.put(
            "/api/sendspin/servers/living-room", json={"server_url": url + "2"}
        )
        assert (await resp.json())["status"] == "failed"

    @patch("ledfx.api.sendspin_server._sendspin_available", return_value=True)
    async def test_a_refused_url_is_not_logged(
        self, _, caplog: pytest.LogCaptureFixture
    ):
        """It can hold a password."""
        servers = self.mock_ledfx.config.sendspin_servers
        servers["living-room"] = SendspinServerConfig()
        await self.client.put(
            "/api/sendspin/servers/living-room",
            json={"server_url": "http://me:s3cret@192.0.2.7/"},
        )
        assert "invalid server_url" in caplog.text
        assert "s3cret" not in caplog.text

    @patch("ledfx.api.sendspin_server._sendspin_available", return_value=True)
    async def test_update_not_found(self, _):
        """Returns error when server_id does not exist."""
        payload = {"server_url": "ws://192.168.1.99:8927/sendspin"}
        resp = await self.client.put(
            "/api/sendspin/servers/nonexistent",
            data=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )
        data = await resp.json()
        assert data["status"] == "failed"
        assert "not found" in data["payload"]["reason"]

    @patch("ledfx.api.sendspin_server._sendspin_available", return_value=True)
    async def test_update_invalid_url_scheme(self, _):
        """Rejects invalid URL scheme on update."""
        payload = {"server_url": "http://192.168.1.20:8927/sendspin"}
        resp = await self.client.put(
            "/api/sendspin/servers/living-room",
            data=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )
        data = await resp.json()
        assert data["status"] == "failed"
        assert "must be ws or wss" in data["payload"]["reason"]


# ---------------------------------------------------------------------------
# DELETE /api/sendspin/servers/{server_id}
# ---------------------------------------------------------------------------


class TestDeleteSendspinServer:
    """Test DELETE /api/sendspin/servers/{server_id}."""

    @pytest.fixture(autouse=True)
    async def setup(self):
        self.mock_ledfx = MockLedFx()
        self.mock_ledfx.config.sendspin_servers = {
            "living-room": {
                "server_url": "ws://192.168.1.12:8927/sendspin",
                "client_name": "LedFx",
            }
        }
        app = web.Application()
        endpoint = SendspinServerEndpoint(self.mock_ledfx)
        app.router.add_route("*", "/api/sendspin/servers/{server_id}", endpoint.handler)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        yield
        await self.client.close()

    @patch("ledfx.api.sendspin_server._sendspin_available", return_value=True)
    async def test_delete_server(self, _):
        """Successfully removes an existing server."""
        resp = await self.client.delete("/api/sendspin/servers/living-room")
        assert resp.status == 200
        data = await resp.json()
        assert data["status"] == "success"
        assert "living-room" not in self.mock_ledfx.config.sendspin_servers
        self.mock_ledfx.config_store.request_save.assert_called_once()
        self.mock_ledfx.load_sendspin_servers.assert_called_once()

    @patch("ledfx.api.sendspin_server._sendspin_available", return_value=True)
    async def test_delete_not_found(self, _):
        """Returns error when server_id does not exist."""
        resp = await self.client.delete("/api/sendspin/servers/nonexistent")
        data = await resp.json()
        assert data["status"] == "failed"
        assert "not found" in data["payload"]["reason"]

    @patch("ledfx.api.sendspin_server._sendspin_available", return_value=False)
    async def test_delete_unavailable(self, _):
        """Returns error when Sendspin is not available."""
        resp = await self.client.delete("/api/sendspin/servers/living-room")
        data = await resp.json()
        assert data["status"] == "failed"


# ---------------------------------------------------------------------------
# GET /api/sendspin/discover
# ---------------------------------------------------------------------------


class TestGetSendspinDiscover:
    """Test GET /api/sendspin/discover."""

    @pytest.fixture(autouse=True)
    async def setup(self):
        self.mock_ledfx = MockLedFx()
        app = web.Application()
        endpoint = SendspinDiscoverEndpoint(self.mock_ledfx)
        app.router.add_route("*", "/api/sendspin/discover", endpoint.handler)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        yield
        await self.client.close()

    @patch("ledfx.api.sendspin_discover._sendspin_available", return_value=True)
    @patch.object(SendspinDiscoverEndpoint, "_discover", new_callable=AsyncMock)
    async def test_discover_no_servers(self, mock_discover: AsyncMock, _):
        """Returns empty list when no servers found."""
        no_servers: list[dict[str, str | int]] = []
        mock_discover.return_value = no_servers
        resp = await self.client.get("/api/sendspin/discover")
        assert resp.status == 200
        data = await resp.json()
        assert data["status"] == "success"
        assert data["data"]["servers"] == []
        assert "No Sendspin servers" in data["payload"]["reason"]

    @patch("ledfx.api.sendspin_discover._sendspin_available", return_value=True)
    @patch.object(SendspinDiscoverEndpoint, "_discover", new_callable=AsyncMock)
    async def test_discover_finds_server(self, mock_discover: AsyncMock, _):
        """Returns discovered servers with already_configured flag."""
        mock_discover.return_value = [
            {
                "name": "Sendspin Living Room",
                "server_url": "ws://192.168.1.12:8927/sendspin",
                "host": "192.168.1.12",
                "port": 8927,
            }
        ]
        resp = await self.client.get("/api/sendspin/discover")
        assert resp.status == 200
        data = await resp.json()
        assert data["status"] == "success"
        servers = data["data"]["servers"]
        assert len(servers) == 1
        assert servers[0]["server_url"] == "ws://192.168.1.12:8927/sendspin"
        assert servers[0]["already_configured"] is False
        assert "1 server(s) found" in data["payload"]["reason"]

    @patch("ledfx.api.sendspin_discover._sendspin_available", return_value=True)
    @patch.object(SendspinDiscoverEndpoint, "_discover", new_callable=AsyncMock)
    async def test_discover_already_configured(self, mock_discover: AsyncMock, _):
        """Marks already-configured servers with already_configured=True."""
        self.mock_ledfx.config.sendspin_servers = {
            "living-room": {
                "server_url": "ws://192.168.1.12:8927/sendspin",
                "client_name": "LedFx",
            }
        }
        mock_discover.return_value = [
            {
                "name": "Sendspin Living Room",
                "server_url": "ws://192.168.1.12:8927/sendspin",
                "host": "192.168.1.12",
                "port": 8927,
            }
        ]
        resp = await self.client.get("/api/sendspin/discover")
        data = await resp.json()
        assert data["data"]["servers"][0]["already_configured"] is True

    @patch("ledfx.api.sendspin_discover._sendspin_available", return_value=True)
    @patch.object(SendspinDiscoverEndpoint, "_discover", new_callable=AsyncMock)
    async def test_discover_respects_timeout_param(self, mock_discover: AsyncMock, _):
        """Passes timeout query param to _discover."""
        no_servers: list[dict[str, str | int]] = []
        mock_discover.return_value = no_servers
        await self.client.get("/api/sendspin/discover?timeout=5.0")
        mock_discover.assert_called_once_with(5.0)

    @patch("ledfx.api.sendspin_discover._sendspin_available", return_value=True)
    async def test_discover_timeout_too_large(self, _):
        """Rejects timeout above maximum."""
        resp = await self.client.get("/api/sendspin/discover?timeout=999")
        data = await resp.json()
        assert data["status"] == "failed"
        assert "30.0" in data["payload"]["reason"]

    @patch("ledfx.api.sendspin_discover._sendspin_available", return_value=True)
    async def test_discover_invalid_timeout(self, _):
        """Rejects non-numeric timeout."""
        resp = await self.client.get("/api/sendspin/discover?timeout=abc")
        data = await resp.json()
        assert data["status"] == "failed"
        assert "number" in data["payload"]["reason"]

    @patch("ledfx.api.sendspin_discover._sendspin_available", return_value=False)
    async def test_discover_unavailable(self, _):
        """Returns error when Sendspin is not available."""
        resp = await self.client.get("/api/sendspin/discover")
        data = await resp.json()
        assert data["status"] == "failed"


SERVICE_TYPE = "_sendspin-server._tcp.local."


async def _discover_one(
    instance: str, properties: dict[str | bytes, str | bytes | None], *, answers: bool
) -> DiscoveredServer:
    """What a scan finds when one server is on the network, by its name and
    TXT record there. answers: its address records arrive in time."""
    from zeroconf import ServiceInfo, ServiceStateChange

    from ledfx.api import sendspin_discover

    name = f"{instance}.{SERVICE_TYPE}"

    class Info:
        def __init__(self, type_: str, name: str) -> None:
            self.server = "kitchen.local."
            self.port = 8927
            # As zeroconf reads them from the network.
            record = ServiceInfo(type_, name, properties=properties)
            self.decoded_properties = record.decoded_properties

        async def async_request(self, *_: object) -> bool:
            return answers

        def parsed_addresses(self) -> list[str]:
            return ["192.0.2.7"] if answers else []

    def browser(
        zc: object, _type: str, handlers: list[Callable[..., None]]
    ) -> MagicMock:
        handlers[0](zc, SERVICE_TYPE, name, ServiceStateChange.Added)
        return MagicMock(async_cancel=AsyncMock())

    with (
        patch.object(
            sendspin_discover,
            "AsyncZeroconf",
            return_value=MagicMock(async_close=AsyncMock()),
        ),
        patch.object(sendspin_discover, "AsyncServiceBrowser", side_effect=browser),
        patch.object(sendspin_discover, "AsyncServiceInfo", Info),
    ):
        (found,) = await SendspinDiscoverEndpoint(MockLedFx())._discover(0.01)
    return found


async def test_discover_keeps_a_service_known_only_by_hostname() -> None:
    """An SRV answer without address records still yields the server's hostname."""
    found = await _discover_one("Kitchen", {}, answers=False)
    assert found["server_url"] == "ws://kitchen.local:8927/sendspin"
    assert found["name"] == "Kitchen"


async def test_discover_shows_the_name_a_server_gives_itself() -> None:
    """Newer servers are known on the network by a key, not by a name."""
    found = await _discover_one(
        "Eg-HpzjKb8In1EqfW_x",
        {"name": "Music Assistant (2be628ade594)", "path": "/sendspin"},
        answers=True,
    )
    assert found == {
        "name": "Music Assistant (2be628ade594)",
        "server_url": "ws://192.0.2.7:8927/sendspin",
        "host": "192.0.2.7",
        "port": 8927,
    }


@pytest.mark.parametrize(
    ("sent", "shown"),
    [
        ("  Küche 🎵 ", "Küche 🎵"),
        ("x" * 200, "x" * 128),
        (None, "Kitchen"),
        ("", "Kitchen"),
        ("   ", "Kitchen"),
        (b"Caf\xe9", "Kitchen"),
        ("Living\nroom", "Kitchen"),
        ("Living\x00room", "Kitchen"),
    ],
)
async def test_discover_shows_only_a_usable_name(
    sent: str | bytes | None, shown: str
) -> None:
    found = await _discover_one("Kitchen", {"name": sent}, answers=True)
    assert found["name"] == shown
