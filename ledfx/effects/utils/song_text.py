"""The song that plays, in a text that a person typed: {title}, {artist}, {album}."""

import re
from dataclasses import dataclass

_PLACEHOLDER = r"\{(title|artist|album)\}"
# Hyphen, en and em dash, bar, colon, slash, comma, middle dot, bullet and blanks.
_JOINER = r"[-\u2013\u2014|:/,\u00b7\u2022\s]*"
_JOINED = re.compile(rf"({_JOINER}){_PLACEHOLDER}")
_ROW = re.compile(rf"{_PLACEHOLDER}(?:{_JOINER}{_PLACEHOLDER})*")
_ONLY_NAMES = rf"{_JOINER}{_ROW.pattern}{_JOINER}"
_IN_BRACKETS = re.compile(rf"\s?(?:\({_ONLY_NAMES}\)|\[{_ONLY_NAMES}\])")


@dataclass(frozen=True)
class Song:
    """What it is called. Empty: nobody says, or nothing plays."""

    title: str = ""
    artist: str = ""
    album: str = ""


def names_the_song(text: str) -> bool:
    """Whether with_song changes it."""
    return _ROW.search(text) is not None


def with_song(text: str, song: Song) -> str:
    """text with the song's names in place of {title}, {artist} and {album}. All else
    stays as it is typed, also other braces, and so does what the names have in them.

    Where only joiners stand between two placeholders, a joiner shows only between two
    names: "{artist} - {title}" is the title alone when nobody says the artist. And
    brackets with nothing else in them, as in "{title} ({album})", show only with a
    name."""
    names = {"title": song.title, "artist": song.artist, "album": song.album}

    def filled(row: re.Match[str]) -> str:
        shown = ""
        for joiner, placeholder in _JOINED.findall(row[0]):
            name = names[placeholder]
            if name:
                shown += joiner + name if shown else name
        return shown

    def kept(brackets: re.Match[str]) -> str:
        placeholders = re.findall(_PLACEHOLDER, brackets[0])
        return brackets[0] if any(names[each] for each in placeholders) else ""

    return _ROW.sub(filled, _IN_BRACKETS.sub(kept, text))
