"""The TCP connections that send OSC. Anybody on the network can open one."""

import asyncio
import contextlib
import errno
import socket
import sys
import time
from collections.abc import AsyncGenerator, AsyncIterator
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx import osc_connections
from ledfx.listening import open_tcp_port
from ledfx.osc_connections import (
    MAX_CONNECTIONS,
    Allowance,
    OscConnections,
    TooMuch,
)
from ledfx.osc_messages import BadFrame, NoFrameEnd
from tests.test_utilities.ports import port_of_its_own
from tests.test_utilities.waiting import until

HERE = "127.0.0.1"
END = b"\xc0"


class Listener:
    """Open connections, and what came over them."""

    def __init__(self, port: int, sock: socket.socket) -> None:
        self.port = port
        self.packets: list[bytes] = []
        self.ended: list[BadFrame | TooMuch] = []
        self.troubles: list[OSError | None] = []
        self.connections = OscConnections(
            sock, self._read, self.ended.append, self.troubles.append
        )

    def _read(self, packet: bytes, allowance: Allowance) -> bool:
        self.packets.append(packet)
        allowance.use(1, len(packet))
        return packet.startswith(b"/")


@pytest.fixture
async def listener(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Listener]:
    monkeypatch.setattr(osc_connections, "PAUSE_AFTER_A_NEW_ONE", 0.0)
    port = port_of_its_own()
    listener = Listener(port, await open_tcp_port(HERE, port))
    serving = asyncio.create_task(listener.connections.serve())
    yield listener
    serving.cancel()
    await asyncio.wait([serving])
    await listener.connections.close()
    assert len(listener.connections) == 0


