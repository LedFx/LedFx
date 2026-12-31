"""The Music Assistant integration: what plays on its speakers is what plays now
(#3185)."""

import asyncio
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from pydantic import JsonValue

from ledfx.errors import Conflict, Invalid
from ledfx.integrations import IntegrationManager, Status
from ledfx.integrations.music_assistant import MusicAssistant
from ledfx.nowplaying.models import TrackMetadata
from ledfx.nowplaying.service import NowPlayingService
from ledfx.trouble import TroubleCode
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_music_assistant import (
    BLUE_COVER,
    INFO,
    RED_COVER,
    TOKEN,
    FakeMusicAssistant,
    media,
    no_cover_is_fetched,
    player,
)
from tests.test_utilities.ports import port_of_its_own
from tests.test_utilities.sentences import key_of, refused_with
from tests.test_utilities.waiting import until

STORED: dict[str, object] = {
    "integrations": [
        {"id": "music", "type": "music_assistant", "config": {"name": "Music"}}
    ]
}


@pytest.fixture
async def core(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[MagicMock]:
    monkeypatch.setattr("ledfx.integrations.music_assistant.RETRY_AFTER", 0.05)
    monkeypatch.setattr(
        "ledfx.nowplaying.providers.music_assistant.PAUSE_COUNTS_AFTER_S", 0.05
    )
    core = fake_ledfx(STORED)
    core.loop = asyncio.get_running_loop()
    core.config_dir = str(tmp_path)
    core.now_playing = NowPlayingService(core)
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)
    yield core
    await core.integrations.close_all_connections()
    await no_cover_is_fetched()


async def switched_on(
    core: MagicMock, port: int, **settings: JsonValue
) -> MusicAssistant:
    config = {"name": "Music", "ip_address": "127.0.0.1", "port": port}
    await core.integrations.update("music", {**config, "token": TOKEN, **settings})
    await core.integrations.set_active("music", True)
    return core.integrations.get_of_type("music", MusicAssistant)


def shown(core: MagicMock) -> TrackMetadata | None:
    return core.now_playing.get_current().metadata


def title(core: MagicMock) -> str | None:
    track = shown(core)
    return None if track is None else track.title


def cover_width(core: MagicMock) -> int | None:
    artwork = core.now_playing.get_current().artwork
    return None if artwork is None else artwork.width


def warnings_in(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.levelno >= logging.WARNING]


async def test_a_song_on_a_speaker_is_what_plays_now(core: MagicMock) -> None:
    async with FakeMusicAssistant(
        player("Kitchen", "playing", media("Red Song", at=30, seconds_ago=10)),
        player("Lounge", "idle"),
    ) as server:
        integration = await switched_on(core, server.port)
        await until(lambda: cover_width(core) == 8)

        assert integration.status == Status.CONNECTED
        track = shown(core)
    assert track is not None
    assert (track.title, track.artist, track.album) == (
        "Red Song",
        "First Artist",
        "Red Album",
    )
    assert (track.duration, track.playing) == (200, True)
    assert track.position == pytest.approx(40, abs=2)


async def test_the_address_may_have_capitals(core: MagicMock) -> None:
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        await switched_on(core, server.port, ip_address="LocalHost")
        await until(lambda: cover_width(core) == 8)


@pytest.mark.parametrize("clock", [-600, 600])
async def test_the_position_is_right_also_when_the_servers_clock_is_not(
    core: MagicMock, clock: float
) -> None:
    song = media(at=30, seconds_ago=60, clock=clock)
    async with FakeMusicAssistant(
        player("Kitchen", "playing", song), clock=clock
    ) as server:
        await switched_on(core, server.port)
        await until(lambda: shown(core) is not None)
        track = shown(core)
    assert track is not None
    assert track.position == pytest.approx(90, abs=2)


async def test_a_pause_a_seek_and_the_next_song_are_followed(core: MagicMock) -> None:
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        await switched_on(core, server.port)
        await until(lambda: cover_width(core) == 8)

        await server.change(
            player("Kitchen", "paused", media(at=60, seconds_ago=30)),
        )
        await until(lambda: (track := shown(core)) is not None and not track.playing)
        track = shown(core)
        assert track is not None
        assert track.position_now() == 60  # it stands still

        await server.change(player("Kitchen", "playing", media(at=120)))
        await until(lambda: (track := shown(core)) is not None and bool(track.playing))
        track = shown(core)
        assert track is not None
        assert track.position == pytest.approx(120, abs=2)

        blue = media("Blue Song", image_url=BLUE_COVER)
        await server.change(player("Kitchen", "playing", blue))
        await until(lambda: title(core) == "Blue Song")
        await until(lambda: cover_width(core) == 9)


