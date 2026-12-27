"""Shared metadata normalisation helpers for the Now Playing subsystem.

These functions clean up noisy metadata that originates from YouTube /
YouTube Music via SMTC — artist channel names, video-title suffixes, and
placeholder album values.

Used by:
- ledfx.nowplaying.album_art.musicbrainz  (before MusicBrainz queries)
- ledfx.nowplaying.service                (before displaying track text on LEDs)
"""

import re
import unicodedata

# A name longer than this is cut: no light shows more.
LONGEST_NAME = 300

# ---- Compiled patterns --------------------------------------------------

# YouTube auto-generated channel: "Porter Robinson - Topic"
_TOPIC_RE = re.compile(r"\s*-\s*topic\s*$", re.IGNORECASE)

# YouTube artist channel: "MimiWebbVEVO", "ValleyVEVO"
_VEVO_RE = re.compile(r"\s*vevo\s*$", re.IGNORECASE)

# Other common channel suffixes seen in YouTube SMTC metadata.
_CHANNEL_WORDS = r"(?:music|records|recordings|entertainment|channel|tv)"
# e.g. "Coldplay Official", "Coldplay Official Channel"
_OFFICIAL_RE = re.compile(rf"\s*official(?:\s+{_CHANNEL_WORDS})*\s*$", re.IGNORECASE)
# e.g. "Zara Larsson Music". But "Roxy Music" is the artist's own name.
_ARTIST_CHANNEL_SUFFIX_RE = re.compile(rf"\s+{_CHANNEL_WORDS}\s*$", re.IGNORECASE)

# Common YouTube video-title suffixes wrapped in parentheses or brackets.
# Matches any bracketed suffix that contains "official" or "video" anywhere,
# or is a standalone noise word (lyrics, visualiser, audio).
_TITLE_NOISE_RE = re.compile(
    r"\s*[\(\[]"
    r"\s*(?:[^\)\]]*\bofficial\b[^\)\]]*"
    r"|[^\)\]]*\bvideo\b[^\)\]]*"
    r"|lyrics?"
    r"|visuali[zs]er?"
    r"|audio"
    r")\s*[\)\]]\s*$",
    re.IGNORECASE,
)

# If a bracketed suffix explicitly marks official/video content, treat it as a
# hard cutoff and remove that block plus anything following it.
# e.g. "Stand Back (Official Music Video) [HD Remaster]" -> "Stand Back"
_TITLE_OFFICIAL_VIDEO_CUTOFF_RE = re.compile(
    r"\s*[\(\[]"
    r"\s*(?:[^\)\]]*\bofficial\b[^\)\]]*"
    r"|[^\)\]]*\bvideo\b[^\)\]]*)"
    r"\s*[\)\]].*$",
    re.IGNORECASE,
)

# Quality/resolution tags that YouTube appends — these block other suffix
# patterns from being reached because they sit at the end of the string.
# e.g. "Starman (Official Video) [4K]" -> "Starman (Official Video)" (first
# pass), then "(Official Video)" is removed on the next iteration.
_QUALITY_TAG_RE = re.compile(
    r"\s*[\(\[]\s*"
    r"(?:\d{3,4}[pP]"  # 720p, 1080p, 4320p
    r"|[248][kK]"  # 4K, 2K, 8K
    r"|[hH][dD]"  # HD
    r"|[hH][qQ]"  # HQ
    r"|[fF][hH][dD]"  # FHD
    r"|[uU][hH][dD]"  # UHD
    r")"
    r"\s*[\)\]]\s*$",
    re.IGNORECASE,
)