class Sender:
    def __init__(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.reader = reader
        self.writer = writer

    async def is_closed(self) -> bool:
        """Once LedFx closes it. Anything it says is a fault."""
        try:
            async with asyncio.timeout(5):
                assert await self.reader.read() == b""
        except ConnectionError:  # closed with something unread
            pass
        return True


@contextlib.asynccontextmanager
async def sender(listener: Listener, first: bytes = b"") -> AsyncGenerator[Sender]:
    reader, writer = await asyncio.open_connection(HERE, listener.port)
    if first:
        writer.write(first)
    try:
        yield Sender(reader, writer)
    finally:
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()


async def test_packets_arrive_in_order(listener: Listener) -> None:
    sent = [f"/{number}".encode() for number in range(500)]
    async with sender(listener, END + b"\xc0\xc0".join(sent) + END):
        await until(lambda: len(listener.packets) == 500)
    assert listener.packets == sent


async def test_it_reads_from_several_at_once(listener: Listener) -> None:
    async with sender(listener, b"\0\0") as slow, sender(listener, END + b"/b" + END):
        await until(lambda: listener.packets == [b"/b"])
        slow.writer.write(b"\0\x02/a")
        await until(lambda: listener.packets == [b"/b", b"/a"])


async def test_who_sends_too_much_waits_and_loses_nothing(
    listener: Listener, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(osc_connections, "MAX_A_SECOND", 10)
    sent = [f"/{number}".encode() for number in range(500)]
    async with sender(listener, END.join(sent) + END):
        await until(lambda: len(listener.packets) == 10)
        await asyncio.sleep(0.2)
        assert len(listener.packets) == 10
        monkeypatch.setattr(osc_connections, "MAX_A_SECOND", 2000)
        await until(lambda: len(listener.packets) == 500)
    assert listener.packets == sent


@pytest.mark.parametrize("packet", [b"/a", b"a", b"/a\0\0," + b"N" * 8000])
async def test_who_sends_too_much_keeps_nobody_else_waiting(
    listener: Listener, packet: bytes
) -> None:
    async with contextlib.AsyncExitStack() as opened:
        desk = await opened.enter_async_context(sender(listener))
        flood = (packet + END) * (100_000 // len(packet))
        for _ in range(8):
            await opened.enter_async_context(sender(listener, flood))
        await asyncio.sleep(0.3)  # they have used up all that they get in a second
        for press in range(3):
            asked_at = time.monotonic()
            desk.writer.write(f"/{press}".encode() + END)
            await until(lambda: f"/{press}".encode() in listener.packets)  # noqa: B023
            assert time.monotonic() - asked_at < 0.2


async def test_what_others_leave_over_is_for_whoever_needs_it(
    listener: Listener, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Some say almost nothing, such as a mark now and then."""
    monkeypatch.setattr(osc_connections, "MAX_A_SECOND", 100)
    async with contextlib.AsyncExitStack() as opened:
        for _ in range(9):
            await opened.enter_async_context(sender(listener, END))
        await until(lambda: len(listener.connections) == 9)
        sent_at = time.monotonic()
        async with sender(listener, (b"/a" + END) * 90):
            await until(lambda: len(listener.packets) == 90)
        assert time.monotonic() - sent_at < 0.5


async def test_all_together_read_no_more_than_two(
    listener: Listener, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with contextlib.AsyncExitStack() as opened:
        # Those that say nothing take nothing away from the others.
        for _ in range(20):
            await opened.enter_async_context(sender(listener))
        await until(lambda: len(listener.connections) == 20)
        monkeypatch.setattr(osc_connections, "MAX_A_SECOND", 100)
        for _ in range(4):
            await opened.enter_async_context(sender(listener, (b"/a" + END) * 5000))
        await asyncio.sleep(2.0)  # from now on they share
        before = len(listener.packets)
        await asyncio.sleep(2.0)
        # Three seconds can begin in two.
        assert 100 <= len(listener.packets) - before <= 3 * 2 * 100


async def test_who_never_catches_up_is_closed(
    listener: Listener, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Or LedFx would follow what was sent long ago, also after the sender left."""
    monkeypatch.setattr(osc_connections, "MAX_A_SECOND", 10)
    monkeypatch.setattr(osc_connections, "TIME_TO_CATCH_UP", 1.5)
    async with sender(listener, (b"/a" + END) * 1000) as flood:
        assert await flood.is_closed()
    assert [type(error) for error in listener.ended] == [TooMuch]
    async with sender(listener, b"/b" + END):  # it may come back
        await until(lambda: listener.packets[-1] == b"/b")


async def test_who_catches_up_may_send_much_again(
    listener: Listener, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(osc_connections, "MAX_A_SECOND", 100)
    monkeypatch.setattr(osc_connections, "TIME_TO_CATCH_UP", 1.5)
    monkeypatch.setattr(osc_connections, "CAUGHT_UP_AFTER", 1.0)
    much = (b"/a" + END) * 120
    async with sender(listener, much) as desk:
        await until(lambda: len(listener.packets) == 120)
        await asyncio.sleep(1.2)
        desk.writer.write(much)
        await until(lambda: len(listener.packets) == 240)
    assert listener.ended == []


@pytest.mark.parametrize("empty", [END, b"\0\0\0\0"])
async def test_nothing_but_empty_packets_is_closed(
    listener: Listener, empty: bytes
) -> None:
    async with sender(listener, empty * 1000) as flood:
        assert await flood.is_closed()
    assert [type(error) for error in listener.ended] == [BadFrame]


async def test_a_lone_mark_now_and_then_is_fine(listener: Listener) -> None:
    """Some send one to keep the connection."""
    async with sender(listener, b"/a" + END) as desk:
        for _ in range(40):
            desk.writer.write(END)
            await asyncio.sleep(0.02)
        desk.writer.write(b"/b" + END)
        await until(lambda: listener.packets == [b"/a", b"/b"])


async def test_it_takes_connections_again_after_any_number_of_errors(
    listener: Listener, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Such as when LedFx has as many files open as it may."""
    monkeypatch.setattr(osc_connections, "PAUSE_WHEN_IN_TROUBLE", 0.01)
    loop = asyncio.get_running_loop()
    refused = AsyncMock(side_effect=OSError(errno.EMFILE, "Too many open files"))
    with monkeypatch.context() as patch:
        patch.setattr(loop, "sock_accept", refused)
        async with sender(listener):  # ends the accept that waits
            await until(lambda: refused.call_count > 300)
            assert len(listener.troubles) == 1
    # It says so without waiting for somebody who connects.
    await until(lambda: listener.troubles[1:] == [None])
    async with sender(listener, b"/a" + END):
        await until(lambda: listener.packets == [b"/a"])


async def test_one_connection_that_fails_at_once_ends_alone(
    listener: Listener, monkeypatch: pytest.MonkeyPatch
) -> None:
    """macOS refuses the options of one that the other side has reset already."""
    with monkeypatch.context() as patch:
        options = MagicMock()
        options.items.side_effect = OSError(errno.EINVAL, "Invalid argument")
        patch.setattr(osc_connections, "_KEEPALIVE", options)
        async with sender(listener) as reset:
            assert await reset.is_closed()
    assert options.items.called
    async with sender(listener, b"/a" + END):
        await until(lambda: listener.packets == [b"/a"])
    assert listener.troubles == []


@pytest.mark.skipif(sys.platform != "linux", reason="others keep other amounts")
async def test_little_waits_to_be_read(
    listener: Listener, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Or LedFx would go on with old places of a fader for minutes."""
    monkeypatch.setattr(osc_connections, "MAX_A_SECOND", 1)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as desk:
        desk.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 16_384)
        desk.connect((HERE, listener.port))
        desk.setblocking(False)
        sent = 0
        for _ in range(50):
            with contextlib.suppress(BlockingIOError):
                while True:
                    sent += desk.send((b"/a" + END) * 1000)
            await asyncio.sleep(0.005)
    assert sent < 100_000


async def test_what_is_no_osc_is_closed_at_once(listener: Listener) -> None:
    async with sender(listener, b"GET / HTTP/1.1\r\n\r\n") as browser:
        assert await browser.is_closed()
    assert not isinstance(listener.ended[0], NoFrameEnd)


@pytest.mark.parametrize(
    ("start", "kind"),
    [(b"/go\0", NoFrameEnd), (END + b"/go\0", BadFrame), (b"\0\0", BadFrame)],
)
async def test_a_packet_has_to_end(
    listener: Listener,
    monkeypatch: pytest.MonkeyPatch,
    start: bytes,
    kind: type[BadFrame],
) -> None:
    monkeypatch.setattr(osc_connections, "TIME_FOR_A_PACKET", 0.05)
    async with sender(listener, start) as raw:
        assert await raw.is_closed()
    assert [type(error) for error in listener.ended] == [kind]


@pytest.mark.parametrize("pause", [0.001, 0.05])
async def test_more_of_a_packet_gives_it_no_more_time(
    listener: Listener, monkeypatch: pytest.MonkeyPatch, pause: float
) -> None:
    """Also when more is there each time that LedFx reads."""
    monkeypatch.setattr(osc_connections, "TIME_FOR_A_PACKET", 0.3)
    monkeypatch.setattr(osc_connections, "PAUSE_AFTER_READING", pause)
    async with sender(listener, b"/") as dripping:
        closed = asyncio.create_task(dripping.is_closed())
        async with asyncio.timeout(5):
            while not closed.done():
                dripping.writer.write(b"a")
                await asyncio.sleep(0.02)
        assert await closed


async def test_an_empty_packet_takes_no_time_from_the_next(
    listener: Listener, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(osc_connections, "TIME_FOR_A_PACKET", 1.0)
    async with sender(listener, b"\0\0") as desk:
        await asyncio.sleep(0.1)
        monkeypatch.setattr(osc_connections, "TIME_FOR_A_PACKET", 60.0)
        desk.writer.write(b"\0\0" + b"\0\0")  # the end of one, and a new one
        await asyncio.sleep(1.0)
        desk.writer.write(b"\0\x02/a")
        await until(lambda: listener.packets == [b"/a"] or listener.ended)
    assert listener.ended == []


async def test_one_that_hangs_up_in_a_packet_had_no_frames(listener: Listener) -> None:
    async with sender(listener, b"/go\0"):
        pass
    await until(lambda: listener.ended)
    assert isinstance(listener.ended[0], NoFrameEnd)


async def test_a_silent_connection_stays(
    listener: Listener, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(osc_connections, "TIME_FOR_A_PACKET", 0.02)
    async with sender(listener) as new, sender(listener, b"/a" + END) as old:
        await until(lambda: listener.packets == [b"/a"])
        await asyncio.sleep(0.1)
        new.writer.write(END + b"/b" + END)
        old.writer.write(b"/c" + END)
        await until(lambda: sorted(listener.packets) == [b"/a", b"/b", b"/c"])


async def test_the_one_to_make_room(listener: Listener) -> None:
    """First one that never sent OSC, then the one that is silent longest."""
    async with contextlib.AsyncExitStack() as opened:

        async def connect(first: bytes) -> Sender:
            there = len(listener.packets)
            one = await opened.enter_async_context(sender(listener, first))
            if first:
                await until(lambda: len(listener.packets) > there)
            return one

        oldest = await connect(b"/1" + END)
        second = await connect(b"/2" + END)
        bad = await connect(b"#nothing" + END)
        for _ in range(MAX_CONNECTIONS - 3):
            await connect(b"/more" + END)
        assert len(listener.connections) == MAX_CONNECTIONS

        await connect(b"/new" + END)
        assert await bad.is_closed()
        oldest.writer.write(b"/1 again" + END)
        await until(lambda: b"/1 again" in listener.packets)
        await connect(b"/newer" + END)
        assert await second.is_closed()
        assert len(listener.connections) == MAX_CONNECTIONS
        oldest.writer.write(b"/still here" + END)
        await until(lambda: b"/still here" in listener.packets)
    assert listener.ended == []


async def test_closing_while_it_makes_room_closes_the_new_one_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(osc_connections, "PAUSE_AFTER_A_NEW_ONE", 0.0)
    monkeypatch.setattr(osc_connections, "MAX_CONNECTIONS", 1)
    port = port_of_its_own()
    listener = Listener(port, await open_tcp_port(HERE, port))
    serving = asyncio.create_task(listener.connections.serve())
    hang_up, making_room = listener.connections._hang_up, asyncio.Event()

    async def takes_long(*_connections: object) -> None:
        making_room.set()
        await asyncio.Event().wait()

    async with sender(listener) as first:
        await until(lambda: len(listener.connections) == 1)
        monkeypatch.setattr(listener.connections, "_hang_up", takes_long)
        async with sender(listener) as second:
            await making_room.wait()
            serving.cancel()
            await asyncio.wait([serving])
            monkeypatch.setattr(listener.connections, "_hang_up", hang_up)
            await listener.connections.close()
            assert await first.is_closed()
            assert await second.is_closed()


async def test_connections_that_come_and_go_leave_nothing(listener: Listener) -> None:
    for number in range(200):
        async with sender(listener, b"/a" + END if number % 2 else b""):
            pass
        # With more than that open, it makes room, and some are never read.
        await until(lambda: len(listener.connections) < MAX_CONNECTIONS / 2)
    await until(lambda: len(listener.packets) == 100)
    await until(lambda: len(listener.connections) == 0)


async def test_new_ones_come_one_after_the_other(
    listener: Listener, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with sender(listener, b"/a" + END):
        await until(lambda: listener.packets == [b"/a"])
        monkeypatch.setattr(osc_connections, "PAUSE_AFTER_A_NEW_ONE", 60.0)
        async with sender(listener, b"/b" + END):
            await until(lambda: listener.packets == [b"/a", b"/b"])
            async with sender(listener, b"/c" + END):
                await asyncio.sleep(0.05)
                assert listener.packets == [b"/a", b"/b"]


async def test_closing_hangs_up_on_all(listener: Listener) -> None:
    async with sender(listener, b"/a" + END) as one, sender(listener) as other:
        await until(lambda: len(listener.connections) == 2)
        await listener.connections.close()
        assert await one.is_closed()
        assert await other.is_closed()
