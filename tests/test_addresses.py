"""A device's address: the host a user types, validated and normalised,
and the IP address a lookup turns it into."""

import asyncio
import socket
import threading
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import TypeAdapter, ValidationError

from ledfx.configuration.models import DeviceEntry
from ledfx.devices import DeviceManager, NetworkedDevice
from ledfx.devices.addresses import (
    ADDRESS_NOT_FOUND,
    ADDRESS_NOT_USABLE,
    Host,
    host_as_typed,
    look_up,
    normalise_host,
)
from ledfx.devices.govee import Govee
from ledfx.devices.hue import HueDevice
from ledfx.devices.nanoleaf import NanoleafDevice
from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.devices.wled import WLEDDevice
from ledfx.devices.zengee import ZenggeDevice
from ledfx.messages import BadValue, Message, message_in
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import install_virtuals, stop_virtuals

HOST = TypeAdapter(Host)


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("192.0.2.20", "192.0.2.20"),
        ("wled-kitchen.local", "wled-kitchen.local"),
        ("WLED-Kitchen.Local", "wled-kitchen.local"),
        ("wled-kitchen.local.", "wled-kitchen.local"),
        ("multicast", "multicast"),
        ("wled_kitchen", "wled_kitchen"),
    ],
)
def test_a_host_is_stored_normalised(typed: str, stored: str) -> None:
    assert HOST.validate_python(typed) == stored


@pytest.mark.parametrize(
    "typed",
    [
        "",
        "http://192.0.2.20/",
        "192.0.2.20:80",
        "192.0.2.300",
        "10.0.0",
        "-wled.local",
        "wled-.local",
        "wled..local",
        "wled kitchen",
        "a" * 64 + ".local",
    ],
)
def test_a_malformed_host_is_rejected(typed: str) -> None:
    with pytest.raises(ValidationError):
        HOST.validate_python(typed)


@pytest.mark.parametrize("typed", ["::1", "FE80::0001", "fe80::1%eth0", "2001:db8::5"])
def test_an_ipv6_address_is_refused(typed: str) -> None:
    # Nothing LedFx sends with can reach one.
    with pytest.raises(ValidationError, match="IPv4 addresses only"):
        HOST.validate_python(typed)


@pytest.mark.parametrize(
    ("typed", "key", "address", "of_v1"),
    [
        (
            "wled 'x'",
            "address_not_valid",
            "wled 'x'",
            "\"wled 'x'\" is not an IP address or a host name",
        ),
        (
            "http://me:secret@wled.local/",
            "address_not_valid",
            "http://wled.local/",
            "'http://me:secret@wled.local/' is not an IP address or a host name",
        ),
        (
            "10.0.0",
            "ip_address_not_valid",
            "10.0.0",
            "'10.0.0' is not a valid IP address",
        ),
        (
            "fe80::1%a'b",
            "address_is_ipv6",
            "fe80::1%a'b",
            '"fe80::1%a\'b" is an IPv6 address: LedFx sends to IPv4 addresses only',
        ),
    ],
)
def test_a_refused_host_has_no_login_in_v2_and_v1s_old_text(
    typed: str, key: str, address: str, of_v1: str
) -> None:
    with pytest.raises(BadValue) as refused:
        normalise_host(typed)
    told = message_in(refused.value.told)
    assert told is not None
    assert (told.key, told.values) == (key, {"address": address})
    assert str(refused.value) == of_v1


@pytest.mark.parametrize(
    ("typed", "address"),
    [
        ("192.0.2.20", "192.0.2.20"),
        (" 192.0.2.20\n", "192.0.2.20"),
        ("http://192.0.2.20/", "192.0.2.20"),
        (" HTTPS://wled.local", "wled.local"),
        ("wled.local/", "wled.local"),
        # Not an address alone: normalise_host refuses these, and says why.
        ("http://192.0.2.20/settings", "192.0.2.20/settings"),
        ("http://192.0.2.20:80/", "192.0.2.20:80"),
        # A login is told from a host by what stands before it.
        ("http://token@wled.local/", "http://token@wled.local/"),
        ("", ""),
        (None, None),
        (5, 5),
    ],
)
def test_what_is_copied_along_with_an_address_is_left_out(
    typed: object, address: object
) -> None:
    assert host_as_typed(typed) == address


def test_a_host_is_a_string_in_the_schema_and_the_stored_config() -> None:
    config = NetworkedDevice.Config.model_validate(
        {"name": "strip", "ip_address": "WLED.local."}
    )
    assert config.model_dump()["ip_address"] == "wled.local"
    schema = NetworkedDevice.Config.model_json_schema()
    assert schema["properties"]["ip_address"]["type"] == "string"


