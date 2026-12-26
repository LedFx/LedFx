"""The discovery routes over the real searches, on networks of fake answers."""

import asyncio
import threading
from ipaddress import IPv4Address
from unittest.mock import MagicMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient

from ledfx import (
    launchpad_discovery,
    lifx_discovery,
    wled_discovery,
)
from ledfx.events import Resource
from ledfx.mqtt_discovery import BROKER_SERVICE, HOME_ASSISTANT_SERVICE
from ledfx.music_assistant_discovery import MUSIC_ASSISTANT_SERVICE
from ledfx.sendspin import discovery as sendspin_discovery
from ledfx.utils import WLED
from ledfx.wled_discovery import WLEDDiscovery
from tests.api_v2.virtuals_client import core_of
from tests.test_utilities.device_core import real_devices
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_lifx_network import FakeLifxNetwork, Light
from tests.test_utilities.fake_mdns import Advertised, FakeMdns, resolve_only
from tests.test_utilities.fake_midi import midi_ports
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
    monkeypatch.setattr(wled_discovery, "WLED_SEARCH_S", 0.1)
    resolve_only(monkeypatch, {"kitchen.test": "127.0.0.2"})
    core = install_virtuals(fake_ledfx())
    core.thread_executor = None  # the loop's own
    real_devices(core)
    core.wled_discovery = WLEDDiscovery(core)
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
    FakeMdns(KITCHEN).install(monkeypatch)
    started = await start(v2_client)
    assert (started["status"], started["result"]) == ("running", [])
    assert await when_ended(v2_client, started) == {
        "id": started["id"],
        "kind": "discover-wled",
        "status": "succeeded",
        "can_cancel": True,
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
        "progress": None,
    }
    assert core_of(v2_client).config.devices == []


@pytest.mark.parametrize(
    ("kind", "search"),
    [
        ("wled", None),  # the WLEDDiscovery has it
        ("lifx", "find_lifx_devices"),
        ("launchpad", "find_launchpad"),
        ("sendspin", "find_sendspin_servers"),
        ("mqtt", "find_mqtt"),
        ("music-assistant", "find_music_assistant"),
    ],
)
async def test_who_listens_hears_that_a_search_found_something(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch, kind: str, search: str | None
) -> None:
    async def finds_two(*args: object) -> None:
        [found] = [arg for arg in args if isinstance(arg, list)]
        found.append(MagicMock())
        found.append(MagicMock())

    core = core_of(v2_client)
    if search is None:
        monkeypatch.setattr(core.wled_discovery, "find_wleds", finds_two)
    else:
        monkeypatch.setattr(f"ledfx.api.v2.routes.discovery.{search}", finds_two)
    monkeypatch.setattr("ledfx.sendspin.SENDSPIN_AVAILABLE", True)
    core.events.fire_event.reset_mock()

    job = await start(v2_client, f"/api/v2/discovery/{kind}")
    await asyncio.sleep(0.01)

    told = [call.args[0] for call in core.events.fire_event.call_args_list]
    assert [(event.resource, event.id) for event in told] == [
        (Resource.JOB, job["id"])
    ] * 4  # it started, found one, found another, ended


