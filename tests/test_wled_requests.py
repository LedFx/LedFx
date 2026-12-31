"""WLED's JSON API helpers: what they ask, and that every answer ends."""

import asyncio
import threading
from collections.abc import AsyncGenerator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import requests
from pydantic import ValidationError

from ledfx.api.devices import DevicesEndpoint
from ledfx.devices import DeviceManager
from ledfx.devices.wled import WLEDDevice
from ledfx.errors import AddressInUse, field_error
from ledfx.messages import BadValue
from ledfx.utils import WLED, WLEDNoAnswer, WLEDRefused
from ledfx.wled_discovery import WLED_FINDER
from tests.test_utilities.device_context import context_of_core, device_context
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_wled_http import http_answered_by
from tests.test_utilities.sentences import key_of, refused_with
from tests.test_utilities.v1_requests import call_v1
from tests.test_utilities.virtuals_core import install_virtuals, stop_virtuals

# What a test's server does with a connection.
Answer = Callable[[asyncio.StreamWriter], Awaitable[None]]
HEAD = b"HTTP/1.1 200 OK\r\n"


@asynccontextmanager
async def wled_that(answer: Answer) -> AsyncGenerator[WLED, None]:
    """A server on loopback that answers each request so."""

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await reader.readuntil(b"\r\n\r\n")
            await answer(writer)
        except ConnectionError:
            pass  # LedFx left
        finally:
            writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    try:
        yield WLED(f"127.0.0.1:{server.sockets[0].getsockname()[1]}")
    finally:
        server.close()


async def drip(writer: asyncio.StreamWriter, data: bytes) -> None:
    while True:
        writer.write(data)
        await writer.drain()
        await asyncio.sleep(0.02)


async def a_header_a_little_at_a_time(writer: asyncio.StreamWriter) -> None:
    writer.write(HEAD + b"X-Slow: ")
    await drip(writer, b"x")


async def a_body_a_little_at_a_time(writer: asyncio.StreamWriter) -> None:
    writer.write(HEAD + b"\r\n")
    await drip(writer, b" ")


async def a_body_without_end(writer: asyncio.StreamWriter) -> None:
    writer.write(HEAD + b"\r\n")
    while True:
        writer.write(b" " * 65536)
        await writer.drain()


async def json_nested_deeply(writer: asyncio.StreamWriter) -> None:
    writer.write(HEAD + b"\r\n" + b"[" * 200_000 + b"]" * 200_000)


async def nothing(writer: asyncio.StreamWriter) -> None:
    """Close the connection."""


async def an_error(writer: asyncio.StreamWriter) -> None:
    writer.write(b"HTTP/1.1 501 Not Implemented\r\n\r\n")


@pytest.mark.parametrize(
    "answer",
    [a_header_a_little_at_a_time, a_body_a_little_at_a_time, a_body_without_end],
)
async def test_an_answer_that_never_ends_is_given_up(
    monkeypatch: pytest.MonkeyPatch, answer: Answer
) -> None:
    monkeypatch.setattr("ledfx.utils.WLED_ANSWER_LIMIT_S", 0.5)
    async with wled_that(answer) as wled, asyncio.timeout(10):
        with pytest.raises(WLEDNoAnswer):
            await wled.get_config()


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (json_nested_deeply, ValueError),
        (nothing, WLEDNoAnswer),
        (an_error, WLEDRefused),
    ],
)
@pytest.mark.usefixtures("collects_no_garbage")
async def test_a_bad_answer_is_a_value_error(
    answer: Answer, error: type[ValueError]
) -> None:
    async with wled_that(answer) as wled:
        with pytest.raises(error):
            await wled.get_config()


async def test_a_name_cut_off_within_a_character_does_not_lose_the_wled() -> None:
    """WLED keeps a name's first 32 bytes, so an umlaut can lose its second."""

    async def cut_off_name(writer: asyncio.StreamWriter) -> None:
        writer.write(HEAD + b'\r\n{"brand": "WLED", "name": "K\xc3"}')

    async with wled_that(cut_off_name) as wled:
        config = await wled.get_config()
    assert config["name"] == "K\N{REPLACEMENT CHARACTER}"


