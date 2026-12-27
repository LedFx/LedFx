"""Unit tests for Now Playing metadata normalisation helpers."""

from collections.abc import Callable

import pytest

from ledfx.nowplaying.normalise import (
    LONGEST_NAME,
    _normalise_compare,
    normalise_album,
    normalise_artist,
    normalise_title,
)


@pytest.mark.parametrize("tidied", [normalise_title, normalise_artist, normalise_album])
def test_a_long_name_is_cut(tidied: Callable[[str], str | None]) -> None:
    longest = "x" * LONGEST_NAME
    assert tidied(longest) == longest
    assert tidied(longest + "y") == longest


def test_official_video_suffix_with_trailing_text_is_stripped():
    title = "Stand Back (Official Music Video) [HD Remaster]"
    assert normalise_title(title, artist="Stevie Nicks") == "Stand Back"


def test_official_video_bracket_with_following_text_is_stripped():
    title = "Song [Official Music Video] feat. X"
    assert normalise_title(title, artist="Artist") == "Song"


def test_terminal_official_video_suffix_is_stripped():
    title = "Artist - Song (Official Music Video)"
    assert normalise_title(title, artist="Artist") == "Song"


@pytest.mark.parametrize(
    "artist",
    ["Roxy Music", "The Music", "MTV", "OneRepublic", "McFly", "AC/DC", "宇多田ヒカル"],
)
@pytest.mark.parametrize("title", ["{artist} - Song", "Song"])
def test_an_artists_own_name_stays(artist: str, title: str) -> None:
    title = title.format(artist=artist)
    assert normalise_artist(artist, title) == artist
    assert normalise_title(title, artist) == "Song"


@pytest.mark.parametrize(
    ("channel", "title", "artist"),
    [
        ("Porter Robinson - Topic", "Song", "Porter Robinson"),
        ("Roxy Music - Topic", "Song", "Roxy Music"),
        ("ValleyVEVO", "Song", "Valley"),
        ("Adele VEVO", "Song", "Adele"),
        ("MimiWebbVEVO", "Mimi Webb - Song (Official Video)", "Mimi Webb"),
        ("MimiWebbVEVO", "Song", "Mimi Webb"),
        ("OneRepublicVEVO", "OneRepublic - Song", "OneRepublic"),
        ("OneRepublicVEVO", "OneRepublic - Song (Official Video)", "OneRepublic"),
        ("Coldplay Official", "Song", "Coldplay"),
        ("Coldplay Official Channel", "Song", "Coldplay"),
        ("Zara Larsson Music", "Zara Larsson - Song (Official Video)", "Zara Larsson"),
        ("Zara Larsson Music", "Zara Larsson x MNEK - Song", "Zara Larsson"),
        ("Roxy Music TV", "Roxy Music - Song", "Roxy Music"),
    ],
)
def test_what_a_channel_adds_to_the_name_goes(
    channel: str, title: str, artist: str
) -> None:
    assert normalise_artist(channel, title) == artist
    assert normalise_title(title, normalise_artist(channel, title)) == "Song"


def test_a_title_in_another_script_stays_whole() -> None:
    title = "残酷な天使のテーゼ - Director's Edit"
    assert normalise_title(title, "高橋洋子") == title


@pytest.mark.parametrize(
    ("one", "other", "are_equal"),
    [
        ("宇多田ヒカル", "藤井風", False),
        ("हिन्दी", "हन्दा", False),
        ("Кино", "КИНО", True),
        ("÷", "=", False),
        ("!!!", "???", False),
        ("Beyoncé", "BEYONCE\u0301", True),
        ("Don’t Stop", "Don't stop", True),
        ("Don´t Stop", "Don't stop", True),
        ("Simon & Garfunkel", "Simon and Garfunkel", True),
        ("AC/DC", "AC-DC", True),
        ("", None, True),
    ],
)
def test_names_in_every_script_are_compared(
    one: str, other: str | None, are_equal: bool
) -> None:
    assert (_normalise_compare(one) == _normalise_compare(other)) is are_equal
