"""v1 goldens for the devices family: /api/devices, /api/devices/{device_id}
and /api/ping/{device_id}.

Recorded before the family's logic moved into the DeviceManager; every later
change must keep these bytes, except where a commit re-records a golden on
purpose and says so. Each golden ends with the device entries LedFx stored,
and whether it asked for a save. Regenerate with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q
"""

import json
import socket
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import requests
from icmplib import Host, SocketPermissionError

from ledfx.api import RestEndpoint
from ledfx.api.device import DeviceEndpoint
from ledfx.api.devices import DevicesEndpoint
from ledfx.api.ping import InfoEndpoint as PingEndpoint
from ledfx.devices import Device, DeviceManager
from ledfx.virtuals import Virtual
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_wled_http import http_answered_by
from tests.test_utilities.virtuals_core import (
    deliver_events,
    enter_safe_mode,
    install_virtuals,
    no_render,
    stop_virtuals,
)
from tests.v1_golden.harness import (
    Raw,
    Step,
    build_app,
    check,
    golden_names,
    replay,
    updating,
)

ENDPOINTS: tuple[type[RestEndpoint], ...] = (
    DevicesEndpoint,
    DeviceEndpoint,
    PingEndpoint,
)

# Every address is loopback: no test here may reach a device.
STRIP_ADDRESS = "127.0.0.3"
NO_PERMISSION_ADDRESS = "127.0.0.6"
ADDRESS_OF_HOST = {
    "wled.test": "127.0.0.2",
    "silent.test": "127.0.0.4",
    "printer.test": "127.0.0.5",
}

# "desk-lamp" is a device whose own virtual has another id; it runs an effect.
CONFIG: dict[str, object] = {
    "devices": [
        {
            "id": "desk-lamp",
            "type": "dummy",
            "config": {"name": "Desk", "pixel_count": 10},
        },
        {
            "id": "strip",
            "type": "ddp",
            "config": {
                "name": "Strip",
                "ip_address": STRIP_ADDRESS,
                "pixel_count": 20,
            },
        },
        {
            "id": "attic",
            "type": "ddp",
            "config": {"name": "Attic", "ip_address": "gone.invalid"},
        },
        {
            "id": "garage",
            "type": "ddp",
            "config": {"name": "Garage", "ip_address": NO_PERMISSION_ADDRESS},
        },
        {
            "id": "tree",
            "type": "e131",
            "config": {"name": "Tree", "transmission": "multicast", "universe": 1},
        },
        {
            "id": "arch",
            "type": "e131",
            "config": {"name": "Arch", "transmission": "multicast", "universe": 10},
        },
    ],
    "virtuals": [
        {
            "id": "desk-light",
            "is_device": "desk-lamp",
            "config": {"name": "Desk"},
            "segments": [["desk-lamp", 0, 9, False]],
            "effect": {"type": "singleColor", "config": {}},
        },
        {
            "id": "strip",
            "is_device": "strip",
            "config": {"name": "Strip"},
            "segments": [["strip", 0, 19, False]],
        },
        {
            "id": "shelf",
            "config": {"name": "Shelf"},
            "segments": [["strip", 0, 4, False], ["desk-lamp", 0, 4, False]],
        },
    ],
}

D = "/api/devices"
DESK = f"{D}/desk-lamp"


def dummy(**config: object) -> dict[str, object]:
    """The body that creates a dummy device."""
    return {"type": "dummy", "config": config}


def ddp(ip_address: object) -> dict[str, object]:
    return {"type": "ddp", "config": {"name": "New", "ip_address": ip_address}}


def wled(**config: object) -> dict[str, object]:
    return {"type": "wled", "config": config}


