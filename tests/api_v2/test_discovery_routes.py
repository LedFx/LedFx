"""The discovery routes over the real searches, on networks of fake answers."""

import asyncio
from ipaddress import IPv4Address
from unittest.mock import MagicMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient

from ledfx import lifx_discovery, mdns_manager
from ledfx.mdns_manager import ZeroConfRunner
from ledfx.utils import WLED
from tests.api_v2.virtuals_client import core_of
from tests.test_api_validation_responses import _devices
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_lifx_network import FakeLifxNetwork, Light
from tests.test_utilities.fake_mdns import Advertised, FakeMdns, resolve_only
from tests.test_utilities.virtuals_core import enter_safe_mode, install_virtuals

Client = TestClient[web.Request, web.Application]

DISCOVER = "/api/v2/discovery/wled"
# Loopback: no test here may reach a device.
KITCHEN = Advertised(
    "kitchen._wled._tcp.local.", "kitchen.test.", IPv4Address("127.0.0.2")
)


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    async def get_config(wled: WLED) -> dict[str, object]:
        return {"name": "Kitchen"}

    monkeypatch.setattr(WLED, "get_config", get_config)
    monkeypatch.setattr(mdns_manager, "WLED_SEARCH_S", 0.1)
    resolve_only(monkeypatch, {"kitchen.test": "127.0.0.2"})
    core = install_virtuals(fake_ledfx())
    core.thread_executor = None  # the loop's own
    _devices(core)
    core.zeroconf = ZeroConfRunner(core)
    return core


async def start(client: Client, search: str = DISCOVER) -> dict[str, object]:
    response = await client.post(search)
    assert response.status == 202, await response.text()
    job: dict[str, object] = await response.json()
    return job


async def when_ended(client: Client, job: dict[str, object]) -> dict[str, object]:
    async with asyncio.timeout(5):
        while job["status"] == "running":
            await asyncio.sleep(0.01)
            job = await (await client.get(f"/api/v2/jobs/{job['id']}")).json()
    return job


async def test_it_lists_the_wleds_it_finds_and_adds_none(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeMdns(KITCHEN).install(monkeypatch, mdns_manager)
    started = await start(v2_client)
    assert (started["status"], started["result"]) == ("running", [])
    assert await when_ended(v2_client, started) == {
        "id": started["id"],
        "kind": "discover-wled",
        "status": "succeeded",
        "result": [
            {
                "type": "wled",
                "name": "Kitchen",
                "address": "127.0.0.2",
                "config": {"ip_address": "kitchen.test"},
                "device_id": None,
            }
        ],
        "problem": None,
    }
    assert core_of(v2_client).config.devices == []


async def test_a_second_request_joins_the_search_that_runs(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    mdns = FakeMdns(KITCHEN)
    mdns.install(monkeypatch, mdns_manager)
    first = await start(v2_client)
    second = await start(v2_client)
    assert second["id"] == first["id"]
    assert mdns.open_browsers == 1
    await when_ended(v2_client, first)
    assert (await start(v2_client))["id"] != first["id"]


async def test_a_search_that_fails_says_why(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_network() -> None:
        raise OSError(101, "Network is unreachable")

    monkeypatch.setattr(mdns_manager, "AsyncZeroconf", no_network)
    job = await when_ended(v2_client, await start(v2_client))
    assert (job["status"], job["result"]) == ("failed", [])
    problem = job["problem"]
    assert isinstance(problem, dict)
    assert problem["type"] == "urn:ledfx:problem:unavailable"
    assert "Network is unreachable" in problem["detail"]


async def test_searching_works_in_safe_mode(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It changes nothing that would be saved."""
    FakeMdns(KITCHEN).install(monkeypatch, mdns_manager)
    enter_safe_mode(core_of(v2_client))
    job = await when_ended(v2_client, await start(v2_client))
    assert job["status"] == "succeeded"


async def test_it_lists_the_lifx_devices_it_finds_and_adds_none(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    core_of(v2_client).config.lifx_discovery_timeout = 1
    lamp = Light("d073d5000001", "127.0.0.2", "Lamp")
    FakeLifxNetwork(by_broadcast=[lamp]).install(monkeypatch, lifx_discovery)
    started = await start(v2_client, "/api/v2/discovery/lifx")
    assert (started["kind"], started["status"]) == ("discover-lifx", "running")
    joined = await start(v2_client, "/api/v2/discovery/lifx")
    assert joined["id"] == started["id"]
    job = await when_ended(v2_client, started)
    assert (job["status"], job["result"]) == (
        "succeeded",
        [
            {
                "type": "lifx",
                "name": "Lamp",
                "address": "127.0.0.2",
                "config": {"name": "Lamp", "ip_address": "127.0.0.2"},
                "device_id": None,
            }
        ],
    )
    assert core_of(v2_client).config.devices == []
