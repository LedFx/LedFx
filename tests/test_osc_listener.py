"""OSC control's port: UDP and TCP, and what it takes from strangers. python-osc is the
other side."""

import asyncio
import logging
import socket
import time
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock

import pytest
from pythonosc.osc_message_builder import OscMessageBuilder
from pythonosc.tcp_client import SimpleTCPClient

from ledfx import osc_connections
from ledfx.actions import LightsOff, Outcome
from ledfx.configuration.models import IntegrationEntry
from ledfx.integrations import IntegrationManager, Status, osc_control
from ledfx.integrations.osc_control import OSCControl
from ledfx.listening import open_tcp_port
from ledfx.osc_connections import MAX_A_SECOND
from ledfx.trouble import TroubleCode
from tests.test_utilities.buttons_and_faders import set_up
from tests.test_utilities.controlled_core import controlled_core
from tests.test_utilities.ports import port_of_its_own
from tests.test_utilities.sentences import key_of
from tests.test_utilities.virtuals_core import deliver_events
from tests.test_utilities.waiting import until

HERE = "127.0.0.1"
OSC = "int_0sc0000000"


def settings(port: int) -> dict[str, object]:
    return {"name": "OSC", "bind_address": HERE, "port": port}


def osc_of(core: MagicMock) -> OSCControl:
    return core.integrations.get_of_type(OSC, OSCControl)


async def settled(osc: OSCControl) -> Status:
    await until(
        lambda: osc.status not in (Status.CONNECTING, Status.DISCONNECTING),
    )
    return osc.status


@pytest.fixture
async def ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    """OSC control listens on this computer only."""
    for core in controlled_core(monkeypatch):
        deliver_events(core)
        core.config.integrations.append(
            IntegrationEntry(
                id=OSC,
                type="osc_control",
                active=True,
                config=settings(port_of_its_own()),
            )
        )
        core.integrations = IntegrationManager(core)
        core.integrations.create_from_config(core.config.integrations)
        yield core
        await core.integrations.close_all_connections()


@pytest.fixture
async def osc(ledfx: MagicMock) -> OSCControl:
    await ledfx.integrations.activate_integrations()
    osc = osc_of(ledfx)
    assert await settled(osc) == Status.CONNECTED
    assert osc.live().udp == osc.live().tcp == (True, None)
    return osc


def send_udp(osc: OSCControl, address: str, value: float) -> None:
    builder = OscMessageBuilder(address)
    builder.add_arg(value)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as desk:
        desk.sendto(builder.build().dgram, (HERE, osc.config.port))


def newest(osc: OSCControl) -> tuple[str, float | None] | None:
    messages = osc.live().messages
    return messages[0][:2] if messages else None


async def test_it_hears_udp(osc: OSCControl) -> None:
    send_udp(osc, "/1/fader1", 0.5)
    await until(lambda: newest(osc) == ("/1/fader1", 0.5))


@pytest.mark.parametrize("mode", ["1.0", "1.1"])
async def test_it_hears_tcp(ledfx: MagicMock, osc: OSCControl, mode: str) -> None:
    set_up(ledfx, "/off", LightsOff(type="lights_off"))
    with SimpleTCPClient(HERE, osc.config.port, mode=mode) as desk:
        desk.send_message("/off", 1)
        await until(lambda: ledfx.devices.lights_off)
        desk.send_message("/a", ["text", 2.0])
        await until(lambda: newest(osc) == ("/a text", 2.0))
    assert osc.live().messages[1].did.result.outcome == Outcome.DONE


async def test_new_settings_take_over_the_same_port(
    ledfx: MagicMock, osc: OSCControl
) -> None:
    port = osc.config.port
    with SimpleTCPClient(HERE, port) as desk:
        desk.send_message("/a", 1.0)
        await until(lambda: newest(osc))
        await ledfx.integrations.update(OSC, {**settings(port), "name": "Desk"})
        new = osc_of(ledfx)
        assert new is not osc
        assert await settled(new) == Status.CONNECTED
        assert new.live().udp == new.live().tcp == (True, None)
    with SimpleTCPClient(HERE, port) as desk:
        desk.send_message("/b", 1.0)
        await until(lambda: newest(new) == ("/b", 1.0))


@pytest.mark.parametrize("taken", ["udp", "tcp"])
async def test_the_other_half_of_the_port_still_works(
    ledfx: MagicMock, taken: str
) -> None:
    osc = osc_of(ledfx)
    kind = socket.SOCK_DGRAM if taken == "udp" else socket.SOCK_STREAM
    with socket.socket(socket.AF_INET, kind) as other:
        other.bind((HERE, osc.config.port))
        if taken == "tcp":
            other.listen()
        await osc.activate()
        assert await settled(osc) == Status.CONNECTED
        live = osc.live()
        works, fails = (live.tcp, live.udp) if taken == "udp" else (live.udp, live.tcp)
        assert works == (True, None)
        assert not fails.listens
        assert key_of(fails.why_not) == "port_in_use"
        assert osc.trouble is None

        if taken == "tcp":
            send_udp(osc, "/a", 1.0)
        else:
            with SimpleTCPClient(HERE, osc.config.port) as desk:
                desk.send_message("/a", 1.0)
        await until(lambda: newest(osc) == ("/a", 1.0))