async def test_a_song_without_a_cover_is_not_looked_up(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """That would tell MusicBrainz what plays."""
    look_up = MagicMock()
    monkeypatch.setattr(core.now_playing._art_resolver, "on_track_changed", look_up)
    song = media("Bare Song", image_url=None)
    async with FakeMusicAssistant(player("Kitchen", "playing", song)) as server:
        await switched_on(core, server.port)
        await until(lambda: title(core) == "Bare Song")
        core.now_playing.look_for_the_cover()
    look_up.assert_not_called()


async def test_a_song_without_a_cover_shows_none(core: MagicMock) -> None:
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        await switched_on(core, server.port)
        await until(lambda: cover_width(core) == 8)
        bare = media("Bare Song", image_url=None)
        await server.change(player("Kitchen", "playing", bare))
        await until(lambda: title(core) == "Bare Song")
        assert cover_width(core) is None


async def test_a_radio_has_a_title_and_no_end(core: MagicMock) -> None:
    radio = media(
        "News at ten",
        image_url=None,
        artist=None,
        album=None,
        duration=None,
        elapsed_time=None,
        elapsed_time_last_updated=None,
    )
    async with FakeMusicAssistant(player("Kitchen", "playing", radio)) as server:
        await switched_on(core, server.port)
        await until(lambda: title(core) == "News at ten")
        track = shown(core)
    assert track is not None
    assert (track.position, track.duration, track.playing) == (None, None, True)


async def test_the_song_goes_when_the_speaker_stops(core: MagicMock) -> None:
    """Music Assistant goes on telling the song that it played last."""
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        await switched_on(core, server.port)
        await until(lambda: shown(core) is not None)
        await server.change(player("Kitchen", "idle", media(at=80)))
        await until(lambda: shown(core) is None)
        assert cover_width(core) is None


async def test_the_moment_between_two_songs_is_no_stop(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real one says idle for up to two seconds there."""
    monkeypatch.setattr(
        "ledfx.nowplaying.providers.music_assistant.PAUSE_COUNTS_AFTER_S", 3600
    )
    clear = MagicMock()
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        await switched_on(core, server.port)
        await until(lambda: shown(core) is not None)
        monkeypatch.setattr(core.now_playing, "clear", clear)
        await server.change(
            player("Kitchen", "idle", media(at=199)),
            player("Kitchen", "playing", media("Blue Song")),
        )
        await until(lambda: title(core) == "Blue Song")
        clear.assert_not_called()


async def test_it_stays_with_a_speaker_until_that_stops(core: MagicMock) -> None:
    async with FakeMusicAssistant(
        player("Kitchen", "idle", media("Old Song")),
        player("Lounge", "playing", media("Red Song")),
    ) as server:
        await switched_on(core, server.port)
        await until(lambda: title(core) == "Red Song")

        await server.change(player("Kitchen", "playing", media("Blue Song")))
        await server.change(player("Lounge", "playing", media("Green Song")))
        await until(lambda: title(core) == "Green Song")

        await server.change(player("Lounge", "idle", media("Green Song")))
        await until(lambda: title(core) == "Blue Song")


async def test_a_speaker_that_plays_comes_before_a_paused_one(core: MagicMock) -> None:
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        await switched_on(core, server.port)
        await until(lambda: shown(core) is not None)
        await server.change(
            player("Kitchen", "paused", media()),
            player("Lounge", "playing", media("Blue Song")),
        )
        await until(lambda: title(core) == "Blue Song")


async def test_a_short_pause_does_not_lose_the_speaker(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "ledfx.nowplaying.providers.music_assistant.PAUSE_COUNTS_AFTER_S", 3600
    )
    async with FakeMusicAssistant(
        player("Kitchen", "playing", media()),
        player("Lounge", "playing", media("Blue Song")),
    ) as server:
        await switched_on(core, server.port)
        await until(lambda: shown(core) is not None)
        await server.change(player("Kitchen", "paused", media()))
        await until(lambda: (now := shown(core)) is not None and not now.playing)
        assert title(core) == "Red Song"

        await server.change(player("Kitchen", "playing", media()))
        await until(lambda: (now := shown(core)) is not None and now.playing is True)
        assert title(core) == "Red Song"


async def test_a_long_pause_counts_at_once_when_another_speaker_plays(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with FakeMusicAssistant(player("Kitchen", "paused", media())) as server:
        await switched_on(core, server.port)
        await until(lambda: shown(core) is not None)
        await asyncio.sleep(0.2)
        monkeypatch.setattr(
            "ledfx.nowplaying.providers.music_assistant.PAUSE_COUNTS_AFTER_S", 3600
        )
        await server.change(player("Lounge", "playing", media("Blue Song")))
        await until(lambda: title(core) == "Blue Song")


async def test_a_speaker_that_stops_after_a_pause_may_only_be_between_two_songs(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with FakeMusicAssistant(player("Kitchen", "paused", media())) as server:
        await switched_on(core, server.port)
        await until(lambda: shown(core) is not None)
        await asyncio.sleep(0.2)
        monkeypatch.setattr(
            "ledfx.nowplaying.providers.music_assistant.PAUSE_COUNTS_AFTER_S", 3600
        )
        clear = MagicMock()
        monkeypatch.setattr(core.now_playing, "clear", clear)
        await server.change(
            player("Kitchen", "idle", media()),
            player("Kitchen", "playing", media("Blue Song")),
        )
        await until(lambda: title(core) == "Blue Song")
        clear.assert_not_called()


@pytest.mark.parametrize("belongs_to", ["synced_to", "active_group"])
async def test_speakers_that_play_together_count_as_one(
    core: MagicMock, belongs_to: str
) -> None:
    """Those that follow say late, or not at all, what the first one plays."""
    follower = player("Bath", "playing", media("Old Song"), **{belongs_to: "kitchen"})
    async with FakeMusicAssistant(
        follower, player("Kitchen", "playing", media("Red Song"))
    ) as server:
        await switched_on(core, server.port)
        await until(lambda: shown(core) is not None)
        assert title(core) == "Red Song"


async def test_a_speaker_that_music_assistant_hides_only_counts_when_picked(
    core: MagicMock,
) -> None:
    """The player of a browser or an app is one, and those that people hide."""
    async with FakeMusicAssistant(
        player("Browser", "playing", media("Blue Song"), hide_in_ui=True),
        player("Kitchen", "idle", media()),
    ) as server:
        integration = await switched_on(core, server.port)
        await until(lambda: integration.status == Status.CONNECTED)
        assert shown(core) is None
        await server.change(player("Kitchen", "playing", media()))
        await until(lambda: title(core) == "Red Song")

        await switched_on(core, server.port, speaker="browser")
        await until(lambda: title(core) == "Blue Song")


async def test_a_hidden_group_counts_for_the_speakers_in_it(core: MagicMock) -> None:
    async with FakeMusicAssistant(
        player("Kitchen", "playing", media("Old Song"), active_group="house"),
        player("House", "playing", media(), hide_in_ui=True),
    ) as server:
        await switched_on(core, server.port)
        await until(lambda: title(core) == "Red Song")


async def test_people_can_pick_a_speaker(core: MagicMock) -> None:
    async with FakeMusicAssistant(
        player("Kitchen", "playing", media("Red Song")),
        player("Lounge", "idle"),
    ) as server:
        integration = await switched_on(core, server.port, speaker="lounge")
        await until(lambda: integration.status == Status.CONNECTED)
        assert shown(core) is None
        await server.change(player("Lounge", "playing", media("Blue Song")))
        await until(lambda: shown(core) is not None)
        assert title(core) == "Blue Song"

        await server.change(player("Lounge", "idle", media("Blue Song")))
        await until(lambda: shown(core) is None)


async def test_a_picked_speaker_in_a_group_plays_what_the_group_plays(
    core: MagicMock,
) -> None:
    async with FakeMusicAssistant(
        player("Lounge", "playing", media("Old Song"), synced_to="kitchen"),
        player("Kitchen", "playing", media("Red Song")),
        player("Bath", "playing", media("Blue Song")),
    ) as server:
        await switched_on(core, server.port, speaker="lounge")
        await until(lambda: shown(core) is not None)
        assert title(core) == "Red Song"


async def test_a_speaker_that_goes_takes_its_song_along(core: MagicMock) -> None:
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        await switched_on(core, server.port)
        await until(lambda: shown(core) is not None)
        await server.say({"event": "player_removed", "object_id": "kitchen"})
        await until(lambda: shown(core) is None)


async def test_a_cover_that_failed_is_tried_again(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.nowplaying.cover_downloads._WAITS_S", (0.05,))
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        picture = server.pictures.pop("bd81264fa8c869ed")
        await switched_on(core, server.port)
        await until(lambda: len(server.picture_requests) > 1)
        assert cover_width(core) is None
        server.pictures["bd81264fa8c869ed"] = picture
        await until(lambda: cover_width(core) == 8)


@pytest.mark.parametrize("picture", [None, b"broken"])
async def test_a_cover_that_keeps_failing_is_one_line_in_the_log(
    core: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    picture: bytes | None,
) -> None:
    monkeypatch.setattr("ledfx.nowplaying.cover_downloads._WAITS_S", (0.01,))
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        del server.pictures["bd81264fa8c869ed"]
        if picture is not None:
            server.pictures["bd81264fa8c869ed"] = picture
        await switched_on(core, server.port)
        await until(lambda: len(server.picture_requests) > 3)
        assert len(warnings_in(caplog)) == 1


async def test_a_cover_that_fails_does_not_leave_the_last_one(core: MagicMock) -> None:
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        await switched_on(core, server.port)
        await until(lambda: cover_width(core) == 8)
        gone = media("Blue Song", image_url=f"{RED_COVER[:40]}/gone?size=512")
        await server.change(player("Kitchen", "playing", gone))
        await until(lambda: cover_width(core) is None)
        assert title(core) == "Blue Song"


async def test_the_next_song_of_the_album_keeps_the_cover(core: MagicMock) -> None:
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        await switched_on(core, server.port)
        await until(lambda: cover_width(core) == 8)
        await server.change(player("Kitchen", "playing", media("Next Song")))
        await until(lambda: title(core) == "Next Song")
        assert cover_width(core) == 8
        assert len(server.picture_requests) == 1


async def test_a_picture_elsewhere_in_the_network_is_not_fetched(
    core: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    """Only the server itself may be there. A radio's picture comes from the web."""
    async with FakeMusicAssistant() as other, FakeMusicAssistant() as server:
        url = f"http://127.0.0.1:{other.port}/imageproxy/bd81264fa8c869ed"
        server.players = [
            player("Kitchen", "playing", media(image_url=url.replace("proxy", "s")))
        ]
        await switched_on(core, server.port)
        await until(lambda: warnings_in(caplog) != [])
        assert other.picture_requests == []
        assert cover_width(core) is None


async def test_the_token_goes_nowhere_but_into_the_login(
    core: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        integration = await switched_on(core, server.port)
        await until(lambda: cover_width(core) == 8)
        assert server.logins == [TOKEN]
        [request] = server.picture_requests
        assert TOKEN not in f"{request.headers} {request.url}"
    await until(lambda: integration.trouble is not None)
    assert TOKEN not in caplog.text
    assert TOKEN not in str(integration.trouble)


async def test_a_pasted_token_may_have_spaces_around_it(core: MagicMock) -> None:
    async with FakeMusicAssistant() as server:
        integration = await switched_on(core, server.port, token=f" {TOKEN}\n")
        await until(lambda: integration.status == Status.CONNECTED)
        assert server.logins == [TOKEN]


async def test_a_wrong_token_is_tried_once(core: MagicMock) -> None:
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        integration = await switched_on(core, server.port, token="wrong")
        await until(lambda: integration.status == Status.DISCONNECTED)
        await asyncio.sleep(0.2)
        assert server.logins == ["wrong"]
    trouble = integration.trouble
    assert trouble is not None
    assert trouble.code == TroubleCode.WRONG_LOGIN
    assert key_of(trouble.told) == "music_assistant_token_not_accepted"
    assert shown(core) is None


async def test_a_server_that_goes_away_and_comes_back(core: MagicMock) -> None:
    port = port_of_its_own()
    integration = await switched_on(core, port)
    await until(lambda: integration.trouble is not None)
    assert integration.trouble is not None
    assert key_of(integration.trouble.told) == "address_not_answering"
    assert "127.0.0.1" in integration.trouble.reason

    song = player("Kitchen", "playing", media())
    async with FakeMusicAssistant(song, port=port):
        await until(lambda: shown(core) is not None)
        assert integration.trouble is None
    await until(lambda: shown(core) is None)
    assert integration.status == Status.CONNECTING
    assert integration.trouble is not None

    async with FakeMusicAssistant(song, port=port):
        await until(lambda: shown(core) is not None)
        assert integration.status == Status.CONNECTED


@pytest.mark.parametrize(
    ("info", "code", "key"),
    [
        (
            {**INFO, "schema_version": 26},
            TroubleCode.TOO_OLD,
            "music_assistant_too_old",
        ),
        (
            {"name": "a printer"},
            TroubleCode.NOT_THIS_SERVICE,
            "music_assistant_not_recognised",
        ),
    ],
)
async def test_it_says_what_is_wrong_with_the_server(
    core: MagicMock, info: JsonValue, code: TroubleCode, key: str
) -> None:
    async with FakeMusicAssistant(info=info) as server:
        integration = await switched_on(core, server.port)
        await until(lambda: integration.trouble is not None)
        assert integration.trouble is not None
        assert integration.trouble.code == code
        assert key_of(integration.trouble.told) == key
        assert server.logins == []


async def test_the_token_goes_to_no_other_server(core: MagicMock) -> None:
    async with (
        FakeMusicAssistant() as other,
        FakeMusicAssistant(sends_to=f"http://127.0.0.1:{other.port}/ws") as server,
    ):
        integration = await switched_on(core, server.port)
        await until(lambda: integration.trouble is not None)
        assert integration.trouble is not None
        assert integration.trouble.code == TroubleCode.NOT_THIS_SERVICE
        assert other.logins == []


async def test_a_server_that_does_not_answer_is_a_trouble(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.integrations.music_assistant.ANSWER_TIMEOUT", 0.2)
    async with FakeMusicAssistant(answers=False) as server:
        integration = await switched_on(core, server.port)
        await until(lambda: integration.trouble is not None)
        assert integration.trouble is not None
        assert integration.trouble.code == TroubleCode.NO_ANSWER


async def test_the_time_for_the_login_does_not_end_the_connection(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.integrations.music_assistant.ANSWER_TIMEOUT", 0.2)
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        integration = await switched_on(core, server.port)
        await until(lambda: shown(core) is not None)
        await asyncio.sleep(0.4)
        assert integration.trouble is None
        assert len(server.logins) == 1


async def test_off_and_on_again_at_once_leaves_it_on(core: MagicMock) -> None:
    """A double click on the switch: it is on before the connection has closed."""
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        integration = await switched_on(core, server.port)
        await until(lambda: shown(core) is not None)
        await asyncio.gather(
            core.integrations.set_active("music", False),
            core.integrations.set_active("music", True),
        )
        await until(lambda: len(server.logins) == 2 and shown(core) is not None)
        (stored,) = core.config.integrations
        assert stored.active
        assert integration.status == Status.CONNECTED


@pytest.mark.parametrize(
    "image_url",
    ["http://[bad", "http://a:b/x.png", "/imageproxy/1", ""],
)
async def test_an_address_that_is_none_is_no_cover(
    core: MagicMock, image_url: str
) -> None:
    """Speakers and radio stations tell Music Assistant what they like."""
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        integration = await switched_on(core, server.port)
        await until(lambda: cover_width(core) == 8)
        odd = media("Odd Song", image_url=image_url)
        await server.change(player("Kitchen", "playing", odd))
        await until(lambda: title(core) == "Odd Song" and cover_width(core) is None)

        await server.change(player("Kitchen", "playing", media()))
        await until(lambda: cover_width(core) == 8)
        assert integration.status == Status.CONNECTED


async def test_a_message_that_it_can_not_read_is_left_out(core: MagicMock) -> None:
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        integration = await switched_on(core, server.port)
        await until(lambda: shown(core) is not None)
        await server.say(
            ["nothing"],
            {"event": "player_updated", "object_id": "kitchen", "data": None},
            {"event": "tasks_updated", "object_id": None, "data": []},
        )
        await server.change(player("Kitchen", "playing", media("Blue Song")))
        await until(lambda: title(core) == "Blue Song")
        assert integration.status == Status.CONNECTED


async def test_switched_off_it_lets_the_song_go(core: MagicMock) -> None:
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        integration = await switched_on(core, server.port)
        await until(lambda: shown(core) is not None)
        await core.integrations.set_active("music", False)
        await until(lambda: integration.status == Status.DISCONNECTED)
        assert shown(core) is None


async def test_its_cover_comes_once_its_song_shows(core: MagicMock) -> None:
    """LedFx's own player in Music Assistant ends, and another speaker plays on."""
    core.now_playing.set_metadata(
        "sendspin", TrackMetadata(source_id="sendspin", title="Here", playing=True)
    )
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        integration = await switched_on(core, server.port)
        await until(lambda: integration.status == Status.CONNECTED)
        core.now_playing.clear("sendspin")
        await until(lambda: cover_width(core) == 8)


async def test_its_song_shows_while_ledfx_itself_is_paused(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx is one of the players of Music Assistant too."""
    monkeypatch.setattr("ledfx.nowplaying.service.PAUSE_COUNTS_AFTER_S", 0.05)
    core.now_playing.set_metadata(
        "sendspin", TrackMetadata(source_id="sendspin", title="Here", playing=False)
    )
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        await switched_on(core, server.port)
        await until(lambda: title(core) == "Red Song")
        await until(lambda: cover_width(core) == 8)


async def test_a_server_without_tls_says_so(core: MagicMock) -> None:
    async with FakeMusicAssistant() as server:
        integration = await switched_on(core, server.port, tls=True)
        await until(lambda: integration.trouble is not None)
    assert integration.trouble is not None
    assert integration.trouble.code == TroubleCode.SETTINGS
    assert key_of(integration.trouble.told) == "music_assistant_tls_not_accepted"


async def test_people_can_pause_and_skip(core: MagicMock) -> None:
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        await switched_on(core, server.port)
        await until(lambda: shown(core) is not None)
        track = shown(core)
        assert track is not None
        assert set(track.controls) == {"pause", "next", "previous"}
        await core.now_playing.control("next")
        await core.now_playing.control("pause")

        await server.change(player("Kitchen", "paused", media()))
        await until(lambda: "play" in getattr(shown(core), "controls", ()))
        with pytest.raises(Conflict):
            await core.now_playing.control("pause")
        await core.now_playing.control("play")
        await until(lambda: len(server.commands) == 3)
        assert server.commands == [
            [f"players/cmd/{command}", {"player_id": "kitchen"}]
            for command in ("next", "pause", "play")
        ]


async def test_there_are_no_buttons_for_what_a_speaker_can_not_do(
    core: MagicMock,
) -> None:
    """Such as sound that comes in through a cable."""
    cable: JsonValue = {"id": "line-in", "name": "Line-in", "can_play_pause": False}
    async with FakeMusicAssistant(
        player(
            "Kitchen",
            "playing",
            media(),
            active_source="line-in",
            source_list=[cable],
        )
    ) as server:
        await switched_on(core, server.port)
        await until(lambda: shown(core) is not None)
        track = shown(core)
        assert track is not None
        assert track.controls == {}


async def test_without_a_token_it_does_not_connect(core: MagicMock) -> None:
    config: dict[str, object] = {"name": "Mine", "token": ""}
    with refused_with(Invalid, "music_assistant_token_missing"):
        core.integrations.add("music_assistant", config)
    async with FakeMusicAssistant() as server:
        integration = await switched_on(core, server.port, token="")
        await until(lambda: integration.trouble is not None)
        assert integration.status == Status.DISCONNECTED


async def test_a_song_on_sendspin_counts_first(core: MagicMock) -> None:
    core.now_playing.set_metadata(
        "sendspin", TrackMetadata(source_id="sendspin", title="Here", playing=True)
    )
    async with FakeMusicAssistant(player("Kitchen", "playing", media())) as server:
        integration = await switched_on(core, server.port)
        await until(lambda: integration.status == Status.CONNECTED)
        waiting = core.now_playing.state_of
        await until(lambda: waiting("music_assistant").artwork is not None)
        assert (title(core), cover_width(core)) == ("Here", None)

        core.now_playing.clear("sendspin")
        assert (title(core), cover_width(core)) == ("Red Song", 8)
        assert len(server.picture_requests) == 1
