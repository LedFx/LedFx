"""Reading OSC (Open Sound Control), which lighting desks, QLab and phones send.

Strangers can send it too: each limit here is for them. What can't be read raises, and
the error has nothing of it, so that none of it gets into the log."""

import math
import struct
from collections.abc import Iterator
from typing import NamedTuple

MAX_PACKET = 8192  # bytes
MAX_MESSAGES = 64  # in one packet
MAX_NAME = 200  # characters
# Bytes of a frame that hasn't ended: SLIP can double a packet.
MAX_UNFINISHED = 2 * MAX_PACKET
# Empty frames in a row that come together. Some send one now and then, to keep the
# connection.
MAX_EMPTY_TOGETHER = 16
_MAX_DEPTH = 4  # of bundles in one another

_BUNDLE = b"#bundle\0"
_LENGTH = struct.Struct(">I")
_NUMBERS = {
    kind: struct.Struct(f">{format}")
    for kind, format in {"i": "i", "f": "f", "h": "q", "d": "d"}.items()
}
_PLAIN_NUMBERS = {"T": 1.0, "F": 0.0}
_SKIPPED = {"t": 8, "c": 4, "r": 4, "m": 4}  # bytes: a time, a letter, a color, MIDI
_WITHOUT_A_VALUE = frozenset("NI[]")


class NotOsc(Exception):
    """LedFx can't read a packet, or it is over a limit."""


class TooLarge(NotOsc):
    """LedFx didn't look into it."""


class OscMessage(NamedTuple):
    # The address, then its texts. grandMA3 sends all buttons and the fader of a
    # sequence to one address, and only a text tells them apart.
    name: str
    value: float | None  # the last number. None: there is none


def messages_in(packet: bytes) -> list[OscMessage]:
    """Those of a bundle are all there, whatever time it names. Raises NotOsc."""
    if len(packet) > MAX_PACKET:
        raise TooLarge("too long")
    found: list[OscMessage] = []
    _add_messages(packet, found, depth=0)
    return found


def _add_messages(packet: bytes, found: list[OscMessage], depth: int) -> None:
    if not packet.startswith(_BUNDLE):
        if len(found) == MAX_MESSAGES:
            raise NotOsc("too many messages")
        found.append(_message(packet))
        return
    if depth == _MAX_DEPTH:
        raise NotOsc("too many bundles in one another")
    at = len(_BUNDLE) + 8  # the time
    if len(packet) < at:
        raise NotOsc("cut off")
    while at < len(packet):
        inner = _bytes(packet, at + _LENGTH.size, _length(packet, at))
        _add_messages(inner, found, depth + 1)
        at += _LENGTH.size + len(inner)


def _message(packet: bytes) -> OscMessage:
    if not packet.startswith(b"/"):
        raise NotOsc("no address")
    address, at = _text(packet, 0)
    names = [address]
    value: float | None = None
    kinds = ""
    if at < len(packet):  # old programs leave the types out
        kinds, at = _text(packet, at)
        if not kinds.startswith(","):
            raise NotOsc("no types")
    for kind in kinds[1:]:
        if kind in _PLAIN_NUMBERS:
            value = _PLAIN_NUMBERS[kind]
        elif (number := _NUMBERS.get(kind)) is not None:
            value = _number(number, packet, at)
            at += number.size
        elif kind in "sS":
            text, at = _text(packet, at)
            names.append(text)
        elif kind == "b":
            length = _length(packet, at)
            at += _LENGTH.size + length + -length % 4
        elif kind in _SKIPPED:
            at += _SKIPPED[kind]
        elif kind not in _WITHOUT_A_VALUE:
            raise NotOsc("an unknown type")
        if at > len(packet):
            raise NotOsc("cut off")
    if value is not None and not math.isfinite(value):
        raise NotOsc("not a number")
    name = " ".join(filter(None, names)).strip()
    if len(name) > MAX_NAME or not name.isprintable():
        raise NotOsc("not a name")
    return OscMessage(name, value)


def _number(format: struct.Struct, packet: bytes, at: int) -> float:
    try:
        (number,) = format.unpack_from(packet, at)
    except struct.error:
        raise NotOsc("cut off") from None
    return number