async def test_a_port_that_is_taken_is_a_trouble(ledfx: MagicMock) -> None:
    osc = osc_of(ledfx)
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp,
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp,
    ):
        udp.bind((HERE, osc.config.port))
        tcp.bind((HERE, osc.config.port))
        tcp.listen()
        await osc.activate()
        assert await settled(osc) == Status.DISCONNECTED
    assert osc.trouble is not None
    assert osc.trouble.code == TroubleCode.IN_USE
    assert key_of(osc.trouble.told) == "port_in_use"

    await osc.activate()
    assert await settled(osc) == Status.CONNECTED
    assert osc.trouble is None


async def test_ports_that_open_too_late_are_closed(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx stops, and doesn't wait for a slow name lookup. When it starts again, the
    ports have to be free."""
    asked, answer = asyncio.Event(), asyncio.Event()

    async def after_a_slow_lookup(bind: str, port: int) -> socket.socket:
        asked.set()
        await answer.wait()
        return await open_tcp_port(bind, port)

    monkeypatch.setattr(osc_control, "open_tcp_port", after_a_slow_lookup)
    osc = osc_of(ledfx)
    await osc.activate()
    await asked.wait()
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await osc.deactivate_and_wait()
    answer.set()
    await asyncio.sleep(0.1)
    for kind in (socket.SOCK_DGRAM, socket.SOCK_STREAM):
        with socket.socket(socket.AF_INET, kind) as next_one:
            next_one.bind((HERE, osc.config.port))


async def test_it_is_gone_once_it_is_off(ledfx: MagicMock, osc: OSCControl) -> None:
    with SimpleTCPClient(HERE, osc.config.port) as desk:
        desk.send_message("/a", 1.0)
        await until(lambda: newest(osc))
        await ledfx.integrations.set_active(OSC, False)
        assert await settled(osc) == Status.DISCONNECTED
    live = osc.live()
    assert live.messages == ()
    assert live.udp == live.tcp == (False, None)
    with pytest.raises(OSError):
        socket.create_connection((HERE, osc.config.port), 1)


async def test_messages_without_frames_are_told(osc: OSCControl) -> None:
    """Companion's "TCP (Raw)", until something that LedFx can read comes."""
    builder = OscMessageBuilder("/go")
    with socket.create_connection((HERE, osc.config.port)) as raw:
        raw.sendall(builder.build().dgram)
    await until(lambda: osc.live().tcp_without_frames)
    assert osc.live().unreadable == 1

    send_udp(osc, "/go", 1)
    await until(lambda: newest(osc))
    assert osc.live().tcp_without_frames
    with SimpleTCPClient(HERE, osc.config.port) as desk:
        desk.send_message("/go", 1)
        await until(lambda: not osc.live().tcp_without_frames)


async def test_what_is_no_osc_is_counted(osc: OSCControl) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as stranger:
        for packet in (b"", b"hello", b"/go\0,q\0\0"):
            stranger.sendto(packet, (HERE, osc.config.port))
        await until(lambda: osc.live().unreadable == 3)
        stranger.settimeout(0.05)
        with pytest.raises(TimeoutError):  # it never answers
            stranger.recv(1)
    assert osc.live().messages == ()


async def test_too_many_messages(
    osc: OSCControl, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In the same second, by a clock that stands still: UDP leaves out the rest, and
    TCP waits. Neither takes from the other."""
    now = time.monotonic()
    clock = MagicMock(monotonic=MagicMock(return_value=now))
    monkeypatch.setattr(osc_connections, "time", clock)
    extra = 50
    packet = OscMessageBuilder("/a").build().dgram
    for _ in range(MAX_A_SECOND + extra):
        osc.read_udp(packet)
    assert osc.live().left_out == extra
    assert osc.live().messages[0].times == MAX_A_SECOND

    framed = b"\xc0" + packet + b"\xc0"
    with socket.create_connection((HERE, osc.config.port)) as desk:
        desk.setblocking(False)
        loop = asyncio.get_running_loop()
        await loop.sock_sendall(desk, framed * (MAX_A_SECOND + extra))
        await until(lambda: osc.live().messages[0].times == 2 * MAX_A_SECOND)
        await asyncio.sleep(0.1)
        assert osc.live().messages[0].times == 2 * MAX_A_SECOND
        clock.monotonic.return_value = now + 1.1
        await until(lambda: osc.live().messages[0].times == 2 * MAX_A_SECOND + extra)
    assert osc.live().left_out == extra


@pytest.mark.parametrize("start", [b"/a\0\0,", b"no OSC"])
async def test_a_large_packet_counts_as_several(osc: OSCControl, start: bytes) -> None:
    """Reading one takes as long as reading hundreds of small ones."""
    packet = start + b"N" * (8192 - 4 - len(start)) + b"\0" * 4
    for _ in range(100):
        osc.read_udp(packet)
    live = osc.live()
    read = live.messages[0].times if live.messages else live.unreadable
    assert read + live.left_out == 100
    assert read == pytest.approx(MAX_A_SECOND / (8192 / 128), abs=1)


async def test_a_program_that_never_stops_is_counted(
    osc: OSCControl, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(osc_connections, "MAX_A_SECOND", 10)
    monkeypatch.setattr(osc_connections, "TIME_TO_CATCH_UP", 0.5)
    framed = b"\xc0" + OscMessageBuilder("/a").build().dgram + b"\xc0"
    with socket.create_connection((HERE, osc.config.port)) as flood:
        flood.sendall(framed * 1000)
        await until(lambda: osc.live().left_out == 1)
    assert osc.live().unreadable == 0


async def test_a_packet_that_is_too_large_counts_as_one(osc: OSCControl) -> None:
    """Nothing of it is read."""
    for _ in range(100):
        osc.read_udp(b"/a" + b"\0" * 60_000)
    assert osc.live().unreadable == 100
    assert osc.live().left_out == 0


async def test_packets_that_come_together_are_read_together(
    osc: OSCControl, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each time LedFx wakes up for one, the drawing of the lights has to wait."""
    wakes = AsyncMock(wraps=osc_control.read_packet)
    monkeypatch.setattr(osc_control, "read_packet", wakes)
    for number in range(50):
        send_udp(osc, f"/{number}", 1.0)
    await until(lambda: len(osc.live().messages) == 50)
    assert wakes.call_count < 5


async def test_a_bug_does_not_stop_the_port(
    osc: OSCControl, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with monkeypatch.context() as broken:
        broken.setattr(osc, "take", MagicMock(side_effect=KeyError("/secret")))
        send_udp(osc, "/secret", 1.0)
        await until(lambda: [r for r in caplog.records if r.levelno == logging.ERROR])
    assert "secret" not in caplog.text
    with SimpleTCPClient(HERE, osc.config.port) as desk:
        desk.send_message("/a", 1.0)
        await until(lambda: newest(osc) == ("/a", 1.0))


async def broken(*_args: object) -> tuple[bytes, str]:
    raise OSError("the network card is gone")


async def test_udp_that_breaks(
    osc: OSCControl, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(osc_control, "read_packet", broken)
    send_udp(osc, "/a", 1.0)  # ends the read that waits
    await until(lambda: not osc.live().udp.listens)
    assert key_of(osc.live().udp.why_not) == "port_not_readable"
    assert osc.status == Status.CONNECTED  # TCP goes on


async def test_why_neither_works_stays_until_it_is_off(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    osc = osc_of(ledfx)
    with socket.create_server((HERE, osc.config.port)):
        await ledfx.integrations.activate_integrations()
        assert await settled(osc) == Status.CONNECTED
        monkeypatch.setattr(osc_control, "read_packet", broken)
        send_udp(osc, "/a", 1.0)
        await until(lambda: osc.status == Status.DISCONNECTED)
        await asyncio.sleep(0.05)  # it lets go of the port by itself
        assert key_of(osc.live().udp.why_not) == "port_not_readable"
        assert key_of(osc.live().tcp.why_not) == "port_in_use"
        await osc.deactivate_and_wait()
        assert osc.live().udp == osc.live().tcp == (False, None)


@pytest.mark.parametrize("udp_works", [True, False])
async def test_tcp_in_trouble_says_so_and_comes_back(
    osc: OSCControl, monkeypatch: pytest.MonkeyPatch, udp_works: bool
) -> None:
    monkeypatch.setattr(osc_connections, "PAUSE_AFTER_A_NEW_ONE", 0.001)
    monkeypatch.setattr(osc_connections, "PAUSE_WHEN_IN_TROUBLE", 0.01)
    if not udp_works:
        monkeypatch.setattr(osc_control, "read_packet", broken)
        send_udp(osc, "/a", 1.0)
        await until(lambda: not osc.live().udp.listens)
    with monkeypatch.context() as patch:
        patch.setattr(asyncio.get_running_loop(), "sock_accept", broken)
        with socket.create_connection((HERE, osc.config.port)):
            await until(lambda: not osc.live().tcp.listens)
        assert key_of(osc.live().tcp.why_not) == "port_not_readable"
        if udp_works:
            assert osc.status == Status.CONNECTED
        else:  # nothing comes in any more, and it goes on trying
            assert osc.status == Status.CONNECTING
            assert osc.trouble is not None
            assert key_of(osc.trouble.told) == "port_not_readable"
    await until(lambda: osc.live().tcp == (True, None))
    assert osc.status == Status.CONNECTED
    assert osc.trouble is None
    with SimpleTCPClient(HERE, osc.config.port) as desk:
        desk.send_message("/b", 1.0)
        await until(lambda: newest(osc) == ("/b", 1.0))
