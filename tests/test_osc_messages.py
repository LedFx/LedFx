"""Reading OSC: python-osc writes the packets, and its client the frames of TCP."""

import random
import socket
import struct
from collections.abc import Callable

import pytest
from pythonosc import osc_bundle, osc_message
from pythonosc.osc_bundle_builder import IMMEDIATELY, OscBundleBuilder
from pythonosc.osc_message_builder import ArgValue, OscMessageBuilder
from pythonosc.tcp_client import TCPClient

from ledfx.osc_messages import (
    MAX_MESSAGES,
    MAX_NAME,
    MAX_PACKET,
    MAX_UNFINISHED,
    BadFrame,
    Frames,
    NoFrameEnd,
    NotOsc,
    OscMessage,
    messages_in,
)


def packet(address: str, *values: ArgValue) -> bytes:
    builder = OscMessageBuilder(address)
    for value in values:
        builder.add_arg(value)
    return builder.build().dgram


def typed(address: str, kind: str, value: ArgValue) -> bytes:
    builder = OscMessageBuilder(address)
    builder.add_arg(value, kind)
    return builder.build().dgram


def by_hand(address: bytes, rest: bytes = b"") -> bytes:
    return address + bytes(4 - len(address) % 4) + rest


def bundle(*packets: bytes) -> bytes:
    """Within one another too, which python-osc's builder takes only as its own."""
    head = b"#bundle\0" + struct.pack(">Q", 1)
    return head + b"".join(struct.pack(">I", len(p)) + p for p in packets)


# What the programs send, see the table in the guide.
@pytest.mark.parametrize(
    ("sent", "heard"),
    [
        (packet("/1/push1", 1.0), OscMessage("/1/push1", 1)),  # TouchOSC
        (packet("/1/push1", 0.0), OscMessage("/1/push1", 0)),
        (packet("/go"), OscMessage("/go", None)),  # QLab, Companion
        (packet("/go", 1), OscMessage("/go", 1)),
        (packet("/go", True), OscMessage("/go", 1)),
        (packet("/go", False), OscMessage("/go", 0)),
        (packet("/0/dmx/0", 0.5), OscMessage("/0/dmx/0", 0.5)),  # QLC+
        (  # grandMA3: a button and a fader of one sequence
            packet("/13.13.1.6.1", "Flash", 1),
            OscMessage("/13.13.1.6.1 Flash", 1),
        ),
        (
            packet("/13.13.1.6.1", "FaderMaster", 3, 50.0),
            OscMessage("/13.13.1.6.1 FaderMaster", 50),
        ),
        (typed("/a", "d", 0.25), OscMessage("/a", 0.25)),
        (typed("/a", "h", 2**40), OscMessage("/a", 2**40)),
        (typed("/a", "N", None), OscMessage("/a", None)),
        (packet("/a", b"\xc0\xdb", 3), OscMessage("/a", 3)),
        (packet("/a", [1, [2, "x"]], "", "y"), OscMessage("/a x y", 2)),
        (by_hand(b"/a", b",I\0\0"), OscMessage("/a", None)),  # a bang
        (by_hand(b"/a"), OscMessage("/a", None)),  # an old program: no types
        (packet("/a", "b "), OscMessage("/a b", None)),  # as people type it
        (by_hand(b"/a", b",Sc\0hi\0\0\0\0\0x"), OscMessage("/a hi", None)),
    ],
)
def test_what_a_message_says(sent: bytes, heard: OscMessage) -> None:
    assert messages_in(sent) == [heard]


def test_a_bundle_is_all_its_messages() -> None:
    inner = bundle(packet("/b", 2), packet("/c", 3))
    assert messages_in(bundle(packet("/a", 1), inner, packet("/d", 4))) == [
        OscMessage("/a", 1),
        OscMessage("/b", 2),
        OscMessage("/c", 3),
        OscMessage("/d", 4),
    ]
    assert messages_in(bundle()) == []

    builder = OscBundleBuilder(IMMEDIATELY)
    builder.add_content(OscMessageBuilder("/a").build())
    assert messages_in(builder.build().dgram) == [OscMessage("/a", None)]


