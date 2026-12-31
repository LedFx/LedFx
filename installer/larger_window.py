"""Makes the window of LedFx's setup larger than NSIS's own.

NSIS takes the sizes of its window and pages from the dialogs in a program that comes with
it, modern.exe, and has no setting for them. This writes a copy of that program with other
sizes in its dialogs. Nothing else in it changes, and Windows never runs it: makensis
only reads the dialogs. ledfx.nsi calls this."""

import struct
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

RT_DIALOG = 5

# In dialog units, which grow with the font: about 1.5 pixels across and 1.6 down
WIDER = 60
TALLER = 50


class Cut(NamedTuple):
    """Where a dialog is pulled apart. What lies across the cut grows, and what lies
    beyond it moves."""

    across: dict[int, int]  # how much wider, by where
    down: dict[int, int]


PAGE = Cut({150: WIDER}, {60: TALLER})
CUTS = {
    102: PAGE,  # the license
    108: PAGE,  # with two buttons to accept it or not
    109: PAGE,  # with a box
    104: Cut(
        {150: WIDER // 2, 250: WIDER // 2}, {60: TALLER}
    ),  # components: list, text
    105: Cut({150: WIDER}, {100: TALLER}),  # the window around the pages
    106: PAGE,  # installing
}


class Control(NamedTuple):
    id: int
    at: int  # of its x, y, width and height in the file
    place: tuple[int, int, int, int]


def dialogs(program: bytes) -> Iterator[tuple[int, Control, list[Control]]]:
    """Each dialog in a program: its number, itself and what is in it."""
    pe = _number(program, 0x3C, "I")
    sections = _number(program, pe + 6)
    first = pe + 24 + _number(program, pe + 20)
    for section in range(first, first + 40 * sections, 40):
        if program[section : section + 8].rstrip(b"\0") == b".rsrc":
            address, _, start = struct.unpack_from("<3I", program, section + 12)
            break
    else:
        raise ValueError("no resources")
    for kind, names in _entries(program, start, 0):
        if kind != RT_DIALOG:
            continue
        for name, languages in _entries(program, start, names):
            for _, data in _entries(program, start, languages):
                at = _number(program, start + data, "I") - address + start
                yield (name, *_dialog(program, at))


def _number(program: bytes, at: int, kind: str = "H") -> int:
    (number,) = struct.unpack_from("<" + kind, program, at)
    return number


def _entries(program: bytes, start: int, folder: int) -> Iterator[tuple[int, int]]:
    named, numbered = struct.unpack_from("<2H", program, start + folder + 12)
    for entry in range(named + numbered):
        yield (
            _number(program, start + folder + 16 + 8 * entry, "I"),
            _number(program, start + folder + 20 + 8 * entry, "I") & 0x7FFFFFFF,
        )


def _dialog(program: bytes, at: int) -> tuple[Control, list[Control]]:
    is_new = program[at : at + 4] == b"\x01\0\xff\xff"  # a DLGTEMPLATEEX
    style = _number(program, at + (12 if is_new else 0), "I")
    count = _number(program, at + (16 if is_new else 8))
    place = at + (18 if is_new else 10)
    itself = Control(0, place, struct.unpack_from("<4h", program, place))
    end = place + 8
    for _ in range(3):  # its menu, class and title
        end = _after_name(program, end)
    if style & 0x40:  # DS_SETFONT
        end = _after_name(program, end + (6 if is_new else 2))
    controls = []
    for _ in range(count):
        begin = at + (end - at + 3 & ~3)
        place = begin + (12 if is_new else 8)
        number = _number(program, place + 8, "I" if is_new else "H")
        controls.append(
            Control(number, place, struct.unpack_from("<4h", program, place))
        )
        end = _after_name(program, place + (12 if is_new else 10))  # its class
        end = _after_name(program, end)  # its text
        extra = _number(program, end)
        end += 2 + extra
    return itself, controls


def _after_name(program: bytes, at: int) -> int:
    """Where a text or the number of a resource ends."""
    if _number(program, at) == 0xFFFF:
        return at + 4
    while _number(program, at):
        at += 2
    return at + 2


def make_larger(program: bytes) -> bytes:
    larger = bytearray(program)
    left = set(CUTS)
    for number, itself, controls in dialogs(program):
        if number not in CUTS:
            continue
        left.remove(number)
        cut = CUTS[number]
        for each in (itself, *controls):
            x, y, width, height = each.place
            place = (
                _moved(x, cut.across),
                _moved(y, cut.down),
                _moved(x + width, cut.across) - _moved(x, cut.across),
                _moved(y + height, cut.down) - _moved(y, cut.down),
            )
            struct.pack_into("<4h", larger, each.at, *place)
    if left:
        raise ValueError(f"no dialogs {sorted(left)}: did NSIS change them?")
    return bytes(larger)


def _moved(edge: int, cuts: dict[int, int]) -> int:
    return edge + sum(more for at, more in cuts.items() if edge > at)


if __name__ == "__main__":
    ours, theirs = Path(sys.argv[2]), Path(sys.argv[1])
    ours.write_bytes(make_larger(theirs.read_bytes()))