# Version/remaster suffixes — MusicBrainz stores these separately and they
# add noise to both queries and LED display text.
# e.g. "In This Town (2018 Remastered)" -> "In This Town"
_VERSION_SUFFIX_RE = re.compile(
    r"\s*[\(\[]\s*"
    r"(?:"
    r"(?:\d{4}\s+)?remaster(?:ed)?"
    r"|remastered\s+version"
    r"|remaster(?:ed)?\s+\d{4}"
    r"|single\s+version"
    r"|album\s+version"
    r"|radio\s+edit"
    r"|edit"
    r")"
    r"\s*[\)\]]\s*$",
    re.IGNORECASE,
)

# Unbracketed "- Official Video" / "- Official Audio" / "- Lyric Video" etc.
# YouTube often appends these outside of parentheses.
_TITLE_UNBRACKETED_NOISE_RE = re.compile(
    r"\s*[-\u2013\u2014]\s*"
    r"(?:official\s+(?:video|audio|music\s+video|lyric\s+video|visuali[zs]er?)"
    r"|lyric\s+video"
    r"|lyrics?\s+video"
    r")\s*$",
    re.IGNORECASE,
)

_DASH_RE = re.compile(r"\s+[-\u2013\u2014]\s+")

# Collaboration connector words in normalised (lower-case, stripped) text.
# Used to detect "Artist x Feature", "Artist feat. Feature" etc. as an
# artist-prefix segment of a title.
_COLLAB_CONNECTOR_RE = re.compile(r"\b(?:feat|ft|x|and|with)\b")

# After stripping the artist prefix from a title, a YouTube channel-suffix
# token can be left at the start.
# e.g. "Topic - Missionary Man" after "Eurythmics - " was removed.
_TITLE_CHANNEL_PREFIX_RE = re.compile(
    r"^(?:topic|vevo)\s*[-\u2013\u2014]\s*",
    re.IGNORECASE,
)

# Album placeholder values that mean "no album".
_EMPTY_ALBUMS = {
    "",
    "unknown",
    "unknown album",
    "none",
    "n/a",
    "null",
}


# ---- Low-level helpers --------------------------------------------------


def _clean_spaces(value: str) -> str:
    """Collapse repeated whitespace and trim."""
    return re.sub(r"\s+", " ", value).strip()


def _cut(name: str) -> str:
    return name[:LONGEST_NAME]


def _normalise_compare(value: str | None) -> str:
    """Normalise a string for case-insensitive / punctuation-agnostic comparison.

    Returns the words, in any script, for equality and fuzzy-similarity checks.
    """
    if not value:
        return ""
    value = value.replace("\u00b4", "'").replace("&", " and ")
    value = unicodedata.normalize("NFKC", value).casefold()
    # Marks (M) are the vowels in Hindi and Thai, for example.
    words = "".join(
        character if unicodedata.category(character)[0] in "LMN" else " "
        for character in value
    )
    # An album can be called "÷".
    return _clean_spaces(words) or _clean_spaces(value)


def _split_camel_case(value: str) -> str:
    """Insert spaces at camelCase boundaries.

    Examples::

        MimiWebb  -> Mimi Webb
        ABCArtist -> ABC Artist
    """
    value = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", value)
    value = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", value)
    return value.strip()


def _strip_title_suffixes(title: str) -> str:
    """Iteratively strip known YouTube/version suffixes from the end of a title."""
    prev = None
    while prev != title:
        prev = title
        title = _TITLE_OFFICIAL_VIDEO_CUTOFF_RE.sub("", title).strip()
        title = _QUALITY_TAG_RE.sub("", title).strip()
        title = _TITLE_NOISE_RE.sub("", title).strip()
        title = _TITLE_UNBRACKETED_NOISE_RE.sub("", title).strip()
        title = _VERSION_SUFFIX_RE.sub("", title).strip()
    return title


def _title_names(title: str | None, artist: str) -> bool:
    """Whether the title begins with this artist, alone or with others, as in
    "Zara Larsson x MNEK - Never Forget You"."""
    before_dash, *after_dash = _DASH_RE.split(title or "", maxsplit=1)
    if not after_dash:
        return False
    named, artist = _normalise_compare(before_dash), _normalise_compare(artist)
    others = named.removeprefix(artist)
    return named == artist or (
        named.startswith(artist + " ")
        and _COLLAB_CONNECTOR_RE.search(others) is not None
    )


