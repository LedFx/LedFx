"""Finding Twinkly Squares. Nobody has tried it with real ones yet.

The answer to the broadcast is the one in xled's tests
(https://github.com/scrool/xled, tests/test_discover.py). What a set of Squares says
of itself has the fields of a log that a user of ioBroker published
(https://github.com/patrickbs96/ioBroker.twinkly/issues/173), with a made-up MAC
address. The string is Home Assistant's
(https://github.com/home-assistant/core, tests/components/twinkly)."""

import asyncio
import socket
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from unittest.mock import MagicMock

import pytest
from aiohttp import web

from ledfx import twinkly_discovery
from ledfx.configuration.models import DeviceEntry
from ledfx.found import FoundDevice, FoundList
from tests.test_utilities.device_core import core_with_devices, find_stand_ins_here
from tests.test_utilities.fake_udp_network import FakeUdpNetwork

ANSWER = b"\xab\x01\xa8\xc0OKTwinkly_A1234B\x00"
MAC = "98:f4:ab:00:00:01"
SQUARES: dict[str, object] = {
    "product_name": "Twinkly",
    "hardware_version": "500",
    "bytes_per_led": 3,
    "led_type": 36,
    "product_code": "TWQ064STW",
    "fw_family": "T",
    "device_name": "Squares",
    "uptime": "188704",
    "mac": MAC,
    "max_supported_led": 3904,
    "number_of_led": 384,
    "led_profile": "RGB",
    "code": 1000,
}
STRING = SQUARES | {"product_code": "TW2016", "number_of_led": 100, "led_type": 1}


@dataclass
class Light:
    """Its HTTP server, and what it was asked."""

    description: object = field(default_factory=lambda: dict(SQUARES))
    answers: bool = True
    sends_elsewhere: bool = False
    status: int = 200
    asked: list[str] = field(default_factory=list)

    async def answer(self, request: web.Request) -> web.Response:
        self.asked.append(f"{request.method} {request.path}")
        if not self.answers:
            await asyncio.sleep(10)
        if self.sends_elsewhere and request.path != "/elsewhere":
            raise web.HTTPFound("/elsewhere")
        return web.json_response(self.description, status=self.status)


@pytest.fixture
async def light(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Light]:
    light = Light()
    app = web.Application()
    app.router.add_route("*", "/{path:.*}", light.answer)
    runner = web.AppRunner(app, shutdown_timeout=0.1)
    await runner.setup()
    listening = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listening.bind(("127.0.0.1", 0))
    await web.SockSite(runner, listening).start()
    port = listening.getsockname()[1]
    monkeypatch.setattr(twinkly_discovery, "HTTP_PORT", port)
    yield light
    await runner.cleanup()


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> FakeUdpNetwork:
    network = FakeUdpNetwork()
    # Each light answers twice, as it is asked twice.
    network.answers += [(ANSWER, "127.0.0.1")] * 2
    network.install(monkeypatch, twinkly_discovery)
    return network


@pytest.fixture
async def core(
    monkeypatch: pytest.MonkeyPatch, network: FakeUdpNetwork, light: Light
) -> AsyncIterator[MagicMock]:
    find_stand_ins_here(monkeypatch)
    async with core_with_devices(monkeypatch) as core:
        core.found = FoundList(core)
        yield core


async def searched(core: MagicMock) -> list[FoundDevice]:
    found: FoundList = core.found
    await found._search_for("twinkly_squares", found._finders()["twinkly_squares"])
    return found.items()


async def test_squares_that_answer_are_listed(
    core: MagicMock, network: FakeUdpNetwork, light: Light
) -> None:
    assert await searched(core) == [
        FoundDevice(
            key="twinkly_squares_" + MAC.replace(":", ""),
            kind="device",
            type="twinkly_squares",
            name="Squares",
            address="127.0.0.1",
            next_step="add",
            add={"name": "Squares", "ip_address": "127.0.0.1", "panel_count": 6},
            device_id=None,
            device_count=None,
            ignored=False,
        )
    ]
    [(question, from_port)] = network.asked
    assert (question.packet, question.port) == (b"\x01discover", 5555)
    assert (question.to, from_port) == (None, None)
    # Once, and no login: that would end another program's.
    assert light.asked == ["GET /xled/v1/gestalt"]


