"""DMX Input's port: opening, closing, and what it takes from strangers."""

import asyncio
import socket
from collections.abc import AsyncIterator
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx.configuration.models import IntegrationEntry
from ledfx.devices.utils.shared_udp_socket import SharedUdpSocket
from ledfx.errors import Unavailable
from ledfx.integrations import IntegrationManager, Status, dmx_input
from ledfx.integrations.dmx_input import (
    MAX_REPLIES_PER_SECOND,
    MAX_UNMAPPED_UNIVERSES,
    DMXInput,
    _ArtNetPort,
    parse_artdmx,
)
from ledfx.trouble import TroubleCode
from ledfx.udp_reading import MAX_ERRORS_IN_A_ROW
from ledfx.udp_search import Question
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.ports import port_of_its_own
from tests.test_utilities.sentences import key_of, refused_with

ARTPOLL = b"Art-Net\x00\x00\x20\x00\x0e\x00\x00"


def artdmx(universe: int, dmx: bytes) -> bytes:
    head = b"Art-Net\x00\x00\x50\x00\x0e\x00\x00"
    return head + universe.to_bytes(2, "little") + len(dmx).to_bytes(2, "big") + dmx


@pytest.fixture
async def core() -> AsyncIterator[MagicMock]:
    core = fake_ledfx()
    core.loop = asyncio.get_running_loop()
    core.config.integrations.append(
        IntegrationEntry(
            id="dmx",
            type="dmx_input",
            active=True,
            config=settings(port_of_its_own()),
        )
    )
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)
    yield core
    await core.integrations.close_all_connections()


def settings(port: int, **changes: object) -> dict[str, object]:
    return {"name": "DMX", "bind_address": "127.0.0.1", "port": port, **changes}


def running(core: MagicMock) -> DMXInput:
    return core.integrations.get("dmx")


async def settled(integration: DMXInput) -> Status:
    """Its status once it no longer connects or disconnects."""
    async with asyncio.timeout(5):
        while integration.status in (Status.CONNECTING, Status.DISCONNECTING):
            await asyncio.sleep(0.01)
    return integration.status


async def test_new_settings_take_over_the_same_port(core: MagicMock) -> None:
    await core.integrations.activate_integrations()
    old = running(core)
    assert await settled(old) == Status.CONNECTED

    await core.integrations.update("dmx", settings(old.config.port, update_fps=30))

    new = running(core)
    assert new is not old
    assert await settled(new) == Status.CONNECTED
    assert new.trouble is None


async def test_a_port_that_is_taken_is_a_trouble(core: MagicMock) -> None:
    integration = running(core)
    port = integration.config.port
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other:
        other.bind(("127.0.0.1", port))
        await integration.activate()
        assert await settled(integration) == Status.DISCONNECTED
    assert integration.trouble is not None
    assert key_of(integration.trouble.told) == "port_in_use"
    assert integration.trouble.code == TroubleCode.IN_USE

    await integration.activate()
    assert await settled(integration) == Status.CONNECTED
    assert integration.trouble is None


async def test_it_waits_while_ledfx_searches_from_the_port(core: MagicMock) -> None:
    """A search for Art-Net nodes needs Art-Net's port too, for some seconds."""
    integration = running(core)
    search = SharedUdpSocket.acquire(integration.config.port)
    async with search.turn:
        await integration.activate()
        await asyncio.sleep(0.05)
        assert integration.status == Status.CONNECTING
    search.release()
    assert await settled(integration) == Status.CONNECTED
    assert integration.trouble is None