# ---- Public API ---------------------------------------------------------


def normalise_artist(artist: str | None, title: str | None = None) -> str:
    """Normalise a YouTube-style artist/channel name. Where the name alone
    leaves a doubt, the track's title can tell: it often begins with the artist.

    Examples::

        ValleyVEVO               -> Valley
        MimiWebbVEVO             -> Mimi Webb
        Porter Robinson - Topic  -> Porter Robinson
        Zara Larsson Music       -> Zara Larsson, in "Zara Larsson - Lush Life"
        Roxy Music               -> Roxy Music
    """
    if not artist:
        return ""

    artist = _clean_spaces(_cut(artist))
    title = _cut(title or "")

    # Strip " - Topic" (YouTube auto-generated topic channels)
    artist = _TOPIC_RE.sub("", artist).strip()

    for suffix in (_VEVO_RE, _OFFICIAL_RE):
        name = suffix.sub("", artist)
        # A name without spaces can come from a channel such as "MimiWebbVEVO".
        is_joined = " " not in artist and name != artist
        if is_joined and not _title_names(title, name):
            name = _split_camel_case(name)
        artist = name

    name = artist
    while (shorter := _ARTIST_CHANNEL_SUFFIX_RE.sub("", name)) != name:
        name = shorter
        if _title_names(title, name):
            return name
    return artist


def without_channel_words(artist: str) -> str:
    """The artist, if this is the name of a channel, such as "Zara Larsson Music". It can
    also be the artist's own name, such as "Roxy Music": look for that one first."""
    while (shorter := _ARTIST_CHANNEL_SUFFIX_RE.sub("", artist)) != artist:
        artist = shorter
    return artist


def normalise_title(title: str | None, artist: str = "") -> str:
    """Remove YouTube/video/release noise from a track title.

    Examples::

        Mimi Webb - Erase You (Official Music Video)      -> Erase You
        Song Name [Official Video]                        -> Song Name
        In This Town (2018 Remastered)                    -> In This Town
        Eurythmics - Topic - Missionary Man (2018 Rem...) -> Missionary Man
    """
    if not title:
        return ""

    title = _clean_spaces(_cut(title))
    artist = normalise_artist(artist, title)

    title = _strip_title_suffixes(title)

    # Remove redundant leading "Artist - " / "Artist – " / "Artist: " prefix.
    if artist:
        title = re.sub(
            rf"^{re.escape(artist)}\s*[-\u2013\u2014:]\s*",
            "",
            title,
            flags=re.IGNORECASE,
        ).strip()

    # Fallback: the part before the first " - " can write the artist in another
    # way, as a channel does, or name others too ("Campbell x Alcemist - Title").
    before_dash, *after_dash = _DASH_RE.split(title, maxsplit=1)
    if artist and after_dash:
        left = normalise_artist(before_dash)
        is_artist = _normalise_compare(left) == _normalise_compare(artist)
        if is_artist or _title_names(title, artist):
            title = after_dash[0].strip()

    # Strip any residual YouTube channel-suffix token at the front, e.g.
    # "Topic - Missionary Man" left after "Eurythmics - " was removed.
    title = _TITLE_CHANNEL_PREFIX_RE.sub("", title).strip()

    title = _strip_title_suffixes(title)
    return _clean_spaces(title)


def normalise_album(album: str | None) -> str | None:
    """Return None for placeholder album values, otherwise the cleaned string.

    Examples::

        "Unknown album" -> None
        ""              -> None
        "Thriller"      -> "Thriller"
    """
    if album is None:
        return None
    album = _clean_spaces(_cut(album))
    if album.lower() in _EMPTY_ALBUMS:
        return None
    return album