def nested(depth: int) -> bytes:
    sent = packet("/a", 1)
    for _ in range(depth):
        sent = bundle(sent)
    return sent


def test_the_most_that_is_read() -> None:
    assert len(messages_in(bundle(*[packet("/a")] * MAX_MESSAGES))) == MAX_MESSAGES
    (longest,) = messages_in(packet("/" + "a" * (MAX_NAME - 1)))
    assert len(longest.name) == MAX_NAME
    assert messages_in(nested(4)) == [OscMessage("/a", 1)]
    largest = packet("/a", bytes(MAX_PACKET - 12))
    assert len(largest) == MAX_PACKET
    assert messages_in(largest) == [OscMessage("/a", None)]


@pytest.mark.parametrize(
    "sent",
    [
        b"",
        b"GET / HTTP/1.1\r\n\r\n",
        b"/no end",
        b"/a\0",  # cut off in the zeros behind it
        by_hand(b"/a", b",\0"),
        by_hand(b"/a", b"no comma"),
        by_hand(b"/a", b",i\0\0\0\0"),  # cut off
        by_hand(b"/a", b",s\0\0no end"),
        by_hand(b"/a", b",b\0\0\0\0\0\x09short"),
        by_hand(b"/a", b",b\0\0\xff\xff\xff\xfc"),  # a length below 0
        by_hand(b"/a", b",q\0\0"),  # no such type
        by_hand(b"/a\xff"),
        by_hand(b"/a\nb"),
        packet("/a", "two\nlines"),
        by_hand(b"/a", b",s\0\0\xff\0\0\0"),  # not UTF-8
        packet("/a", float("nan")),
        typed("/a", "d", float("inf")),
        packet("/" + "a" * MAX_NAME),
        packet("/a", "b" * MAX_NAME),
        packet("/a", bytes(MAX_PACKET)),
        bundle(*[packet("/a")] * (MAX_MESSAGES + 1)),
        nested(5),
        bundle(packet("/a"))[:-4],
        bundle(packet("/a")) + b"\0\0",
        bundle(b""),
        b"#bundle\0",
    ],
)
def test_what_is_no_osc(sent: bytes) -> None:
    with pytest.raises(NotOsc):
        messages_in(sent)


def test_broken_packets_do_no_harm() -> None:
    chance = random.Random(446)
    good = [
        packet("/13.13.1.6.1", "FaderMaster", 3, 50.0),
        packet("/a", [1, "x"], b"12345", 2.5),
        bundle(packet("/a", 1), bundle(packet("/b", "c", True))),
    ]
    for _ in range(20_000):
        sent = bytearray(chance.choice(good))
        for _ in range(chance.randint(1, 4)):
            sent[chance.randrange(len(sent))] = chance.randrange(256)
        cut = bytes(sent[: chance.randint(0, len(sent))])
        try:
            heard = messages_in(cut)
        except NotOsc:
            continue
        for name, value in heard:
            assert name.isprintable()
            assert len(name) <= MAX_NAME
            assert value is None or abs(value) < float("inf")


# ---- the frames of TCP ----

PACKETS = [
    packet("/a", 1.0),
    packet("/slip", b"\xc0\xdb\xdc\xdd\xc0"),
    packet("/go"),
    bundle(packet("/a", 1), packet("/b", 2)),
    packet("/z", -1),
]