async def test_a_search_that_starts_while_it_opens_does_not_keep_it_out(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As at LedFx's start, when both begin."""
    integration = running(core)
    look_up = core.loop.getaddrinfo
    searches: list[asyncio.Task[None]] = []

    async def search() -> None:
        lease = SharedUdpSocket.acquire(integration.config.port)
        async with lease.turn:
            await asyncio.sleep(0.05)
        lease.release()

    async def look_up_meanwhile(*args: object, **kwargs: object) -> object:
        searches.append(asyncio.create_task(search()))
        await asyncio.sleep(0.01)
        return await look_up(*args, **kwargs)

    monkeypatch.setattr(core.loop, "getaddrinfo", look_up_meanwhile)
    await core.integrations.activate_integrations()
    assert await settled(integration) == Status.CONNECTED
    await asyncio.gather(*searches)


async def test_a_search_says_that_the_port_closed_meanwhile(core: MagicMock) -> None:
    """Else each node that didn't answer would count as gone."""
    integration = running(core)
    await integration.activate()
    assert await settled(integration) == Status.CONNECTED
    here = Question(b"", integration.config.port, IPv4Address("127.0.0.1"), ())
    take = AsyncMock()
    await integration.ask_nodes(here, 0.01, take)
    search = asyncio.create_task(integration.ask_nodes(here, 0.2, take))
    await asyncio.sleep(0.01)
    await integration.deactivate()
    with refused_with(Unavailable, "dmx_input_closed_its_port"):
        await search
    with refused_with(Unavailable, "dmx_input_closed_its_port"):
        await integration.ask_nodes(here, 0.01, take)


async def test_an_address_of_another_computer_is_a_trouble(core: MagicMock) -> None:
    await core.integrations.update("dmx", settings(6454, bind_address="192.0.2.1"))
    integration = running(core)
    assert await settled(integration) == Status.DISCONNECTED
    assert integration.trouble is not None
    assert key_of(integration.trouble.told) == "address_not_of_this_computer"
    assert integration.trouble.code == TroubleCode.SETTINGS


async def test_switched_off_and_on_at_once_it_listens_once(core: MagicMock) -> None:
    integration = running(core)
    await integration.activate()
    await integration.deactivate()
    await integration.activate()
    assert await settled(integration) == Status.CONNECTED
    await integration.deactivate()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other:
        other.bind(("127.0.0.1", integration.config.port))  # it is free


async def test_it_may_ask_a_whole_network_for_nodes(core: MagicMock) -> None:
    """Else the system refuses a packet to a broadcast address."""
    integration = running(core)
    await integration.activate()
    assert await settled(integration) == Status.CONNECTED
    assert integration._port is not None
    sock = integration._port._sock
    assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST)


async def channels_heard(integration: DMXInput, universe: int) -> list[int]:
    """What it heard on a universe, once it has heard anything there."""
    async with asyncio.timeout(5):
        while str(universe) not in integration.get_live_dmx():
            await asyncio.sleep(0.01)
    return integration.get_live_dmx()[str(universe)]


async def test_it_hears_on_after_an_answer_that_nobody_took(core: MagicMock) -> None:
    """Windows reports such an answer as an error of the port, at the next read."""
    integration = running(core)
    await integration.activate()
    assert await settled(integration) == Status.CONNECTED
    port = ("127.0.0.1", integration.config.port)
    for universe in range(3):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as desk:
            desk.sendto(ARTPOLL, port)  # and it doesn't listen where answers go
            desk.sendto(artdmx(universe, bytes([1, 2, 3])), port)
        assert await channels_heard(integration, universe) == [1, 2, 3]
    assert integration.status == Status.CONNECTED


