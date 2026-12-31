"""Finding Zengge / MagicHome lights. Nobody has tried it with a real one yet.

The lights' answers are packets that flux_led's tests hold
(https://github.com/lightinglibs/flux_led, tests/test_aio.py). The others' are what
pysolarmanv5's stand-in for a solar logger
(https://github.com/jmccrohan/pysolarmanv5, utils/solarman_discovery_reply.py) and
the honeypot glutton (https://github.com/mushorg/glutton, docs/protocols/hiflying.md)
send. The addresses are changed to loopback."""

from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest

from ledfx import zengge_discovery
from ledfx.configuration.models import DeviceEntry
from ledfx.devices import Device
from ledfx.errors import Unavailable
from ledfx.finding import moved_devices
from ledfx.found import FoundDevice, FoundList
from ledfx.zengge_discovery import read_answer
from tests.test_utilities.device_core import core_with_devices, find_stand_ins_here
from tests.test_utilities.fake_udp_network import FakeUdpNetwork
from tests.test_utilities.logged import logged

# The address is its own word: who sent it counts.
BULB = b"127.0.0.99,DC4F22E6462E,AK001-ZJ200"
MAC = "dc4f22e6462e"


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> FakeUdpNetwork:
    network = FakeUdpNetwork()
    network.answers.append((BULB, "127.0.0.5"))
    network.install(monkeypatch, zengge_discovery)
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
    await found._search_for("zengee", found._finders()["zengee"])
    return found.items()


def store_device(core: MagicMock, type: str, ip_address: str) -> DeviceEntry:
    """One that LedFx has, without knowing its MAC address."""
    entry = DeviceEntry(
        id=f"my-{type}", type=type, config={"name": type, "ip_address": ip_address}
    )
    core.config.devices.append(entry)
    core.devices.create_from_config([entry])
    return entry


async def test_a_light_that_answers_is_listed(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    assert await searched(core) == [
        FoundDevice(
            key=f"zengee_{MAC}",
            kind="device",
            type="zengee",
            name="MagicHome E6462E",
            address="127.0.0.5",
            next_step="add",
            add={"name": "MagicHome E6462E", "ip_address": "127.0.0.5"},
            device_id=None,
            device_count=None,
            ignored=False,
        )
    ]
    [(question, from_port)] = network.asked
    assert (question.packet, question.port) == (b"HF-A11ASSISTHREAD", 48899)
    assert question.to is None  # the broadcast address of each network
    assert from_port == 48899


@pytest.mark.parametrize(
    "module", [b"AK001-ZJ2145", b"HF-LPB100-ZJ200", b"HF-A11-ZJ002", b"AK001-ZJ100"]
)
def test_the_modules_that_are_made_for_lights(module: bytes) -> None:
    assert read_answer(b"127.0.0.5,DC4F22E6462E," + module, "127.0.0.5") is not None


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(b"HF-A11ASSISTHREAD", id="LedFx's own question"),
        pytest.param(b"127.0.0.5,34EAE7B0C1D2,1234567890", id="a solar logger"),
        pytest.param(b"127.0.0.5,ACCF23123456,HF-LPB100", id="any such module"),
        pytest.param(b"127.0.0.5,DC4F22E6462E", id="no module"),
        pytest.param(b"127.0.0.5,DC4F22,AK001-ZJ200", id="a short MAC address"),
        pytest.param(BULB + b"\xff\x00", id="noise behind it"),
        pytest.param(b"", id="nothing"),
    ],
)
async def test_what_else_answers_is_left_out(
    core: MagicMock, network: FakeUdpNetwork, answer: bytes
) -> None:
    network.answers[:] = [(answer, "127.0.0.5")]
    assert await searched(core) == []
    assert network.counted == [False]


