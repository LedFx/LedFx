"""{title}, {artist} and {album} in the text of a Texter are those of the song that
plays."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import EffectPart
from ledfx.effects.audio import AudioInputSource
from ledfx.effects.blender import Blender
from ledfx.effects.texter2d import TEXT_EFFECT_MAPPING, Texter2d
from ledfx.effects.utils.song_text import Song, names_the_song, with_song
from ledfx.nowplaying import service as service_module
from ledfx.nowplaying.models import TrackMetadata
from ledfx.nowplaying.normalise import LONGEST_NAME
from ledfx.nowplaying.service import NowPlayingService
from tests.test_utilities.virtuals_core import cfg, running_core

MATRIX = VirtualId("matrix")
SONG = Song(title="Lush Life", artist="Zara Larsson", album="So Good")


# ---- the rule


@pytest.mark.parametrize(
    ("text", "song", "expected"),
    [
        ("{artist} - {title}", SONG, "Zara Larsson - Lush Life"),
        ("Now: {title}!", SONG, "Now: Lush Life!"),
        ("{title}{title}", SONG, "Lush LifeLush Life"),
        # What only joined two of them goes with the missing one.
        ("{artist} - {title}", Song(title="T"), "T"),
        ("{artist} - {title}", Song(artist="A"), "A"),
        ("{artist} - {title} | {album}", Song(artist="A", album="B"), "A | B"),
        ("{artist} - {title} | {album}", Song(title="T", album="B"), "T | B"),
        ("{artist} \u00b7 {title}: {album}", Song(title="T"), "T"),
        ("{artist} - {title}", Song(), ""),
        # So do brackets with no name in them, and the blank before them.
        (
            "{artist} \u2013 {title} ({album})",
            SONG,
            "Zara Larsson \u2013 Lush Life (So Good)",
        ),
        (
            "{artist} \u2013 {title} ({album})",
            Song(title="T", artist="A"),
            "A \u2013 T",
        ),
        ("{artist} \u2013 {title} ({album})", Song(title="T"), "T"),
        ("{artist} \u2013 {title} ({album})", Song(), ""),
        ("[{album}]", Song(title="T"), ""),
        ("[{album}]", Song(album="B"), "[B]"),
        ("{title} ({artist}, {album})", Song(title="T", artist="A"), "T (A)"),
        ("{title} ({artist}, {album})", Song(title="T", album="B"), "T (B)"),
        ("{title} ({artist}, {album})", Song(title="T"), "T"),
        ("{title} ( {album} - ) | {artist}", Song(title="T", artist="A"), "T | A"),
        ("({album}) {title}", Song(title="T"), " T"),
        ("{title} ({album})", Song(title="T ()", album="()"), "T () (())"),
        ("{title} ({album})", Song(title="T ()"), "T ()"),
        ("(live) {title}", Song(title="T"), "(live) T"),
        ("{title} (live)", Song(), " (live)"),
        ("{title} (by {artist})", Song(title="T"), "T (by )"),
        ("{title} () [ - ]", Song(title="T"), "T () [ - ]"),
        ("{title} ({album}]", Song(title="T"), "T (]"),
        # What somebody wrote stays.
        ("Now: {title}", Song(), "Now: "),
        ("{title} by {artist}", Song(title="T"), "T by "),
        ("- {title} -", Song(), "-  -"),
        # Only the three are filled, and plainly.
        ("{x} {} { } {title:>10} {title!r} {title.x} {0}", SONG, None),
        ("{{x}} {Title} {title", SONG, None),
        ("{{title}}", SONG, "{Lush Life}"),
        # What a song's own name has in braces is not filled again.
        ("{title} - {artist}", Song(title="{artist}", artist="A"), "{artist} - A"),
        ("{title}", Song(title=r"\1 \g<0> {title} %s"), r"\1 \g<0> {title} %s"),
    ],
)
def test_a_text_with_the_song(text: str, song: Song, expected: str | None) -> None:
    assert with_song(text, song) == (text if expected is None else expected)


def test_which_texts_name_the_song() -> None:
    assert names_the_song("Now: {title}")
    assert not any(map(names_the_song, ("", "title", "{x}", "{title:>10}", "{Title}")))


# ---- on the lights


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(service_module, "monotonic", clock)
    return clock


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch, clock: Clock) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch):
        core.drawing.stop(1)
        monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
        core.now_playing = NowPlayingService(core)
        yield core


def play(
    core: MagicMock,
    title: str | None,
    *,
    artist: str | None = None,
    album: str | None = None,
    position: float | None = None,
    playing: bool | None = None,
) -> None:
    core.now_playing.set_metadata(
        "sendspin",
        TrackMetadata(
            source_id="sendspin",
            title=title,
            artist=artist,
            album=album,
            position=position,
            playing=playing,
        ),
    )


def texter_on(core: MagicMock, text: str, **settings: object) -> Texter2d:
    config = cfg({"text": text, "speed_option_1": 0, **settings})
    texter = core.virtuals.set_effect(MATRIX, "texter2d", config).running_effect
    assert isinstance(texter, Texter2d)
    return texter


def shown(texter: Texter2d) -> str:
    """The words in its next frame."""
    texter._render()
    return " ".join(word.text for word in texter.sentence.wordblocks)


def test_the_text_follows_the_song(core: MagicMock) -> None:
    texter = texter_on(core, "{artist} - {title}")
    assert shown(texter) == ""
    play(core, "One", artist="A")
    assert shown(texter) == "A - One"
    play(core, "Two", artist="B")
    assert shown(texter) == "B - Two"
    assert texter.config.text == "{artist} - {title}"
    assert core.virtuals.get_or_raise(MATRIX).entry.effect.config["text"] == (
        "{artist} - {title}"
    )


def test_the_song_is_tidied_as_the_title_on_the_lights_is(core: MagicMock) -> None:
    texter = texter_on(core, "{artist}/{title}/{album}")
    play(
        core,
        "Mimi Webb - Erase You (Official Music Video)",
        artist="MimiWebbVEVO",
        album="Unknown album",
    )
    assert shown(texter) == "Mimi Webb/Erase You"


def test_words_are_laid_out_again_only_for_another_text(core: MagicMock) -> None:
    texter = texter_on(core, "{title}")
    play(core, "One", album="First")
    shown(texter)
    laid_out = texter.sentence
    play(core, "One", album="Second", position=12.0)
    shown(texter)
    assert texter.sentence is laid_out
    play(core, "Two")
    shown(texter)
    assert texter.sentence is not laid_out


def test_side_scroll_begins_anew_with_another_song(core: MagicMock) -> None:
    texter = texter_on(core, "{title}", speed_option_1=1)
    play(core, "One")
    shown(texter)
    texter.sentence.update(0.3)
    play(core, "Two")
    shown(texter)
    (word,) = texter.sentence.wordblocks
    assert word.pose.x - word.w_width / 2 > 0.9  # off the right edge, or just in


def test_a_song_stays_while_it_is_paused(core: MagicMock, clock: Clock) -> None:
    texter = texter_on(core, "{title}")
    play(core, "One")
    play(core, "One", playing=False)
    clock.now += 600
    assert shown(texter) == "One"


@pytest.mark.parametrize("ends_by", ["clear", "no names"])
def test_nothing_flickers_between_two_songs(
    core: MagicMock, clock: Clock, ends_by: str
) -> None:
    texter = texter_on(core, "Now: {title}")

    def end() -> None:
        if ends_by == "clear":
            core.now_playing.clear("sendspin")
        else:
            play(core, None)

    play(core, "One")
    end()
    clock.now += 2
    assert shown(texter) == "Now: One"
    play(core, "Two")
    assert shown(texter) == "Now: Two"
    end()
    clock.now += 2
    end()  # says so again, which doesn't make it last longer
    clock.now += 2
    assert shown(texter) == "Now:"
    play(core, "Two")
    assert shown(texter) == "Now: Two"


@pytest.mark.parametrize("text_effect", TEXT_EFFECT_MAPPING)
def test_without_a_song_it_is_black_and_comes_back(
    core: MagicMock, caplog: pytest.LogCaptureFixture, text_effect: str
) -> None:
    texter = texter_on(core, "{artist} - {title}", text_effect=text_effect)
    for _ in range(3):
        assert shown(texter) == ""
        assert texter.matrix.getbbox() is None
    play(core, "One")
    assert shown(texter) == "One"
    assert not [record for record in caplog.records if record.levelname != "INFO"]


def test_the_mask_of_a_blender_follows_the_song(core: MagicMock) -> None:
    plain = EffectPart(type="single_color", config={"color": "red"})
    mask = EffectPart(type="texter2d", config={"text": "{title}", "speed_option_1": 0})
    parts = {"mask": mask, "foreground": plain, "background": plain}
    light = core.virtuals.set_effect(MATRIX, "blender", cfg({}), parts=parts)
    blender = light.running_effect
    assert isinstance(blender, Blender)
    texter = blender.parts["mask"]
    assert isinstance(texter, Texter2d)
    for title in ("One", "Two"):
        play(core, title)
        blender._render()
        assert texter.sentence.text == title
    assert light.running_effect is blender
    assert light.entry.effect.parts["mask"].config["text"] == "{title}"


def test_the_name_of_a_new_track_is_shown_as_it_is(
    core: MagicMock, clock: Clock
) -> None:
    """That setting puts the name itself into the text of a Texter."""
    core.now_playing.update_config(
        {"track_text": {"enabled": True, "virtual_ids": [MATRIX], "duration": 0}}
    )
    play(core, "{artist} {x}", artist="A")
    texter = core.virtuals.get_or_raise(MATRIX).running_effect
    assert shown(texter) == "A - {artist} {x}"
    core.now_playing.clear("sendspin")
    clock.now += 10
    assert shown(texter) == "A - {artist} {x}"


def test_a_number_keeps_its_own_text(core: MagicMock) -> None:
    config = cfg({"text": "{title}", "value_source": "Time (HH:MM)"})
    number = core.virtuals.set_effect(MATRIX, "number", config).running_effect
    play(core, "One")
    assert ":" in shown(number)


@pytest.mark.parametrize(
    "title",
    [
        "x" * 5000,
        "word " * 1000,
        "\u05e9\u05dc\u05d5\u05dd " * 1000,
        "\U0001f600" * 5000,
        "one\ntwo\r\nthree\u2028four",
        "\0",
        "\ud800",
    ],
)
def test_long_and_unusual_titles_are_shown(core: MagicMock, title: str) -> None:
    texter = texter_on(core, "{title}")
    play(core, title, artist=title, album=title)
    assert 0 < len(shown(texter)) <= LONGEST_NAME