async def test_a_wled_that_says_nothing_is_not_given_the_whole_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def silence(writer: asyncio.StreamWriter) -> None:
        await asyncio.sleep(10)

    monkeypatch.setattr("ledfx.utils.WLED_INFO_TIMEOUT_S", 0.1)
    monkeypatch.setattr("ledfx.utils.WLED_ANSWER_LIMIT_S", 60.0)
    async with wled_that(silence) as wled, asyncio.timeout(5):
        with pytest.raises(WLEDNoAnswer):
            await wled.get_config()


async def test_a_proxy_in_the_environment_is_not_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def info(writer: asyncio.StreamWriter) -> None:
        writer.write(HEAD + b'\r\n{"brand": "WLED"}')

    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")  # nothing is there
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    async with wled_that(info) as wled:
        assert await wled.get_config() == {"brand": "WLED"}


async def test_an_endless_answer_is_cut_off_at_its_size_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("ledfx.utils.WLED_ANSWER_LIMIT_S", 60.0)
    monkeypatch.setattr("ledfx.utils.WLED_ANSWER_LIMIT_BYTES", 100_000)
    async with wled_that(a_body_without_end) as wled, asyncio.timeout(5):
        with pytest.raises(WLEDNoAnswer):
            await wled.get_config()


async def test_it_asks_for_the_info_and_reads_the_name() -> None:
    requests_seen: list[bytes] = []

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        requests_seen.append(head.partition(b"\r\n")[0])
        writer.write(HEAD + b'\r\n{"brand": "WLED", "name": "K\xc3\xbcche"}')
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    wled = WLED(f"127.0.0.1:{server.sockets[0].getsockname()[1]}")
    assert (await wled.get_config())["name"] == "Küche"
    server.close()
    assert requests_seen == [b"GET /json/info HTTP/1.1"]


async def test_two_adds_of_one_wled_address_register_one_device() -> None:
    """The JSON API request runs in the executor, so a second add of the
    same address can pass the duplicate check while the first waits for
    its reply. The address is checked again before the device registers."""
    core = install_virtuals(fake_ledfx())
    core.loop = asyncio.get_running_loop()
    core.thread_executor = ThreadPoolExecutor(max_workers=2)
    core.devices = DeviceManager(core, context_of_core(core))
    both_requests_sent = threading.Barrier(2, timeout=2)

    def get(url: str, *, timeout: float) -> requests.Response:
        # Neither add gets its reply until both have asked.
        both_requests_sent.wait()
        reply = requests.Response()
        reply.status_code = 200
        reply._content = (
            b'{"brand": "WLED", "name": "Kitchen", "mac": "aabbccddeeff",'
            b' "vid": 2304090, "leds": {"count": 30, "rgbw": false}}'
        )
        return reply

    async def resolve(host: str) -> IPv4Address:
        return IPv4Address(host)

    with (
        patch("ledfx.utils.WLED._http", http_answered_by(get)),
        patch("ledfx.devices.context.look_up", side_effect=resolve),
        patch.object(WLEDDevice, "async_initialize", AsyncMock()),
    ):
        outcomes = await asyncio.gather(
            core.devices.add_new_device("wled", {"ip_address": "192.0.2.7"}),
            core.devices.add_new_device("wled", {"ip_address": "192.0.2.7"}),
            return_exceptions=True,
        )
    core.thread_executor.shutdown(wait=True)
    stop_virtuals(core)

    refusals = [
        outcome
        for outcome in outcomes
        if isinstance(outcome, AddressInUse)
        and key_of(outcome.told) == "wled_added_already"
    ]
    assert len(refusals) == 1, outcomes
    assert [device.name for device in core.devices.values()] == ["Kitchen"]
    assert [entry.id for entry in core.config.devices] == core.devices.ids()


def kitchen_reply(url: str, *, timeout: float) -> requests.Response:
    reply = requests.Response()
    reply.status_code = 200
    reply._content = (
        b'{"brand": "WLED", "name": "Kitchen", "mac": "aabbccddeeff",'
        b' "vid": 2304090, "leds": {"count": 30, "rgbw": false}}'
    )
    return reply