async def test_answers_come_from_the_port_it_listens_on(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Art-Net has one port, for the sender and for the receiver."""
    integration = running(core)
    await integration.activate()
    assert await settled(integration) == Status.CONNECTED
    port = ("127.0.0.1", integration.config.port)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as desk:
        desk.bind(("127.0.0.1", 0))
        desk.settimeout(5)
        monkeypatch.setattr(dmx_input, "ARTNET_PORT", desk.getsockname()[1])
        desk.sendto(ARTPOLL, port)
        reply, sender = await asyncio.to_thread(desk.recvfrom, 1000)
    assert (len(reply), sender) == (239, port)


def fail_to_read(monkeypatch: pytest.MonkeyPatch, core: MagicMock, times: int) -> None:
    """Have reading from a port fail so many times, and then work."""
    read = core.loop.sock_recvfrom
    failures = iter(range(times))

    async def fails(sock: socket.socket, size: int) -> tuple[bytes, tuple[str, int]]:
        if next(failures, None) is not None:
            raise ConnectionResetError(10054, "as on Windows")
        return await read(sock, size)

    monkeypatch.setattr(core.loop, "sock_recvfrom", fails)


async def test_reading_goes_on_after_errors(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one above, for the systems that report no such error."""
    fail_to_read(monkeypatch, core, times=MAX_REPLIES_PER_SECOND)
    integration = running(core)
    await integration.activate()
    assert await settled(integration) == Status.CONNECTED
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as desk:
        desk.sendto(artdmx(0, bytes([1])), ("127.0.0.1", integration.config.port))
    assert await channels_heard(integration, 0) == [1]


async def test_reading_goes_on_after_a_packet_that_breaks_something(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    parse = parse_artdmx

    def breaks_on_universe_0(data: bytes) -> tuple[int, bytes] | None:
        parsed = parse(data)
        assert parsed is not None and parsed[0] != 0
        return parsed

    monkeypatch.setattr(dmx_input, "parse_artdmx", breaks_on_universe_0)
    integration = running(core)
    await integration.activate()
    assert await settled(integration) == Status.CONNECTED
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as desk:
        for universe in range(2):
            desk.sendto(
                artdmx(universe, bytes([1])), ("127.0.0.1", integration.config.port)
            )
    assert await channels_heard(integration, 1) == [1]


async def test_an_error_that_asyncio_does_not_raise_counts_too(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Windows it gives no data and no address for an answer nobody took."""

    async def nothing(sock: socket.socket, size: int) -> tuple[bytes, None]:
        return b"", None

    monkeypatch.setattr(core.loop, "sock_recvfrom", nothing)
    integration = running(core)
    await integration.activate()
    async with asyncio.timeout(5):
        while integration.trouble is None:
            await asyncio.sleep(0.01)
    assert integration.status == Status.DISCONNECTED


async def test_a_port_that_it_can_not_read_any_more_is_a_trouble(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    fail_to_read(monkeypatch, core, times=MAX_ERRORS_IN_A_ROW)
    integration = running(core)
    await integration.activate()
    async with asyncio.timeout(5):
        while integration.trouble is None:
            await asyncio.sleep(0.01)
    assert integration.status == Status.DISCONNECTED
    assert key_of(integration.trouble.told) == "port_not_readable"
    assert integration.trouble.code == TroubleCode.LOCAL

    await integration.activate()  # it has let go of the port
    assert await settled(integration) == Status.CONNECTED
    assert integration.trouble is None


def test_a_stranger_gets_few_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    monkeypatch.setattr("ledfx.integrations.dmx_input.time.monotonic", lambda: now[0])
    sock = MagicMock(spec=socket.socket)
    port = _ArtNetPort(sock, MagicMock(), "10.0.0.1", 6454)
    for _ in range(1000):
        port.take(ARTPOLL, "10.0.0.2")
    assert sock.sendto.call_count == MAX_REPLIES_PER_SECOND
    reply, address = sock.sendto.call_args.args
    assert (len(reply), address) == (239, ("10.0.0.2", 6454))
    now[0] += 1
    port.take(ARTPOLL, "10.0.0.2")
    assert sock.sendto.call_count == MAX_REPLIES_PER_SECOND + 1


def test_a_packet_with_more_than_a_universe_is_refused() -> None:
    assert parse_artdmx(artdmx(0, bytes(512))) == (0, bytes(512))
    assert parse_artdmx(artdmx(0, bytes(513))) is None


def test_a_flood_of_universes_does_not_push_out_a_mapped_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [1000.0]
    monkeypatch.setattr("ledfx.integrations.dmx_input.time.monotonic", lambda: now[0])
    mapping = {"type": "color", "universe": 7, "virtual_id": "v"}
    integration = DMXInput(fake_ledfx(), DMXInput.Config(), False, [mapping])
    for universe in range(1000):
        now[0] += 0.001
        integration._on_dmx("10.0.0.2", universe, bytes(4))
    kept = {int(universe) for universe in integration.get_live_dmx()}
    assert kept == {7, *range(1000 - MAX_UNMAPPED_UNIVERSES, 1000)}


def test_the_first_sender_keeps_its_universe_until_it_is_silent(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    now = [1000.0]
    monkeypatch.setattr("ledfx.integrations.dmx_input.time.monotonic", lambda: now[0])
    integration = DMXInput(fake_ledfx(), DMXInput.Config(), False, [])

    for _ in range(100):
        now[0] += 0.05
        integration._on_dmx("10.0.0.2", 0, bytes([1]))
        integration._on_dmx("10.0.0.3", 0, bytes([2]))
        assert integration.get_live_dmx() == {"0": [1]}
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1

    now[0] += 4
    integration._on_dmx("10.0.0.3", 0, bytes([2]))
    assert integration.get_live_dmx() == {"0": [2]}


def test_a_second_sender_does_not_fill_the_log(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """One that walks through the universes, for 11 seconds."""
    now = [1000.0]
    monkeypatch.setattr("ledfx.integrations.dmx_input.time.monotonic", lambda: now[0])
    integration = DMXInput(fake_ledfx(), DMXInput.Config(), False, [])
    for _ in range(110):
        for universe in range(100):
            integration._on_dmx("10.0.0.2", universe, bytes([1]))
            integration._on_dmx("10.0.0.3", universe, bytes([2]))
        now[0] += 0.1
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 3