@pytest.mark.parametrize(
    "device_class",
    [WLEDDevice, HueDevice, Govee, NanoleafDevice, ZenggeDevice],
)
def test_a_stored_host_name_with_an_underscore_loads(
    device_class: type[NetworkedDevice],
) -> None:
    stored = {"name": "kitchen", "ip_address": "wled_kitchen.local"}
    if device_class is HueDevice:
        stored |= {"group_name": "zone"}
    config = device_class.config_model().model_validate(stored)
    assert config.as_dict()["ip_address"] == "wled_kitchen.local"


async def test_an_ip_address_is_not_looked_up(monkeypatch: pytest.MonkeyPatch) -> None:
    lookups: list[str] = []

    def record(host: str, *args: object, **kwargs: object) -> None:
        lookups.append(host)

    monkeypatch.setattr(socket, "getaddrinfo", record)
    assert await look_up("10.0.0.5") == IPv4Address("10.0.0.5")
    assert lookups == []


AddressInfo = tuple[socket.AddressFamily, socket.SocketKind, int, str, tuple[str, int]]


async def test_a_host_name_resolves_to_its_ipv4_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    families: list[int] = []

    def answer(host: str, port: None, family: int, *args: object) -> list[AddressInfo]:
        families.append(family)
        return [(socket.AF_INET, socket.SOCK_DGRAM, 17, "", ("10.0.0.7", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", answer)
    address = await look_up("wled.local")
    assert address == IPv4Address("10.0.0.7")
    assert families == [socket.AF_INET]


async def test_a_host_that_does_not_resolve_is_not_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(host: str, *args: object, **kwargs: object) -> None:
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    with pytest.raises(OutputNotReady, match="wled.local"):
        await look_up("wled.local")


async def test_a_lookup_that_hangs_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()

    def hang(host: str, *args: object) -> list[AddressInfo]:
        release.wait(5)
        return []

    monkeypatch.setattr(socket, "getaddrinfo", hang)
    try:
        with pytest.raises(OutputNotReady):
            await look_up("wled.local", timeout=0.05)
    finally:
        # The resolver call still holds its thread.
        release.set()


@pytest.mark.parametrize(
    ("stored", "normalised"),
    [
        ("Strip.Local.", "strip.local"),
        ("strip.local", "strip.local"),
        # Not a host the device could load: left for the user to see.
        ("strip local", "strip local"),
    ],
)
async def test_a_host_stored_before_it_was_normalised_is_saved_normalised(
    stored: str, normalised: str
) -> None:
    core = install_virtuals(fake_ledfx())
    core.devices = DeviceManager(core, context_of_core(core))
    entry = DeviceEntry(
        id="strip", type="ddp", config={"name": "strip", "ip_address": stored}
    )
    core.devices.create_from_config([entry])
    assert entry.config["ip_address"] == normalised
    stop_virtuals(core)


async def test_adding_a_device_looks_up_its_host_normalised() -> None:
    # A trailing dot could make a DNS search suffix resolve a different
    # controller from the one the stored host names.
    core = install_virtuals(fake_ledfx())
    core.devices = DeviceManager(core, context_of_core(core))
    looked_up: list[str] = []

    async def resolve(host: str) -> IPv4Address:
        looked_up.append(host)
        raise OutputNotReady(f"{host} does not resolve")

    with (
        patch("ledfx.devices.context.look_up", side_effect=resolve),
        pytest.raises(ValueError, match="Could not resolve"),
    ):
        await core.devices.add_new_device(
            "ddp", {"name": "strip", "ip_address": "Strip.Example.", "pixel_count": 1}
        )
    stop_virtuals(core)
    assert looked_up == ["strip.example"]


@pytest.mark.parametrize("error", [socket.gaierror(-2, "unknown"), TimeoutError()])
@pytest.mark.parametrize(
    ("host", "told"),
    [
        ("gone.invalid", ADDRESS_NOT_FOUND(address="gone.invalid")),
        ("someone:hunter2@gone.invalid", ADDRESS_NOT_FOUND(address="gone.invalid")),
        (
            "qlc://someone:hunter2@gone.invalid",
            ADDRESS_NOT_FOUND(address="gone.invalid"),
        ),
        ("someone:hun/ter2@gone.invalid", ADDRESS_NOT_USABLE),
    ],
)
async def test_a_host_that_is_not_found_is_named_for_people(
    error: Exception, host: str, told: Message
) -> None:
    loop = asyncio.get_running_loop()
    with (
        patch.object(loop, "getaddrinfo", AsyncMock(side_effect=error)),
        pytest.raises(OutputNotReady) as refused,
    ):
        await look_up(host)
    assert refused.value.told == told
    assert "ter2" not in str(refused.value)