def _length(packet: bytes, at: int) -> int:
    return int.from_bytes(_bytes(packet, at, _LENGTH.size), "big")


def _bytes(packet: bytes, at: int, length: int) -> bytes:
    found = packet[at : at + length]
    if len(found) < length:
        raise NotOsc("cut off")
    return found


def _text(packet: bytes, at: int) -> tuple[str, int]:
    """The text that starts there, and where the next thing does."""
    end = packet.find(0, at)
    if end < 0:
        raise NotOsc("cut off")
    try:
        text = packet[at:end].decode()
    except UnicodeDecodeError:
        raise NotOsc("not a text") from None
    after = end + 4 - (end - at) % 4
    if after > len(packet):
        raise NotOsc("cut off")
    return text, after


class BadFrame(Exception):
    """A TCP connection that isn't OSC, or not any more."""


class NoFrameEnd(BadFrame):
    """It may well be OSC, but nothing says where a message ends."""


_END, _ESCAPE = b"\xc0", b"\xdb"
_ESCAPED = {0xDC: _END, 0xDD: _ESCAPE}


class Frames:
    """Cuts what comes over one TCP connection into packets. The first byte tells how
    the sender frames them. 0 is OSC 1.0, where a length of four bytes comes before
    each packet. 192 is OSC 1.1, which is SLIP: a mark before and after each. Some
    leave out the one before, so / and # are SLIP too."""

    def __init__(self) -> None:
        self._waiting = bytearray()
        self._has_lengths: bool | None = None  # None: nothing came yet
        self._seen_a_mark = False
        self._empty_together = 0
        self.ended = 0  # packets, and the empty ones that take leaves out

    @property
    def is_waiting(self) -> bool:
        """Whether a packet has begun and not ended."""
        return bool(self._waiting)

    def why_no_end(self) -> BadFrame:
        """To raise when a packet takes too long, or too much room."""
        if self._has_lengths or self._seen_a_mark:
            return BadFrame("a frame without an end")
        return NoFrameEnd("no frames")

    def take(self, data: bytes) -> Iterator[bytes]:
        """The packets that end in data. Raises BadFrame after those before it: then
        nothing more can be read from this connection."""
        self._empty_together = 0
        if data and self._has_lengths is None:
            if data[0] not in b"\0\xc0/#":
                raise BadFrame("not OSC")
            self._has_lengths = data[0] == 0
        if self._has_lengths:
            yield from self._after_lengths(data)
        else:
            yield from self._between_marks(data)

    def _after_lengths(self, data: bytes) -> Iterator[bytes]:
        waiting = self._waiting
        waiting += data
        while len(waiting) >= _LENGTH.size:
            (length,) = _LENGTH.unpack_from(waiting)
            if length > MAX_PACKET:
                raise BadFrame("too long")
            end = _LENGTH.size + length
            if len(waiting) < end:
                return
            packet = bytes(waiting[_LENGTH.size : end])
            del waiting[:end]
            self._count(packet)
            if packet:
                yield packet

    def _between_marks(self, data: bytes) -> Iterator[bytes]:
        *ended, rest = data.split(_END)
        for part in ended:
            self._seen_a_mark = True
            self._wait_for_more(part)
            frame = bytes(self._waiting)
            self._waiting.clear()
            self._count(frame)
            if frame:
                yield _without_escapes(frame)
        self._wait_for_more(rest)

    def _count(self, packet: bytes) -> None:
        self.ended += 1
        self._empty_together = 0 if packet else self._empty_together + 1
        if self._empty_together > MAX_EMPTY_TOGETHER:
            raise BadFrame("nothing but empty packets")

    def _wait_for_more(self, part: bytes) -> None:
        if len(self._waiting) + len(part) > MAX_UNFINISHED:
            raise self.why_no_end()
        self._waiting += part


def _without_escapes(frame: bytes) -> bytes:
    first, *escaped = frame.split(_ESCAPE)
    parts = [first]
    for part in escaped:
        if not part or part[0] not in _ESCAPED:
            raise BadFrame("an unknown escape")
        parts += (_ESCAPED[part[0]], part[1:])
    return b"".join(parts)
