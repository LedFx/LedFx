"""Which track is the song of a moment (ledfx/nowplaying/same_song.py)."""

import pytest

from ledfx.configuration.models import SongMoment
from ledfx.nowplaying.models import TrackMetadata
from ledfx.nowplaying.same_song import Song, is_same_song

SPOTIFY_ID = "2JRo0gjbX4GrCqBYdRohoo"
ANOTHER_ID = "4uLU6hMCjMI75M1A2tKUQC"


def moment(
    title: str,
    artist: str,
    seconds: float | None = 200.0,
    song_id: str | None = None,
) -> SongMoment:
    return SongMoment.model_validate(
        {
            "id": "mom_0000000001",
            "scene_id": "scn_1",
            "title": title,
            "artist": artist,
            "song_id": song_id,
            "duration_ms": None if seconds is None else round(seconds * 1000),
            "position_ms": 1000,
        }
    )


def track(
    title: str | None,
    artist: str | None,
    seconds: float | None = 200.0,
    song_id: str | None = None,
) -> Song:
    return Song.of(
        TrackMetadata(
            "sendspin",
            title=title,
            artist=artist,
            duration=seconds,
            track_id=None if song_id is None else f"spotify:track:{song_id}",
        )
    )


@pytest.mark.parametrize(
    ("chosen", "playing"),
    [
        # What services write differently, of one recording.
        (("Heroes - 2017 Remaster", "David Bowie"), ("Heroes", "David Bowie")),
        (
            ("Bohemian Rhapsody - Remastered 2011", "Queen"),
            ("Bohemian Rhapsody (2011 Remaster)", "Queen"),
        ),
        (
            ("Dreams - 2004 Remaster", "Fleetwood Mac"),
            ("Dreams (Remastered)", "Fleetwood Mac"),
        ),
        (
            ("Titanium (feat. Sia)", "David Guetta"),
            ("Titanium", "David Guetta feat. Sia"),
        ),
        (
            ("One More Time [ft. Romanthony]", "Daft Punk"),
            ("One More Time", "Daft Punk"),
        ),
        # All the artists, or the first one only.
        (("Under Pressure", "Queen"), ("Under Pressure", "Queen, David Bowie")),
        (("Under Pressure", "Queen & David Bowie"), ("Under Pressure", "Queen")),
        (("Under Pressure", "Queen"), ("Under Pressure", "Queen/David Bowie")),
        # All of them, each service in its own way.
        (
            ("Under Pressure", "Queen, David Bowie"),
            ("Under Pressure", "Queen/David Bowie"),
        ),
        (
            ("Under Pressure", "Queen, David Bowie"),
            ("Under Pressure", "David Bowie/Queen"),
        ),
        (("Under Pressure", "Queen"), ("Under Pressure", "David Bowie/Queen")),
        (("Yellow", "Coldplay & BTS"), ("Yellow", "Coldplay X BTS")),
        (
            ("Kyle", "Fred again.., Delilah Montagu"),
            ("Kyle", "Fred again.. & Delilah Montagu"),
        ),
        (("Titanium", "David Guetta feat. Sia"), ("Titanium", "David Guetta; Sia")),
        (
            ("INDUSTRY BABY", "Lil Nas X"),
            ("INDUSTRY BABY", "Lil Nas X & Jack Harlow"),
        ),
        (
            ("INDUSTRY BABY", "Lil Nas X, Jack Harlow"),
            ("INDUSTRY BABY", "Lil Nas X feat. Jack Harlow"),
        ),
        (
            ("Radioactive", "Imagine Dragons"),
            ("Radioactive", "Imagine Dragons feat. X Ambassadors"),
        ),
        (
            ("Radioactive", "Imagine Dragons, X Ambassadors"),
            ("Radioactive", "Imagine Dragons feat. X Ambassadors"),
        ),
        (
            ("Sucker for Pain", "Lil Wayne & X Ambassadors"),
            ("Sucker for Pain", "X Ambassadors"),
        ),
        # Quotes that belong to the title.
        (('"Heroes" - 2017 Remaster', "David Bowie"), ("“Heroes”", "David Bowie")),
        (
            ('"Heroes" (Live; 2017 Remaster)', "David Bowie"),
            ("Heroes - Live", "David Bowie"),
        ),
        # Case, spaces, apostrophes and dashes.
        (("Don´t Stop Me Now", "Queen"), ("Don't Stop Me Now", "Queen")),
        (("Don’t Stop Me Now", "Queen"), ("don't  stop me now", "QUEEN")),
        (("Déjà Vu", "Beyoncé"), ("De\u0301ja\u0300 Vu", "Beyonce\u0301")),
        (("Song 2 – Live", "Blur"), ("Song 2 - Live", "Blur")),
        # The version after a dash, as Spotify has it, or in brackets.
        (("Creep - Acoustic", "Radiohead"), ("Creep (Acoustic)", "Radiohead")),
        (("Creep [Live]", "Radiohead"), ("Creep - Live", "Radiohead")),
        (
            ("One More Time - Radio Edit", "Daft Punk"),
            ("One More Time (Radio Edit)", "Daft Punk"),
        ),
        (
            ("Under Pressure - Live at Wembley / 1986", "Queen"),
            ("Under Pressure (Live at Wembley 1986)", "Queen"),
        ),
        (
            ("Under Pressure (Live) [2011 Remaster]", "Queen"),
            ("Under Pressure (Live 2011 Remaster)", "Queen"),
        ),
        (
            ("Eleanor Rigby - Mono / Remastered 2015", "The Beatles"),
            ("Eleanor Rigby (Mono)", "The Beatles"),
        ),
        (("Stan [Explicit]", "Eminem"), ("Stan", "Eminem")),
        (
            ("Shake It Off (Taylor's Version) [Explicit]", "Taylor Swift"),
            ("Shake It Off - Taylor’s Version", "Taylor Swift"),
        ),
        (
            ("Dreams - 2002 Digital Remaster", "Fleetwood Mac"),
            ("Dreams", "Fleetwood Mac"),
        ),
        (
            ("Dreams - Digitally Remastered 2004", "Fleetwood Mac"),
            ("Dreams", "Fleetwood Mac"),
        ),
        (("Help! - 2015 Remastered Version", "The Beatles"), ("Help!", "The Beatles")),
        (
            ("Hey Jude (Take 2 - Remastered)", "The Beatles"),
            ("Hey Jude (Take 2)", "The Beatles"),
        ),
        (
            ("Radio Ga Ga - Live 1986 / Remastered 2011", "Queen"),
            ("Radio Ga Ga (Live 1986)", "Queen"),
        ),
        (
            ("Hotel California - Live On MTV, 1994", "Eagles"),
            ("Hotel California (Live On MTV, 1994)", "Eagles"),
        ),
        # A name with a dash or with brackets of its own.
        (
            ("Blue (Da Ba Dee) - Gabry Ponte Video Edit", "Eiffel 65"),
            ("Blue (Da Ba Dee) (Gabry Ponte Video Edit)", "Eiffel 65"),
        ),
        (("A - B - Live", "Band"), ("A - B (Live)", "Band")),
        (
            ("(I Can't Get No) Satisfaction - Mono", "The Rolling Stones"),
            ("(I Can't Get No) Satisfaction (Mono)", "The Rolling Stones"),
        ),
    ],
)
def test_the_same_recording_on_another_service(
    chosen: tuple[str, str], playing: tuple[str, str]
) -> None:
    assert is_same_song(moment(*chosen), track(*playing, seconds=201.5))
    assert is_same_song(moment(*playing), track(*chosen, seconds=198.5))


