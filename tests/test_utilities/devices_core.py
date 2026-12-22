"""A fake core running the real DeviceManager and VirtualManager, on a network
of a few loopback addresses: no test that uses it may reach a device."""

import json
import socket
from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest
import requests
from icmplib import Host, SocketPermissionError

from ledfx.devices import DeviceManager
from ledfx.virtuals import Virtual
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_wled_http import http_answered_by
from tests.test_utilities.virtuals_core import (
    deliver_events,
    install_virtuals,
    no_render,
    stop_virtuals,
)

STRIP_ADDRESS = "127.0.0.3"
NO_PERMISSION_ADDRESS = "127.0.0.6"
ADDRESS_OF_HOST = {
    "wled.test": "127.0.0.2",
    "silent.test": "127.0.0.4",
    "printer.test": "127.0.0.5",
    "hue.test": "127.0.0.7",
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


async def devices_core(
    monkeypatch: pytest.MonkeyPatch, config: dict[str, object]
) -> AsyncIterator[MagicMock]:
    """Fixture body: a core on the running loop, loaded from config. The outputs
    of the devices in use are open."""
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    monkeypatch.setattr("socket.getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr("ledfx.utils.WLED._http", http_answered_by(fake_wled_get))
    monkeypatch.setattr("ledfx.devices.async_ping", fake_ping)
    core = fake_ledfx(config)
    deliver_events(core)
    core.thread_executor = None  # the loop's own
    install_virtuals(core)
    core.devices = DeviceManager(core, context_of_core(core))
    core.devices.create_from_config(core.config.devices)
    core.virtuals.create_from_config(core.config.virtuals)
    # The output of a device in use opens on a later turn of the loop.
    for device in core.devices.values():
        if device.is_active():
            assert await device.wait_until_output_settles(5)
    core.config_store.request_save.reset_mock()
    yield core
    stop_virtuals(core)
    await core.devices.async_shutdown_devices()
