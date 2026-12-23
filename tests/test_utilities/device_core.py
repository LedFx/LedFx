"""A fake core with the real device and virtual managers: with or without the
running loop, and on a network of a few loopback addresses."""

import json
import socket
from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager, contextmanager
from ipaddress import IPv4Address
from unittest.mock import MagicMock

import pytest
import requests
from icmplib import Host, SocketPermissionError

from ledfx import finding
from ledfx.configuration.fields import DeviceIdStr, VirtualIdStr
from ledfx.devices import Device, DeviceManager
from ledfx.virtuals import Virtual
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_wled_http import http_answered_by
from tests.test_utilities.virtuals_core import (
    add_virtual,
    deliver_events,
    install_virtuals,
    no_render,
    stop_virtuals,
)


def real_devices(core: MagicMock) -> DeviceManager:
    """Give the core a real DeviceManager. It has no devices yet."""
    devices = DeviceManager(core, context_of_core(core))
    core.devices = devices
    return devices


def add_device(core: MagicMock, device_id: str, config: dict[str, object]) -> Device:
    """Add a UDP device when config has an address, else a dummy."""
    device = core.devices.create(
        id=DeviceIdStr(device_id),
        type="udp" if "ip_address" in config else "dummy",
        config={"name": device_id, **config},
        context=context_of_core(core),
    )
    assert isinstance(device, Device)
    return device


@contextmanager
def core_without_a_loop(
    monkeypatch: pytest.MonkeyPatch, settings: dict[str, object] | None = None
) -> Generator[MagicMock, None, None]:
    """Devices can be put in it with add_device; its virtuals render nothing."""
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    core = install_virtuals(fake_ledfx(settings))
    real_devices(core)
    try:
        yield core
    finally:
        stop_virtuals(core)


ROOM = VirtualIdStr("room")
# "lamp" is the device that is missing.
ROOM_SEGMENTS: list[list[object]] = [
    ["strip", 0, 4, False],
    ["lamp", 0, 9, False],
    ["strip", 5, 9, True],
]


@contextmanager
def core_with_strip_and_desk(
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[MagicMock, None, None]:
    """The devices "strip" (50 px) and "desk" (20 px), without a loop."""
    with core_without_a_loop(monkeypatch) as core:
        add_device(core, "strip", {"pixel_count": 50})
        add_device(core, "desk", {"pixel_count": 20})
        yield core


def load_room(
    ledfx: MagicMock, segments: list[list[object]] = ROOM_SEGMENTS
) -> Virtual:
    """The virtual "room", loaded from config.json with a running effect."""
    return add_virtual(
        ledfx, ROOM, "Room", segments, effect={"type": "rainbow", "config": {}}
    )


def find_stand_ins_here(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have LedFx list what answers from this computer, where the tests' lights
    are. Else that is LedFx itself, or nobody."""

    def nobody(address: IPv4Address) -> bool:
        return False

    monkeypatch.setattr(finding, "is_this_computer", nobody)


@asynccontextmanager
async def core_with_devices(
    monkeypatch: pytest.MonkeyPatch, settings: dict[str, object] | None = None
) -> AsyncGenerator[MagicMock, None]:
    """A core on the running loop. Devices can be added to it; its virtuals
    render nothing. Leaving the block shuts the devices down."""
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    core = fake_ledfx(settings)
    deliver_events(core)
    core.thread_executor = None  # the loop's own
    install_virtuals(core)
    real_devices(core)
    try:
        yield core
    finally:
        stop_virtuals(core)
        await core.devices.async_shutdown_devices()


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


@asynccontextmanager
async def core_on_a_fake_network(
    monkeypatch: pytest.MonkeyPatch, config: dict[str, object]
) -> AsyncGenerator[MagicMock, None]:
    """core_with_devices, loaded from config. The outputs of the devices in use
    are open. No test that uses it may reach a device: it knows the hosts of
    ADDRESS_OF_HOST alone."""
    monkeypatch.setattr("socket.getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr("ledfx.utils.WLED._http", http_answered_by(fake_wled_get))
    monkeypatch.setattr("ledfx.devices.async_ping", fake_ping)
    async with core_with_devices(monkeypatch, config) as core:
        core.devices.create_from_config(core.config.devices)
        core.virtuals.create_from_config(core.config.virtuals)
        # The output of a device in use opens on a later turn of the loop.
        for device in core.devices.values():
            if device.is_active():
                assert await device.wait_until_output_settles(5)
        core.config_store.request_save.reset_mock()
        yield core