def sent_by_python_osc(mode: str) -> bytes:
    """What its client sends for PACKETS."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        with TCPClient("127.0.0.1", port, mode=mode) as client:
            there, _ = server.accept()
            for one in PACKETS:
                client.send(
                    osc_bundle.OscBundle(one)
                    if one.startswith(b"#")
                    else osc_message.OscMessage(one)
                )
        with there, there.makefile("rb") as stream:
            return stream.read()


def without_the_front_mark(mode: str) -> bytes:
    """As older programs write SLIP: a mark after each packet only."""
    return sent_by_python_osc(mode).replace(b"\xc0\xc0", b"\xc0")[1:]


@pytest.mark.parametrize(
    "stream",
    [
        pytest.param(lambda: sent_by_python_osc("1.0"), id="OSC 1.0"),
        pytest.param(lambda: sent_by_python_osc("1.1"), id="OSC 1.1"),
        pytest.param(lambda: without_the_front_mark("1.1"), id="no mark in front"),
    ],
)
def test_frames_can_be_cut_anywhere(stream: Callable[[], bytes]) -> None:
    sent = stream()
    for cut in range(len(sent) + 1):
        frames = Frames()
        assert [*frames.take(sent[:cut]), *frames.take(sent[cut:])] == PACKETS
        assert not frames.is_waiting
    frames = Frames()
    one_by_one = [one for byte in sent for one in frames.take(bytes([byte]))]
    assert one_by_one == PACKETS


@pytest.mark.parametrize("start", [b"\0\0", b"\0\0\0\x08/a", b"\xc0/a", b"/a", b"#"])
def test_it_waits_for_the_end_of_a_frame(start: bytes) -> None:
    frames = Frames()
    assert not frames.is_waiting
    assert list(frames.take(start)) == []
    assert frames.is_waiting


@pytest.mark.parametrize("sent", [b"\0\0\0\0\0", b"\xc0\xc0/", b"/\xc0/"])
def test_an_ended_frame_counts_also_when_it_is_empty(sent: bytes) -> None:
    """The next one has all of its time."""
    frames = Frames()
    list(frames.take(sent[:1]))
    before = frames.ended
    list(frames.take(sent[1:]))
    assert frames.ended > before
    assert frames.is_waiting


def test_empty_frames_are_nothing() -> None:
    for empty in (b"\0\0\0\0" * 3, b"\xc0" * 5):
        frames = Frames()
        assert list(frames.take(empty)) == []
        assert not frames.is_waiting


@pytest.mark.parametrize(
    "sent",
    [
        b"GET / HTTP/1.1",
        b"\x01",
        b"\0\0\x20\x01",  # 8193 bytes
        b"\xc0/a\xdb/\xc0",  # SLIP has no such escape
        b"\xc0" + b"/" * (MAX_UNFINISHED + 1),
    ],
)
def test_what_has_no_frames(sent: bytes) -> None:
    with pytest.raises(BadFrame) as refused:
        list(Frames().take(sent))
    assert not isinstance(refused.value, NoFrameEnd)


def test_what_came_before_a_bad_frame_counts() -> None:
    frames = Frames()
    got = frames.take(b"\xc0/a\0\0\xc0\xdb\0\xc0")
    assert next(got) == b"/a\0\0"
    with pytest.raises(BadFrame):
        next(got)


def test_messages_without_frames_are_told_apart() -> None:
    """Companion's "TCP (Raw)"."""
    frames = Frames()
    press = packet("/go", 1)
    assert list(frames.take(press)) == []
    assert isinstance(frames.why_no_end(), NoFrameEnd)
    with pytest.raises(NoFrameEnd):
        for _ in range(MAX_UNFINISHED):
            list(frames.take(press))

    marked = Frames()
    list(marked.take(press + b"\xc0" + press))
    assert not isinstance(marked.why_no_end(), NoFrameEnd)


def test_the_longest_packet_fits_in_a_frame() -> None:
    longest = b"\xc0" * MAX_PACKET  # twice as long in SLIP
    frames = Frames()
    assert list(frames.take(b"\xc0" + b"\xdb\xdc" * MAX_PACKET + b"\xc0")) == [longest]
    sent = struct.pack(">I", MAX_PACKET) + longest
    assert list(Frames().take(sent)) == [longest]