@pytest.mark.parametrize(
    ("chosen", "playing"),
    [
        (("Creep", "Radiohead"), ("Creep (Acoustic)", "Radiohead")),
        (("Creep", "Radiohead"), ("Creep - Live", "Radiohead")),
        (("Alive", "Pearl Jam"), ("Alive (2021 Remix)", "Pearl Jam")),
        (("Alive", "Pearl Jam"), ("Alive - 2009 Remix", "Pearl Jam")),
        (("One More Time", "Daft Punk"), ("One More Time - Radio Edit", "Daft Punk")),
        (("Blue Monday", "New Order"), ("Blue Monday '88", "New Order")),
        (("Creep - Live", "Radiohead"), ("Creep - Acoustic", "Radiohead")),
        (
            ("Under Pressure (Live)", "Queen"),
            ("Under Pressure - Live at Wembley / 1986", "Queen"),
        ),
        (
            ("Shake It Off", "Taylor Swift"),
            ("Shake It Off (Taylor's Version)", "Taylor Swift"),
        ),
        (("Eleanor Rigby - 2015 Mix", "The Beatles"), ("Eleanor Rigby", "The Beatles")),
        (("Stan (Clean)", "Eminem"), ("Stan [Explicit]", "Eminem")),
        (("Take on Me", "a-ha"), ("Take On Me (Kygo Remix)", "a-ha")),
        (
            ("Fortnight", "Taylor Swift"),
            ("Fortnight (Acoustic Version)", "Taylor Swift"),
        ),
        (
            ("Levitating (feat. DaBaby)", "Dua Lipa"),
            ("Levitating (feat. DaBaby) (Don Diablo Remix)", "Dua Lipa"),
        ),
        (("Levitating (feat. DaBaby - Live)", "Dua Lipa"), ("Levitating", "Dua Lipa")),
        (
            ("Dreams (Live at Wembley, 6/20/80)", "Fleetwood Mac"),
            ("Dreams (Live 1980, Paris, France)", "Fleetwood Mac"),
        ),
        (
            ("Radio Ga Ga (Live 1986 Remastered 2011)", "Queen"),
            ("Radio Ga Ga (Live)", "Queen"),
        ),
        (
            ("Radioactive", "Ambassadors"),
            ("Radioactive", "Imagine Dragons feat. X Ambassadors"),
        ),
        # Whatever is in the last part counts.
        (("Heroes (we could be)", "Alesso"), ("Heroes", "Alesso")),
        (("Blue (Da Ba Dee)", "Eiffel 65"), ("Blue", "Eiffel 65")),
        (
            ("Lovely - Tribute to Billie Eilish and Khalid", "Band"),
            ("Lovely", "Band"),
        ),
        # The word belongs to the name here.
        (("We Live", "Superheaven"), ("We (Live)", "Superheaven")),
        (("Song (!!!)", "Band"), ("Song", "Band")),
        (("Hurt", "Nine Inch Nails"), ("Hurt", "Johnny Cash")),
        (("Intro", "The xx"), ("Intro", "alt-J")),
        (("Hurt", "Johnny Cash, June"), ("Hurt", "Johnny Cash, Nine Inch Nails")),
        # An artist's name begins like another's.
        (("Silent Lucidity", "Queen"), ("Silent Lucidity", "Queensrÿche")),
        (("Alone", "Heart"), ("Alone", "Heartless Bastards")),
        # "Love - Hate" is no song "Love" by "Hate".
        (("Love - Hate", "Band"), ("Love", "Hate - Band")),
    ],
)
def test_another_recording_or_song(
    chosen: tuple[str, str], playing: tuple[str, str]
) -> None:
    assert not is_same_song(moment(*chosen), track(*playing))
    assert not is_same_song(moment(*playing), track(*chosen))