async def test_it_asks_from_another_port_when_that_one_is_taken(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    network.taken_ports.add(48899)
    assert len(await searched(core)) == 1
    assert [from_port for _, from_port in network.asked] == [48899, None]


async def test_it_says_that_it_can_not_ask(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    network.has_failed = True
    with pytest.raises(Unavailable, match="Network is unreachable"):
        await searched(core)


async def test_a_light_that_ledfx_has_is_known_also_at_another_address(
    core: MagicMock, network: FakeUdpNetwork, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx's connection to it doesn't tell its MAC address: a search does."""
    entry = store_device(core, "zengee", "127.0.0.5")
    assert await searched(core) == []
    assert entry.hardware_id == MAC
    core.config_store.request_save.assert_called()
    network.answers[:] = [(BULB, "127.0.0.6")]
    assert await searched(core) == []
    # Once LedFx can't reach it any more, it offers the new address.
    [device] = core.devices.values()
    monkeypatch.setattr(type(device), "online", False)
    [moved] = await searched(core)
    assert (moved.next_step, moved.device_id) == ("change_address", "my-zengee")
    assert (moved.address, moved.add) == ("127.0.0.6", None)


async def look_again(core: MagicMock) -> None:
    """For the one light that is listed."""
    [(key, entry)] = core.found._entries.items()
    devices = moved_devices(core, entry.type, entry.seen)
    await core.found._look_again_and_follow(key, entry, devices)


async def test_two_devices_for_one_light_both_follow_it(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    first = store_device(core, "zengee", "127.0.0.5")
    second = DeviceEntry(
        id="twice", type="zengee", config={"name": "Twice", "ip_address": "127.0.0.5"}
    )
    core.config.devices.append(second)
    core.devices.create_from_config([second])
    await searched(core)
    assert (first.hardware_id, second.hardware_id) == (MAC, MAC)
    network.answers[:] = [(BULB, "127.0.0.6")]
    await searched(core)
    await look_again(core)
    assert [device.config.ip_address for device in core.devices.values()] == [
        "127.0.0.6",
        "127.0.0.6",
    ]
    assert (first.hardware_id, second.hardware_id) == (MAC, MAC)


async def test_a_second_device_for_a_light_that_ledfx_knows_follows_it_too(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    first = store_device(core, "zengee", "127.0.0.5")
    await searched(core)
    assert first.hardware_id == MAC
    second = DeviceEntry(
        id="twice", type="zengee", config={"name": "Twice", "ip_address": "127.0.0.5"}
    )
    core.config.devices.append(second)
    core.devices.create_from_config([second])
    await searched(core)
    assert second.hardware_id == MAC


async def test_one_of_two_devices_moves_though_the_other_can_not(
    core: MagicMock,
    network: FakeUdpNetwork,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    store_device(core, "zengee", "127.0.0.5")
    second = DeviceEntry(
        id="twice", type="zengee", config={"name": "Twice", "ip_address": "127.0.0.5"}
    )
    core.config.devices.append(second)
    core.devices.create_from_config([second])
    devices = list(core.devices.values())
    follow = core.devices.follow_to

    def follow_but_the_first(device: Device, address: str) -> None:
        if device is devices[0]:
            raise ValueError("no")
        follow(device, address)

    monkeypatch.setattr(core.devices, "follow_to", follow_but_the_first)
    assert not core.found._move_all(devices, "127.0.0.6")
    assert [device.config.ip_address for device in devices] == [
        "127.0.0.5",
        "127.0.0.6",
    ]
    (warning,) = logged(caplog, "ledfx.found")
    assert "127.0.0.6" in warning.getMessage()


async def test_an_address_that_one_of_two_gets_by_hand_meanwhile_stays(
    core: MagicMock, network: FakeUdpNetwork, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While LedFx looks again for the light of both."""
    store_device(core, "zengee", "127.0.0.5")
    second = DeviceEntry(
        id="twice", type="zengee", config={"name": "Twice", "ip_address": "127.0.0.5"}
    )
    core.config.devices.append(second)
    core.devices.create_from_config([second])
    await searched(core)
    network.answers[:] = [(BULB, "127.0.0.6")]
    await searched(core)
    look = core.found._new_address

    async def look_while_somebody_types(*args: object) -> str | None:
        address: str | None = await look(*args)
        typed = {"ip_address": "127.0.0.9"}
        core.devices.update_device_config(core.devices.get("twice"), typed)
        return address

    monkeypatch.setattr(core.found, "_new_address", look_while_somebody_types)
    await look_again(core)
    assert core.devices.get("twice").config.ip_address == "127.0.0.9"


async def test_another_one_at_its_address_does_not_become_it(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    entry = store_device(core, "zengee", "127.0.0.5")
    await searched(core)
    network.answers[:] = [(BULB.replace(b"E6462E", b"000001"), "127.0.0.5")]
    await searched(core)
    assert entry.hardware_id == MAC


async def test_a_light_that_ledfx_has_does_not_become_a_second_device(
    core: MagicMock, network: FakeUdpNetwork
) -> None:
    """It can get the address of one that is off, and that LedFx doesn't know yet."""
    mine = store_device(core, "zengee", "127.0.0.5")
    await searched(core)
    other = DeviceEntry(
        id="off", type="zengee", config={"name": "Off", "ip_address": "127.0.0.6"}
    )
    core.config.devices.append(other)
    core.devices.create_from_config([other])
    network.answers[:] = [(BULB, "127.0.0.6")]
    await searched(core)
    assert (mine.hardware_id, other.hardware_id) == (MAC, None)


async def test_a_device_of_another_type_gets_no_mac_address(core: MagicMock) -> None:
    entry = store_device(core, "ddp", "127.0.0.5")
    assert await searched(core) == []
    assert entry.hardware_id is None