@pytest.mark.parametrize(
    "description",
    [
        pytest.param(STRING, id="a string of lights"),
        pytest.param(SQUARES | {"number_of_led": 0}, id="no panel"),
        pytest.param(SQUARES | {"number_of_led": 64 * 4097}, id="too many panels"),
        pytest.param(SQUARES | {"mac": "../../etc"}, id="a bad MAC address"),
        pytest.param(SQUARES | {"mac": MAC + ":02"}, id="a long MAC address"),
        pytest.param({"code": 1000}, id="no description"),
        pytest.param([], id="another JSON"),
        pytest.param(SQUARES | {"copyright": "x" * 70_000}, id="far too long"),
    ],
)
async def test_what_ledfx_can_not_drive_is_left_out(
    core: MagicMock, light: Light, description: object
) -> None:
    light.description = description
    assert await searched(core) == []
    assert light.asked == ["GET /xled/v1/gestalt"]


async def test_an_error_is_no_description(core: MagicMock, light: Light) -> None:
    light.status = 500
    assert await searched(core) == []


async def test_ledfx_does_not_go_where_a_light_sends_it(
    core: MagicMock, light: Light
) -> None:
    light.sends_elsewhere = True
    assert await searched(core) == []
    assert light.asked == ["GET /xled/v1/gestalt"]


@pytest.mark.parametrize(
    ("data", "sender"),
    [
        pytest.param(b"\x01discover", "127.0.0.1", id="a question"),
        pytest.param(ANSWER.replace(b"OK", b"KO"), "127.0.0.1", id="not OK"),
        pytest.param(ANSWER[:-1], "127.0.0.1", id="cut off"),
        pytest.param(b"", "127.0.0.1", id="nothing"),
        pytest.param(ANSWER, "8.8.8.8", id="from elsewhere"),
    ],
)
async def test_nothing_is_asked_after_another_answer(
    core: MagicMock,
    network: FakeUdpNetwork,
    monkeypatch: pytest.MonkeyPatch,
    data: bytes,
    sender: str,
) -> None:
    asked = MagicMock()
    monkeypatch.setattr(twinkly_discovery, "describe", asked)
    network.answers[:] = [(data, sender)]
    assert await searched(core) == []
    asked.assert_not_called()


async def test_a_light_that_does_not_say_what_it_is_costs_the_others_nothing(
    core: MagicMock,
    network: FakeUdpNetwork,
    light: Light,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(twinkly_discovery, "DESCRIPTION_TIMEOUT_S", 0.1)
    light.answers = False
    async with asyncio.timeout(5):
        assert await searched(core) == []
    light.answers = True
    # Nobody listens at the first address.
    network.answers.insert(0, (ANSWER, "127.0.0.77"))
    monkeypatch.setattr(twinkly_discovery, "DESCRIPTION_TIMEOUT_S", 2)
    assert [item.name for item in await searched(core)] == ["Squares"]


async def test_squares_that_ledfx_has_are_known_also_at_another_address(
    core: MagicMock,
) -> None:
    entry = DeviceEntry(
        id="wall",
        type="twinkly_squares",
        config={"name": "Wall", "ip_address": "127.0.0.1", "panel_count": 6},
    )
    core.config.devices.append(entry)
    core.devices.create_from_config([entry])
    assert await searched(core) == []
    assert entry.hardware_id == "98f4ab000001"
    [device] = core.devices.values()
    device.update_config({"ip_address": "127.0.0.9"})
    device.store_hardware_id("98f4ab000001")
    assert await searched(core) == []


async def test_a_stranger_can_not_have_ledfx_ask_without_end(
    core: MagicMock, network: FakeUdpNetwork, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []
    at_once = most_at_once = 0

    async def describe(session: object, address: str) -> None:
        nonlocal at_once, most_at_once
        asked.append(address)
        at_once += 1
        most_at_once = max(most_at_once, at_once)
        await asyncio.sleep(0)
        at_once -= 1

    monkeypatch.setattr(twinkly_discovery, "describe", describe)
    network.answers[:] = [(ANSWER, f"127.0.1.{n}") for n in range(250)]
    assert await searched(core) == []
    assert len(asked) == twinkly_discovery.MOST_ASKED
    assert most_at_once == twinkly_discovery.ASKED_AT_ONCE