@pytest.mark.parametrize("seconds", [197.9, 202.1, 312.0, None])
def test_a_song_of_another_length_is_another_recording(seconds: float | None) -> None:
    """A radio station tells no length, and its time isn't that of the song."""
    chosen = moment("Hey Jude", "The Beatles", 200.0)
    assert not is_same_song(chosen, track("Hey Jude", "The Beatles", seconds))


@pytest.mark.parametrize(
    ("on_spotify", "through_music_assistant"),
    [
        ("Steady Beat - Remastered 2011", "Steady Beat (Remastered 2011)"),
        ("Steady Beat - 2011 Remaster", "Steady Beat (2011 Remaster)"),
        (
            "Steady Beat - 2011 Remastered Version",
            "Steady Beat (2011 Remastered Version)",
        ),
        ("Steady Beat - 2011 Digital Remaster", "Steady Beat (2011 Digital Remaster)"),
        (
            "Steady Beat - Live at Wembley / 1986",
            "Steady Beat (Live at Wembley / 1986)",
        ),
        ("Steady Beat - Single Version", "Steady Beat (Single Version)"),
        ("Steady Beat (feat. Anna)", "Steady Beat"),
        ("Steady Beat (feat. Anna) - Remastered 2011", "Steady Beat (Remastered 2011)"),
        ("Steady Beat - 2011 Mix", "Steady Beat (2011 Mix)"),
        ('Steady Beat - From "The Film"', 'Steady Beat - From "The Film"'),
        ("Steady Beat (Remix) (2011 Remaster)", "Steady Beat (Remix 2011 Remaster)"),
    ],
)
def test_a_moment_from_spotify_starts_through_music_assistant(
    on_spotify: str, through_music_assistant: str
) -> None:
    """Music Assistant 2.11 parts the version from the name, and tells both as
    "name (version)"."""
    chosen = moment(on_spotify, "Test Bed", song_id=SPOTIFY_ID)
    assert is_same_song(chosen, track(through_music_assistant, "Test Bed"))


def test_spotifys_id_decides_where_both_have_one() -> None:
    chosen = moment("Halo", "Beyoncé", song_id=SPOTIFY_ID)
    assert is_same_song(chosen, track("Other", None, None, SPOTIFY_ID))
    assert not is_same_song(chosen, track("Halo", "Beyoncé", 200.0, ANOTHER_ID))
    assert is_same_song(chosen, track("Halo", "Beyoncé"))
    assert is_same_song(
        moment("Halo", "Beyoncé"), track("Halo", "Beyoncé", song_id=SPOTIFY_ID)
    )


@pytest.mark.parametrize(
    ("playing", "same"),
    [
        (("Song - Live", "Band"), True),
        (("song - live", "Band, Other"), True),
        (("Song (Live)", "Band"), True),
        # Its artist can have a " - " too.
        (("Song", "Live - Band"), True),
        (("Song", "Band"), False),
        (("Song", "Live"), False),
        # The length would say whether it is the same recording.
        (("Song - Live (Remastered 2011)", "Band"), False),
    ],
)
def test_an_old_moment_has_no_length_and_needs_the_same_title(
    playing: tuple[str, str], same: bool
) -> None:
    old = moment("Song - Live", "Band", None, SPOTIFY_ID)
    assert is_same_song(old, track(*playing)) is same


@pytest.mark.parametrize("name", [("", "Band"), (None, "Band"), ("Song", None)])
def test_a_track_without_a_name_is_no_song(name: tuple[str | None, str | None]) -> None:
    assert not is_same_song(moment("Song", "Band"), track(*name))
    assert not is_same_song(moment("Song", "", None), track(*name))