async def resolve_to_one_address(host: str) -> IPv4Address:
    return IPv4Address("192.0.2.7")


class LedCountReply:
    """A WLED device's json/info reply, with the LED count given as JSON:
    null from a device still starting up."""

    def __init__(self, count_json: str) -> None:
        self.count_json = count_json

    def __call__(self, url: str, *, timeout: float) -> requests.Response:
        reply = requests.Response()
        reply.status_code = 200
        reply._content = (
            b'{"brand": "WLED", "name": "Kitchen", "mac": "aabbccddeeff",'
            b' "vid": 2304090, "leds": {"count": '
            + self.count_json.encode()
            + b', "rgbw": false}}'
        )
        return reply


# true: bool subclasses int, and the config would store it as 1.
@pytest.mark.parametrize("count_json", ["null", "true"])
async def test_a_wled_that_reports_no_leds_is_not_added(
    count_json: str,
) -> None:
    core = install_virtuals(fake_ledfx())
    core.loop = asyncio.get_running_loop()
    core.devices = DeviceManager(core, context_of_core(core))
    with (
        patch("ledfx.utils.WLED._http", http_answered_by(LedCountReply(count_json))),
        patch("ledfx.devices.context.look_up", side_effect=resolve_to_one_address),
        patch.object(WLEDDevice, "async_initialize", AsyncMock()),
        refused_with(BadValue, "wled_led_count_not_usable"),
    ):
        await core.devices.add_new_device("wled", {"ip_address": "192.0.2.7"})
    assert list(core.devices.values()) == []
    assert core.config.devices == []
    stop_virtuals(core)


def cut_off_name_reply(url: str, *, timeout: float) -> requests.Response:
    """WLED keeps a name's first 32 bytes, here two of an emoji's four."""
    reply = kitchen_reply(url, timeout=timeout)
    reply._content = reply.content.replace(
        b"Kitchen", b"Kitchen lights, all of them, \xf0\x9f"
    )
    return reply


async def test_a_wled_whose_name_was_cut_off_within_a_character_is_added() -> None:
    core = install_virtuals(fake_ledfx())
    core.loop = asyncio.get_running_loop()
    core.devices = DeviceManager(core, context_of_core(core))
    with (
        patch("ledfx.utils.WLED._http", http_answered_by(cut_off_name_reply)),
        patch("ledfx.devices.context.look_up", side_effect=resolve_to_one_address),
        patch.object(WLEDDevice, "async_initialize", AsyncMock()),
    ):
        await core.devices.add_new_device("wled", {"ip_address": "192.0.2.7"})
    [entry] = core.config.devices
    assert (
        entry.config["name"] == "Kitchen lights, all of them, \N{REPLACEMENT CHARACTER}"
    )
    stop_virtuals(core)


async def test_a_wled_add_compares_the_host_as_it_is_stored() -> None:
    # "WLED.Local." and "wled.local" are one host: the second add is the
    # same device, even before either address was looked up by the device.
    core = install_virtuals(fake_ledfx())
    core.loop = asyncio.get_running_loop()
    core.devices = DeviceManager(core, context_of_core(core))
    with (
        patch("ledfx.utils.WLED._http", http_answered_by(kitchen_reply)),
        patch("ledfx.devices.context.look_up", side_effect=resolve_to_one_address),
        patch.object(WLEDDevice, "async_initialize", AsyncMock()),
    ):
        await core.devices.add_new_device("wled", {"ip_address": "wled.local"})
        with refused_with(AddressInUse, "wled_added_already"):
            await core.devices.add_new_device("wled", {"ip_address": "WLED.Local."})
    stop_virtuals(core)


async def test_a_wled_add_at_an_ipv6_address_gets_the_ipv4_guidance() -> None:
    core = install_virtuals(fake_ledfx())
    core.loop = asyncio.get_running_loop()
    core.thread_executor = None
    core.devices = DeviceManager(core, context_of_core(core))
    with pytest.raises(ValidationError) as refused:
        await core.devices.add_new_device("wled", {"ip_address": "::1"})
    [error] = refused.value.errors()
    assert field_error(error).type == "address_is_ipv6"
    stop_virtuals(core)