def go_on_until_cancelled(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the timed searches so long that none ends by itself in a test,
    however slow the machine is."""
    monkeypatch.setattr(wled_discovery, "WLED_SEARCH_S", 60)
    monkeypatch.setattr("ledfx.api.v2.routes.discovery.SENDSPIN_SEARCH_S", 60)
    monkeypatch.setattr("ledfx.api.v2.routes.discovery.MQTT_SEARCH_S", 60)
    monkeypatch.setattr("ledfx.api.v2.routes.discovery.MUSIC_ASSISTANT_SEARCH_S", 60)
    monkeypatch.setattr(lifx_discovery, "BROADCAST_SEARCH_S", 60)
    monkeypatch.setattr(lifx_discovery, "LIFX_MDNS_SEARCH_S", 60)


async def cancel(client: Client, job: dict[str, object]) -> None:
    response = await client.post(f"/api/v2/jobs/{job['id']}/cancel")
    assert (await response.json())["status"] == "cancelled"


@pytest.mark.parametrize(
    "kind", ["wled", "lifx", "sendspin", "mqtt", "music-assistant"]
)
async def test_a_second_request_joins_the_search_that_runs(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    monkeypatch.setattr("ledfx.sendspin.SENDSPIN_AVAILABLE", True)
    FakeLifxNetwork(by_broadcast=[]).install(monkeypatch, lifx_discovery)
    go_on_until_cancelled(v2_client, monkeypatch)
    first = await start(v2_client, f"/api/v2/discovery/{kind}")
    second = await start(v2_client, f"/api/v2/discovery/{kind}")
    assert second["id"] == first["id"]
    await cancel(v2_client, first)
    third = await start(v2_client, f"/api/v2/discovery/{kind}")
    assert third["id"] != first["id"]
    await cancel(v2_client, third)


async def test_a_search_that_fails_says_why(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_network() -> None:
        raise OSError(101, "Network is unreachable")

    monkeypatch.setattr("ledfx.mdns.AsyncZeroconf", no_network)
    job = await when_ended(v2_client, await start(v2_client))
    assert (job["status"], job["result"]) == ("failed", [])
    problem = job["problem"]
    assert isinstance(problem, dict)
    assert problem["type"] == "urn:ledfx:problem:unavailable"
    assert problem["message"] == {"key": "network_not_searched", "params": {}}


async def test_searching_works_in_safe_mode(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It changes nothing that would be saved."""
    FakeMdns(KITCHEN).install(monkeypatch)
    enter_safe_mode(core_of(v2_client))
    job = await when_ended(v2_client, await start(v2_client))
    assert job["status"] == "succeeded"


async def test_it_lists_the_lifx_devices_it_finds_and_adds_none(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lifx_discovery, "BROADCAST_SEARCH_S", 1)
    lamp = Light("d073d5000001", "127.0.0.2", "Lamp")
    FakeLifxNetwork(by_broadcast=[lamp]).install(monkeypatch, lifx_discovery)
    started = await start(v2_client, "/api/v2/discovery/lifx")
    assert (started["kind"], started["status"]) == ("discover-lifx", "running")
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


DISCOVER_LAUNCHPAD = "/api/v2/discovery/launchpad"


async def test_it_finds_the_attached_launchpad(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    midi_ports(monkeypatch, ["LPX DAW", "LPX MIDI", "Launchpad Mk2"])
    job = await when_ended(v2_client, await start(v2_client, DISCOVER_LAUNCHPAD))
    assert (job["kind"], job["status"]) == ("discover-launchpad", "succeeded")
    assert job["result"] == [
        {
            "type": "launchpad",
            "name": "Launchpad Mk2",
            "config": {"name": "Launchpad Mk2", "pixel_count": 81, "rows": 9},
            "device_id": None,
        }
    ]
    assert core_of(v2_client).config.devices == []


@pytest.mark.parametrize("ports", [[], ["Launchpad Pro Standalone Port"]])
async def test_no_launchpad_that_ledfx_can_drive(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch, ports: list[str]
) -> None:
    midi_ports(monkeypatch, ports)
    job = await when_ended(v2_client, await start(v2_client, DISCOVER_LAUNCHPAD))
    assert (job["status"], job["result"]) == ("succeeded", [])


async def test_a_second_request_joins_the_look_for_a_launchpad(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    both_asked = threading.Event()

    def slow_midi() -> None:
        both_asked.wait(30)

    monkeypatch.setattr(launchpad_discovery, "attached_launchpad", slow_midi)
    try:
        first = await start(v2_client, DISCOVER_LAUNCHPAD)
        second = await start(v2_client, DISCOVER_LAUNCHPAD)
    finally:
        both_asked.set()
    assert second["id"] == first["id"]
    await when_ended(v2_client, first)


DISCOVER_SENDSPIN = "/api/v2/discovery/sendspin"


async def test_it_lists_the_sendspin_servers_it_finds_and_adds_none(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.sendspin.SENDSPIN_AVAILABLE", True)
    monkeypatch.setattr("ledfx.api.v2.routes.discovery.SENDSPIN_SEARCH_S", 0.1)
    name = f"Music.{sendspin_discovery.SENDSPIN_SERVICE}"
    FakeMdns(
        Advertised(name, "music.test.", IPv4Address("127.0.0.2"), port=8927)
    ).install(monkeypatch)
    started = await start(v2_client, DISCOVER_SENDSPIN)
    assert (started["kind"], started["status"]) == ("discover-sendspin", "running")
    job = await when_ended(v2_client, started)
    assert job["status"] == "succeeded"
    server = {
        "name": "Music",
        "address": "127.0.0.2",
        "port": 8927,
        "server_url": "ws://127.0.0.2:8927/sendspin",
        "server_id": None,
    }
    assert job["result"] == [server]
    assert core_of(v2_client).config.sendspin_servers == {}

    # What it found is all that adding it takes.
    to_add = {"name": server["name"], "server_url": server["server_url"]}
    response = await v2_client.post("/api/v2/sendspin-servers", json=to_add)
    assert response.status == 201
    again = await when_ended(v2_client, await start(v2_client, DISCOVER_SENDSPIN))
    assert again["result"] == [{**server, "server_id": "music"}]


async def test_no_search_for_sendspin_servers_without_sendspin(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.sendspin.SENDSPIN_AVAILABLE", False)
    assert (await v2_client.post(DISCOVER_SENDSPIN)).status == 503


async def test_it_lists_mqtt_brokers_and_home_assistant(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.api.v2.routes.discovery.MQTT_SEARCH_S", 0.1)
    address = IPv4Address("127.0.0.2")
    FakeMdns(
        Advertised(f"nas.{BROKER_SERVICE}", "nas.test.", address, port=1883),
        Advertised(
            f"Home.{HOME_ASSISTANT_SERVICE}",
            "home.test.",
            address,
            properties={"internal_url": "http://127.0.0.2:8123"},
        ),
    ).install(monkeypatch)
    started = await start(v2_client, "/api/v2/discovery/mqtt")
    job = await when_ended(v2_client, started)
    assert (job["kind"], job["status"]) == ("discover-mqtt", "succeeded")
    result = job["result"]
    assert isinstance(result, list)
    assert sorted(result, key=lambda one: one["found"]) == [
        {"found": "broker", "name": "nas", "address": "127.0.0.2", "port": 1883},
        {
            "found": "home_assistant",
            "name": "Home",
            "address": "127.0.0.2",
            "url": "http://127.0.0.2:8123",
        },
    ]


async def test_it_lists_music_assistant_servers(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.api.v2.routes.discovery.MUSIC_ASSISTANT_SEARCH_S", 0.1)
    FakeMdns(
        Advertised(
            f"0123abcd.{MUSIC_ASSISTANT_SERVICE}",
            "music.test.",
            IPv4Address("127.0.0.2"),
            port=8095,
            properties={"name": "Our music"},
        )
    ).install(monkeypatch)
    started = await start(v2_client, "/api/v2/discovery/music-assistant")
    job = await when_ended(v2_client, started)
    assert (job["kind"], job["status"]) == ("discover-music-assistant", "succeeded")
    assert job["result"] == [
        {
            "found": "music_assistant",
            "name": "Our music",
            "address": "127.0.0.2",
            "port": 8095,
        }
    ]


@pytest.mark.parametrize(
    ("search", "can_cancel"),
    [
        ("wled", True),
        ("lifx", True),
        ("sendspin", True),
        ("mqtt", True),
        ("music-assistant", True),
        ("launchpad", False),
    ],
)
async def test_which_searches_can_be_cancelled(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch, search: str, can_cancel: bool
) -> None:
    """Asking for the MIDI ports is one call, which nothing can break off."""
    monkeypatch.setattr("ledfx.sendspin.SENDSPIN_AVAILABLE", True)
    network = FakeLifxNetwork(by_broadcast=[])
    network.install(monkeypatch, lifx_discovery)
    go_on_until_cancelled(v2_client, monkeypatch)
    test_over = threading.Event()

    def silent(*_: object) -> None:
        test_over.wait(30)

    monkeypatch.setattr(launchpad_discovery, "attached_launchpad", silent)
    path = f"/api/v2/discovery/{search}"
    try:
        job = await start(v2_client, path)
        assert (job["status"], job["can_cancel"]) == ("running", can_cancel)
        async with asyncio.timeout(5):
            answer = await v2_client.post(f"/api/v2/jobs/{job['id']}/cancel")
        assert answer.status == (200 if can_cancel else 409)
        if can_cancel:
            assert (await answer.json())["status"] == "cancelled"
            again = await start(v2_client, path)
            assert again["id"] != job["id"]
            await v2_client.post(f"/api/v2/jobs/{again['id']}/cancel")
    finally:
        test_over.set()
    assert (network.mdns.open_browsers, network.mdns.open_zeroconfs) == (0, 0)
