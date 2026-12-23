"""Finding Govee lights. Nobody has tried it with a real one yet.

The question and the answer are the examples of Govee's own guide
(https://app-h5.govee.com/user-manual/wlan-guide), with a loopback address."""

import json
from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest

from ledfx import govee_discovery
from ledfx.configuration.models import DeviceEntry
from ledfx.errors import Unavailable
from ledfx.found import FoundDevice, FoundList
from tests.test_utilities.device_core import core_with_devices, find_stand_ins_here
from tests.test_utilities.fake_udp_network import FakeUdpNetwork

DEVICE = "1F:80:C5:32:32:36:72:4E"


def answer(cmd: str = "scan", **identity: object) -> bytes:
    data: dict[str, object] = {
        "ip": "127.0.0.99",  # its own word: who sent it counts
        "device": DEVICE,
        "sku": "Hxxxx",
        "bleVersionHard": "3.01.01",
        "bleVersionSoft": "1.03.01",
        "wifiVersionHard": "1.00.10",
        "wifiVersionSoft": "1.02.03",
    }
    return json.dumps({"msg": {"cmd": cmd, "data": data | identity}}).encode()


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> FakeUdpNetwork:
    network = FakeUdpNetwork()
    network.answers.append((answer(), "127.0.0.5"))
    network.install(monkeypatch, govee_discovery)
    return network


@pytest.fixture
async def core(
    monkeypatch: pytest.MonkeyPatch, network: FakeUdpNetwork
) -> AsyncIterator[MagicMock]:
    find_stand_ins_here(monkeypatch)
    async with core_with_devices(monkeypatch) as core:
        core.found = FoundList(core)
        yield core


async def searched(core: MagicMock) -> list[FoundDevice]:
    found: FoundList = core.found
    await found._search_for("govee", found._finders()["govee"])
    return found.items()


async def test_a_light_that_answers_is_listed(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    [light] = await searched(core)
    assert light == FoundDevice(
        key="govee_" + DEVICE.replace(":", "").lower(),
        kind="device",
        type="govee",
        name="Govee Hxxxx 724E",
        address="127.0.0.5",
        next_step="add",
        # Without its segments, which people have to look up.
        add={"name": "Govee Hxxxx 724E", "ip_address": "127.0.0.5"},
        device_id=None,
        device_count=None,
        ignored=False,
    )
    [(question, from_port)] = network.asked
    assert json.loads(question.packet) == {
        "msg": {"cmd": "scan", "data": {"account_topic": "reserve"}}
    }
    assert (str(question.to), question.port) == ("239.255.255.250", 4001)
    assert from_port == 4002


@pytest.mark.parametrize(
    "other",
    [
        pytest.param(answer("devStatus"), id="a status"),
        pytest.param(govee_discovery.QUESTION.packet, id="a question"),
        pytest.param(answer(device="../../etc"), id="a bad id"),
        pytest.param(answer(device=DEVICE + "/x"), id="an id and more"),
        pytest.param(answer(device=7), id="an id that is a number"),
        pytest.param(answer(sku=None), id="no model"),
        pytest.param(b"[]", id="another JSON"),
        pytest.param(b"\xff", id="no JSON"),
    ],
)
async def test_what_else_comes_is_left_out(
    core: MagicMock, network: FakeUdpNetwork, other: bytes
) -> None:
    network.answers[:] = [(other, "127.0.0.5")]
    assert await searched(core) == []
    assert network.counted == [False]


async def test_a_light_that_ledfx_has_is_known_also_at_another_address(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    """Its status doesn't tell its id: a search does."""
    entry = DeviceEntry(
        id="lamp", type="govee", config={"name": "Lamp", "ip_address": "127.0.0.5"}
    )
    core.config.devices.append(entry)
    core.devices.create_from_config([entry])
    assert await searched(core) == []
    assert entry.hardware_id == DEVICE.replace(":", "").lower()
    network.answers[:] = [(answer(), "127.0.0.6")]
    assert await searched(core) == []


async def test_without_its_port_it_can_not_ask(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    """A light answers to that port only, so another one is of no use."""
    network.taken_ports.add(4002)
    with pytest.raises(Unavailable, match="another program uses the port"):
        await searched(core)
    assert len(network.asked) == 1