async def test_probing_a_wled_asks_only_for_its_info() -> None:
    """Its sync settings (json/cfg) were read too, and nothing used them."""
    requested: list[str] = []

    def get(url: str, *, timeout: float) -> requests.Response:
        requested.append(url)
        return kitchen_reply(url, timeout=timeout)

    # Never probed: initialising waits for the probe.
    device = WLEDDevice(
        device_context(),
        WLEDDevice.Config.model_validate(
            {"name": "kitchen", "ip_address": "127.0.0.1"}
        ),
    )
    with patch("ledfx.utils.WLED._http", http_answered_by(get)):
        await device.async_initialize()
    assert requested == ["http://127.0.0.1/json/info"]
    await device.async_shutdown()


def no_nodes_reply(url: str, *, timeout: float) -> requests.Response:
    reply = requests.Response()
    reply.status_code = 200
    reply._content = b'{"nodes": []}'
    return reply


async def test_a_wled_that_was_never_probed_still_answers_for_its_nodes() -> None:
    """The add endpoint asks a new WLED for its nodes. If the device's own
    probe had failed, its JSON API helper was None there."""
    requested: list[str] = []

    def get(url: str, *, timeout: float) -> requests.Response:
        requested.append(url)
        return no_nodes_reply(url, timeout=timeout)

    device = WLEDDevice(
        device_context(),
        WLEDDevice.Config.model_validate(
            {"name": "kitchen", "ip_address": "wled-kitchen.local", "pixel_count": 30}
        ),
    )
    with patch("ledfx.utils.WLED._http", http_answered_by(get)):
        nodes = await device.wled.get_nodes()
    assert nodes == {"nodes": []}
    assert requested == ["http://wled-kitchen.local/json/nodes"]
    await device.async_shutdown()


@pytest.mark.parametrize("body", [b"null", b"[]", b'["brand"]', b"<html>"])
async def test_nobody_is_at_an_address_where_something_else_answers(
    body: bytes,
) -> None:
    async def answer(writer: asyncio.StreamWriter) -> None:
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body))
        writer.write(body)
        await writer.drain()

    who_is_at = WLED_FINDER.who_is_at
    assert who_is_at is not None
    async with wled_that(answer) as wled:
        assert await who_is_at(fake_ledfx(), wled.ip_address) is None


async def test_a_slow_wled_still_tells_its_segments() -> None:
    """An ESP8266 can take over a second to answer."""

    async def slowly(writer: asyncio.StreamWriter) -> None:
        await asyncio.sleep(1)
        writer.write(HEAD + b'\r\n{"seg": [{"id": 0}]}')

    async with wled_that(slowly) as wled, asyncio.timeout(5):
        assert await wled.get_segments() == [{"id": 0}]


@pytest.mark.parametrize(
    ("delay", "body", "nodes"),
    [(1, b'{"nodes": []}', []), (0, b"<html>", None)],
)
async def test_a_wled_is_added_however_it_answers_for_its_nodes(
    delay: int, body: bytes, nodes: list[object] | None
) -> None:
    """The device is added before its nodes are asked for."""

    async def answer(writer: asyncio.StreamWriter) -> None:
        await asyncio.sleep(delay)
        writer.write(HEAD + b"\r\n" + body)

    async with wled_that(answer) as wled, asyncio.timeout(5):
        device = MagicMock(type="wled", config={}, id="kitchen", virtuals=[])
        device.name = "kitchen"
        device.wled = wled
        ledfx = fake_ledfx()
        ledfx.devices.add_new_device = AsyncMock(return_value=device)
        with patch.object(DevicesEndpoint, "_own_virtual_id", return_value=None):
            status, reply = await call_v1(
                DevicesEndpoint(ledfx), "POST", {"type": "wled", "config": {}}
            )

    assert status == 200
    assert reply["status"] == "success"
    assert reply.get("nodes") == nodes