SCENARIOS: dict[str, list[Step]] = {
    "read": [
        ("GET", D, None),
        ("GET", DESK, None),
        ("GET", f"{D}/strip", None),
        ("GET", f"{D}/nope", None),
    ],
    "create": [
        ("POST", D, dummy(name="Lamp", pixel_count=5)),
        ("POST", D, dummy(name=" lamp", pixel_count=5)),
        ("POST", D, dummy(name="Shelf", pixel_count=5)),
        ("POST", D, dummy(name=" ", pixel_count=5)),
        ("POST", D, dummy(pixel_count=5)),
        ("POST", D, dummy(name="Zero", pixel_count=0)),
        ("POST", D, {}),
        ("POST", D, {"type": "dummy"}),
        ("POST", D, {"config": {}}),
        ("POST", D, {"type": "nosuch", "config": {}}),
        ("POST", D, {"type": 5, "config": {}}),
        ("POST", D, {"type": "dummy", "config": "x"}),
        ("POST", D, Raw("not json")),
        ("POST", D, [1, 2]),
        ("GET", D, None),
    ],
    # Refused by address, by universe, or because the host is not known.
    "create_address": [
        ("POST", D, ddp(STRIP_ADDRESS)),
        ("POST", D, ddp(5)),
        ("POST", D, ddp("::1")),
        ("POST", D, ddp("gone.invalid")),
        ("POST", D, ddp("not a host")),
        (
            "POST",
            D,
            {
                "type": "e131",
                "config": {"name": "New", "transmission": "multicast", "universe": 1},
            },
        ),
    ],
    "create_wled": [
        ("POST", D, wled(ip_address="wled.test")),
        ("POST", D, wled(ip_address="wled.test", name="Again")),
        ("POST", D, wled()),
        ("POST", D, wled(ip_address="silent.test")),
        ("POST", D, wled(ip_address="printer.test")),
        ("GET", f"{D}/kitchen", None),
        ("POST", f"{D}/kitchen", None),
    ],
    "update": [
        ("PUT", DESK, {"config": {"pixel_count": 8}}),
        ("PUT", DESK, {"config": {"center_offset": 2}}),
        ("PUT", DESK, {"config": {}}),
        ("PUT", DESK, {"config": {"nosuch": 1}}),
        ("PUT", DESK, {"config": {"pixel_count": 0}}),
        ("PUT", DESK, {"config": {"name": "Table"}}),
        ("PUT", DESK, {"config": {"name": "TABLE"}}),
        ("PUT", DESK, {"config": {"name": "strip"}}),
        ("PUT", DESK, {"config": {"name": "Shelf"}}),
        ("PUT", DESK, {"config": {"name": " "}}),
        ("PUT", DESK, {}),
        ("PUT", DESK, {"config": None}),
        ("PUT", DESK, {"config": [1]}),
        ("PUT", DESK, Raw("not json")),
        ("PUT", DESK, [1, 2]),
        ("PUT", f"{D}/arch", {"config": {"universe": 1}}),
        ("PUT", f"{D}/nope", {"config": {}}),
        ("GET", DESK, None),
        ("GET", D, None),
    ],
    "activate": [
        ("POST", DESK, None),
        ("POST", f"{D}/nope", None),
    ],
    "delete": [
        ("DELETE", f"{D}/strip", None),
        ("DELETE", f"{D}/strip", None),
        ("DELETE", DESK, None),
        ("GET", D, None),
    ],
    "ping": [
        ("GET", "/api/ping/strip", None),
        ("GET", "/api/ping/desk-lamp", None),
        ("GET", "/api/ping/attic", None),
        ("GET", "/api/ping/garage", None),
        ("GET", "/api/ping/nope", None),
    ],
    # v1 applies a changed config in safe mode, though nothing is saved.
    "safe_mode": [
        ("PUT", DESK, {"config": {"center_offset": 2}}),
        ("PUT", DESK, {"config": {"name": "Table"}}),
        ("POST", DESK, None),
        ("DELETE", DESK, None),
        ("POST", D, dummy(name="Lamp", pixel_count=5)),
        ("GET", D, None),
    ],
}

real_getaddrinfo = socket.getaddrinfo


def fake_getaddrinfo(
    host: str | None,
    port: int | str | None,
    family: int = 0,
    type: int = 0,
    proto: int = 0,
    flags: int = 0,
) -> object:
    """The addresses of ADDRESS_OF_HOST; no other ".test" or ".invalid" host."""
    if host in ADDRESS_OF_HOST:
        address = (ADDRESS_OF_HOST[host], 0)
        return [(socket.AF_INET, socket.SOCK_DGRAM, 17, "", address)]
    if host is not None and host.endswith((".test", ".invalid")):
        raise socket.gaierror(-2, "Name or service not known")
    return real_getaddrinfo(host, port, family, type, proto, flags)


