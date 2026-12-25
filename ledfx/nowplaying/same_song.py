"""Whether the track that plays is the song that somebody chose a moment of.

A moment is only right in the same recording, and a wrong scene is worse than none. So
whatever leaves a doubt is another song: a live version, an edit, a remix, or a radio
station, which tells no length and counts its own time."""

import re
import unicodedata
from typing import NamedTuple, Self

from ledfx.configuration.migrations.song_moments import song_name_of
from ledfx.configuration.models import SongMoment
from ledfx.nowplaying.models import TrackMetadata

# Players round the length, and some count the silence at the end.
_LENGTHS_DIFFER_MS = 2000

# None: some services leave out the quotes that belong to a title, as in "Heroes".
_SAME_CHARACTER = str.maketrans(
    {"’": "'", "‘": "'", "`": "'", "´": "'", "–": "-", "—": "-"}
    | dict.fromkeys('"“”„«»')
)
# Not the X of "Lil Nas X & Jack Harlow", which has another joiner after it.
_BETWEEN_ARTISTS = re.compile(
    r"\s*[,;/&]\s*"
    r"|\s+(?:feat|ft|featuring)\b\.?\s+"
    r"|\s+x\s+(?![,;/&]|(?:feat|ft|featuring|x)\b)"
)

# "Song - Live", "Song (Live)" and "Song [Live]" are three ways to write one title.
_ENDS_WITH_VERSION = re.compile(
    r"(?P<name>.+?)\s*[(\[](?P<in_brackets>[^()\[\]]+)[)\]]"
    r"|(?P<before>.+)\s-\s(?P<after_dash>.+)"
)
_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)*")
# What one service adds to a title and another leaves out, of the same recording.
_FEATURED = re.compile(r"(?:feat|ft|featuring)\b.*?(?:\s-\s|$)")
_REMASTER = r"(?:digital(?:ly)? )?remaster(?:ed)?(?: version)?"
# A year on both sides: the one before it is that of the recording.
_NO_VERSION = re.compile(
    rf"\b(?:{_REMASTER} \d{{4}}|(?:\d{{4}} )?{_REMASTER}(?! \d{{4}}\b)"
    r"|explicit(?: version)?)\b"
)


class Song(NamedTuple):
    """What tells a song from others, as far as it is known."""

    title: str | None
    artist: str | None
    duration_ms: float | None
    # Spotify's id.
    song_id: str | None

    @classmethod
    def of(cls, track: TrackMetadata) -> Self:
        duration_ms = None if track.duration is None else track.duration * 1000
        return cls(track.title, track.artist, duration_ms, track.song_id)


class _Title(NamedTuple):
    name: str
    version: str
    """In words, such as "live at wembley 1986". Empty for most songs."""


def is_same_song(moment: SongMoment, song: Song) -> bool:
    """By Spotify's id where both have one, or else by title, artist and length."""
    if moment.song_id is not None and song.song_id is not None:
        return moment.song_id == song.song_id
    if not song.title or not song.artist or song.duration_ms is None:
        return False
    artist = _plain(song.artist)
    if moment.duration_ms is None:
        # An old one. Without its length, nothing in the title can be left out.
        title = _title(song.title, additions=True)
        return any(
            _is_same_artist(_plain(its_artist), artist)
            and _title(its_title, additions=True) == title
            for its_title, its_artist in _readings(moment)
        )
    return (
        abs(moment.duration_ms - song.duration_ms) <= _LENGTHS_DIFFER_MS
        and _is_same_artist(_plain(moment.artist), artist)
        and _title(moment.title, additions=False) == _title(song.title, additions=False)
    )


def _plain(text: str) -> str:
    """Without what people don't hear: the case, spaces, quotes and the kind of
    apostrophe."""
    same_accents = unicodedata.normalize("NFKC", text.translate(_SAME_CHARACTER))
    return " ".join(same_accents.casefold().split())


def _title(text: str, *, additions: bool) -> _Title:
    """Without additions, also what says nothing of the recording is left out."""
    name, versions = _plain(text), list[str]()
    while found := _ENDS_WITH_VERSION.fullmatch(name):
        name = found["name"] or found["before"]
        version = found["in_brackets"] or found["after_dash"]
        if not additions:
            version = _FEATURED.sub("", version)
        versions.insert(0, " ".join(_WORD.findall(version)) or version)
    if not additions:
        versions = [_NO_VERSION.sub("", version) for version in versions]
    return _Title(name, " ".join(" ".join(versions).split()))


def _is_same_artist(one: str, other: str) -> bool:
    """One player tells the first artist only, another all of them. Music Assistant
    can turn them round."""
    fewer, more = sorted((_artists(one), _artists(other)), key=len)
    return bool(fewer) and fewer <= more


def _artists(names: str) -> set[str]:
    return {name for name in _BETWEEN_ARTISTS.split(names) if name}


def _readings(moment: SongMoment) -> list[tuple[str, str]]:
    """The titles and artists that "Title - Artist" can mean: both can have a " - "."""
    parts = song_name_of(moment.title, moment.artist).split(" - ")
    return [
        (" - ".join(parts[:place]), " - ".join(parts[place:]))
        for place in range(1, len(parts))
    ]
