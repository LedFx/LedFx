"""DMX Input's port: opening, closing, and what it takes from strangers."""

import asyncio
import socket
from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import IntegrationEntry
from ledfx.integrations import IntegrationManager, Status
from ledfx.integrations.dmx_input import (
    MAX_REPLIES_PER_SECOND,
    MAX_UNMAPPED_UNIVERSES,
    DMXInput,
    _ArtNetProtocol,
    parse_artdmx,
)
from ledfx.trouble import TroubleCode
from tests.test_utilities.fake_ledfx import fake_ledfx

ARTPOLL = b"Art-Net\x00\x00\x20\x00\x0e\x00\x00"


def artdmx(universe: int, dmx: bytes) -> bytes:
    head = b"Art-Net\x00\x00\x50\x00\x0e\x00\x00"
    return head + universe.to_bytes(2, "little") + len(dmx).to_bytes(2, "big") + dmx


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
async def core() -> AsyncIterator[MagicMock]:
    core = fake_ledfx()
    core.loop = asyncio.get_running_loop()
    core.config.integrations.append(
        IntegrationEntry(
            id="dmx", type="dmx_input", active=True, config=settings(free_port())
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
    assert integration.trouble.reason == f"Port {port} is in use by another program"
    assert integration.trouble.code == TroubleCode.IN_USE

    await integration.activate()
    assert await settled(integration) == Status.CONNECTED
    assert integration.trouble is None


async def test_an_address_of_another_computer_is_a_trouble(core: MagicMock) -> None:
    await core.integrations.update("dmx", settings(6454, bind_address="192.0.2.1"))
    integration = running(core)
    assert await settled(integration) == Status.DISCONNECTED
    assert integration.trouble is not None
    assert integration.trouble.reason == "192.0.2.1 is not an address of this computer"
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


def test_a_stranger_gets_few_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    monkeypatch.setattr("ledfx.integrations.dmx_input.time.monotonic", lambda: now[0])
    protocol = _ArtNetProtocol(MagicMock(), "10.0.0.1")
    transport = MagicMock(spec=asyncio.DatagramTransport)
    protocol.connection_made(transport)
    for _ in range(1000):
        protocol.datagram_received(ARTPOLL, ("10.0.0.2", 6454))
    assert transport.sendto.call_count == MAX_REPLIES_PER_SECOND
    reply, address = transport.sendto.call_args.args
    assert (len(reply), address) == (239, ("10.0.0.2", 6454))
    now[0] += 1
    protocol.datagram_received(ARTPOLL, ("10.0.0.2", 6454))
    assert transport.sendto.call_count == MAX_REPLIES_PER_SECOND + 1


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
