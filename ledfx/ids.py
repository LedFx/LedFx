"""Ids: how LedFx refers to what it stores.

An id is a kind's prefix and ten random characters, such as
"vrt_8k3q2m9xwz". It says nothing about the thing it names, never changes,
and is never used again for another. LedFx makes every id; a client can't
choose one. What users see and change is the name (ledfx.names).
"""

import hashlib
import re
import secrets
from collections.abc import Container, Generator
from contextlib import contextmanager
from enum import StrEnum
from typing import Protocol

from typing_extensions import override

# Crockford's base32 in lower case: no i, l, o or u, which are easily
# misread.
_CHARACTERS = "0123456789abcdefghjkmnpqrstvwxyz"
_BITS_PER_CHARACTER = 5
_LENGTH = 10
ID_BITS = _LENGTH * _BITS_PER_CHARACTER


class IdKind(StrEnum):
    """What an id names. The value is the id's prefix."""

    VIRTUAL = "vrt"
    DEVICE = "dev"
    HUB = "hub"
    SCENE = "scn"
    USER_PRESET = "pst"
    PLAYLIST = "pls"
    INTEGRATION = "int"
    VENUE = "ven"
    COLOR = "col"
    GRADIENT = "grd"
    DMX_MAPPING = "dmx"
    CONTROL_MAPPING = "ctl"
    QLC_LISTENER = "lst"
    SAVED_EFFECT = "eff"
    DRAFT = "drf"
    FLASH = "fls"
    SONG_MOMENT = "mom"


def id_pattern(kind: IdKind) -> str:
    """The regular expression that a whole id of this kind matches."""
    return f"^{kind}_[{_CHARACTERS}]{{{_LENGTH}}}$"


def is_id(kind: IdKind, text: str) -> bool:
    """Whether text has the form of an id of this kind."""
    # Not match(): "$" would let a line break through at the end.
    return re.fullmatch(id_pattern(kind), text) is not None


def id_from_number(kind: IdKind, number: int) -> str:
    """The id of this kind for a number of ID_BITS bits."""
    if not 0 <= number < 1 << ID_BITS:
        raise ValueError(f"{number} does not fit in {ID_BITS} bits")
    characters: list[str] = []
    for _position in range(_LENGTH):
        number, character = divmod(number, len(_CHARACTERS))
        characters.append(_CHARACTERS[character])
    return f"{kind}_{''.join(reversed(characters))}"


def id_from_place(
    kind: IdKind, owner_id: str, place: int, taken: Container[str]
) -> str:
    """An id for the entry at this place in what owner_id keeps, that is not in
    taken. It is computed, so the same config.json always gives the same ids:
    after a save that failed, or a backup put back, nothing that remembers an id
    has to learn a new one."""
    attempt = 0
    while True:
        seed = f"{owner_id}\0{place}\0{attempt}"
        # config.json can hold half an emoji, which plain UTF-8 refuses.
        digest = hashlib.sha256(seed.encode("utf-8", "surrogatepass")).digest()
        candidate = id_from_number(
            kind, int.from_bytes(digest, "big") >> (256 - ID_BITS)
        )
        if candidate not in taken:
            return candidate
        attempt += 1


class IdSource(Protocol):
    """Where new ids get their numbers from."""

    def next_number(self) -> int:
        """A number of ID_BITS bits."""
        ...


class RandomIdSource(IdSource):
    """Numbers nobody can guess."""

    @override
    def next_number(self) -> int:
        return secrets.randbits(ID_BITS)


_source: IdSource = RandomIdSource()


@contextmanager
def ids_from(source: IdSource) -> Generator[None, None, None]:
    """Take the numbers of new ids from source, for a test that needs to
    know them."""
    global _source
    previous_source = _source
    _source = source
    try:
        yield
    finally:
        _source = previous_source


def new_id(kind: IdKind, taken: Container[str]) -> str:
    """An id of this kind that is not in taken."""
    while True:
        candidate = id_from_number(kind, _source.next_number())
        if candidate not in taken:
            return candidate