def fake_wled_get(url: str, *, timeout: float) -> requests.Response:
    """What answers HTTP at the hosts of ADDRESS_OF_HOST: a WLED, nothing,
    and something that is no WLED."""
    replies: dict[str, object] = {
        "http://127.0.0.2/json/info": {
            "brand": "WLED",
            "name": "Kitchen",
            "mac": "aabbccddeeff",
            "vid": 2304090,
            "leds": {"count": 30, "rgbw": False},
        },
        "http://127.0.0.2/json/nodes": {
            "nodes": [{"name": "Porch", "ip": "127.0.0.9"}]
        },
        "http://127.0.0.2/json/state": {"seg": []},
        "http://127.0.0.5/json/info": {"name": "Printer"},
    }
    if url not in replies:
        raise requests.ConnectionError(url)
    reply = requests.Response()
    reply.status_code = 200
    reply._content = json.dumps(replies[url]).encode()
    return reply


async def fake_ping(address: str, **options: object) -> Host:
    if address == NO_PERMISSION_ADDRESS:
        raise SocketPermissionError(privileged=False)
    return Host(address, 4, [1.0, 2.0, 3.0])


@pytest.fixture
async def ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    """A fake core on the running loop with the real device and virtual
    managers, loaded from CONFIG."""
    monkeypatch.setattr(Virtual, "thread_function", no_render)
    monkeypatch.setattr("socket.getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr("ledfx.utils.WLED._http", http_answered_by(fake_wled_get))
    monkeypatch.setattr("ledfx.devices.async_ping", fake_ping)
    core = fake_ledfx(CONFIG)
    deliver_events(core)
    core.thread_executor = None  # the loop's own
    install_virtuals(core)
    core.devices = DeviceManager(core, context_of_core(core))
    core.devices.create_from_config(core.config.devices)
    core.virtuals.create_from_config(core.config.virtuals)
    # The output of the device in use opens on a later turn of the loop.
    in_use = core.devices.get("desk-lamp")
    assert in_use is not None
    assert await in_use.wait_until_output_settles(5)
    core.config_store.request_save.reset_mock()
    yield core
    stop_virtuals(core)
    await core.devices.async_shutdown_devices()


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_v1_devices_family_is_unchanged(name: str, ledfx: MagicMock) -> None:
    if name.startswith("safe_mode"):
        enter_safe_mode(ledfx)
    records = await replay(build_app(ledfx, ENDPOINTS), SCENARIOS[name])
    records.append(
        {
            "stored": [entry.model_dump(mode="json") for entry in ledfx.config.devices],
            "save_requested": ledfx.config_store.request_save.called,
        }
    )
    check("devices", name, records)


async def post_with_a_failing(
    ledfx: MagicMock, device: Device, step: str
) -> tuple[object, object, MagicMock]:
    """POST device while its step (a method) raises ValueError: the status,
    the reason, and the device's activate."""
    activate = MagicMock()
    methods = {"activate": activate, "resolve_address": AsyncMock()}
    methods[step].side_effect = ValueError("no luck")
    with patch.multiple(type(device), **methods):
        [record] = await replay(
            build_app(ledfx, ENDPOINTS), [("POST", f"{D}/{device.id}", None)]
        )
    assert isinstance(record, dict)
    body = json.loads(str(record["body"]))
    return record["status"], body["payload"]["reason"], activate


async def test_a_failed_activation_answers_as_any_unexpected_error(
    ledfx: MagicMock,
) -> None:
    device = await ledfx.devices.add_new_device("wled", {"ip_address": "wled.test"})
    status, reason, _ = await post_with_a_failing(ledfx, device, "activate")
    assert (status, reason) == (202, "no luck")


async def test_a_failed_lookup_answers_500_and_activates_nothing(
    ledfx: MagicMock,
) -> None:
    device = await ledfx.devices.add_new_device("wled", {"ip_address": "wled.test"})
    status, reason, activate = await post_with_a_failing(
        ledfx, device, "resolve_address"
    )
    assert (status, reason) == (500, f"Error creating device {device.id}: no luck")
    activate.assert_not_called()


def test_every_golden_has_a_scenario() -> None:
    if not updating():
        assert golden_names("devices") == set(SCENARIOS)
