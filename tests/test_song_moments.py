"""Scenes start at their moment of the song that plays (ledfx/song_moments.py)."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from unittest.mock import MagicMock

import pytest

from ledfx.events import (
    Event,
    Resource,
    ResourceChangedEvent,
    SceneActivatedEvent,
)
from ledfx.integrations import IntegrationManager
from ledfx.integrations.spotify import Spotify
from ledfx.nowplaying.models import TrackMetadata
from ledfx.nowplaying.service import NowPlayingService
from ledfx.scenes import SceneManager
from ledfx.song_moments import SongMoments
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.song_moments import with_song_moments
from tests.test_utilities.virtuals_core import deliver_events, enter_safe_mode

SONG = "2JRo0gjbX4GrCqBYdRohoo"
CONFIG: dict[str, object] = {
    "scenes": {
        "scn_verse00000": {"name": "Verse", "virtuals": {}},
        "scn_ch0rus0000": {"name": "Chorus", "virtuals": {}},
    },
    "integrations": [
        {
            "id": "int_mvs1c00000",
            "type": "spotify",
            "active": True,
            "config": {"name": "Music"},
            "data": {
                "scn_verse00000": {
                    f"{SONG}-10000.5": [SONG, "Our Song - First Singer", 10000.5],
                    f"{SONG}-x": [SONG, "Our Song - First Singer", "x"],
                },
                "scn_ch0rus0000": {
                    f"{SONG}-20000": [SONG, "Our Song - First Singer", 20000]
                },
                "scn_g0ne000000": {
                    f"{SONG}-15000": [SONG, "Our Song - First Singer", 15000]
                },
            },
        }
    ],
}


@dataclass
class Timer:
    at: float
    call: Callable[[], None]
    cancelled: bool = False

    def cancel(self) -> None:
        self.cancelled = True


@dataclass
class Clock:
    """The loop's timers and the clock that songs go by, moved by the test."""

    now: float = 1000.0
    timers: list[Timer] = field(default_factory=list)

    def call_later(
        self, delay: float, call: Callable[..., None], *args: object
    ) -> Timer:
        timer = Timer(self.now + delay, lambda: call(*args))
        self.timers.append(timer)
        return timer

    async def go_on(self, seconds: float) -> None:
        await asyncio.sleep(0)  # the listeners of what the test did
        until = self.now + seconds
        while due := [t for t in self.timers if not t.cancelled and t.at <= until]:
            timer = min(due, key=lambda t: t.at)
            self.timers.remove(timer)
            self.now = timer.at
            timer.call()
            await asyncio.sleep(0)  # the listeners of its events
        self.now = until


@dataclass
class Player:
    ledfx: MagicMock
    clock: Clock
    started: list[str]

    async def tells(
        self,
        position: float | None,
        playing: bool | None = True,
        title: str = "Our Song",
        artist: str = "First Singer",
        track_id: str | None = f"/com/spotify/track/{SONG}",
    ) -> None:
        self.ledfx.now_playing.set_metadata(
            "sendspin",
            TrackMetadata(
                "sendspin",
                title=title,
                artist=artist,
                track_id=track_id,
                position=position,
                duration=200.0,
                playing=playing,
            ),
        )
        await asyncio.sleep(0)


@pytest.fixture
async def player(monkeypatch: pytest.MonkeyPatch) -> Player:
    clock = Clock()
    monkeypatch.setattr("ledfx.nowplaying.models.monotonic", lambda: clock.now)
    core = fake_ledfx(with_song_moments(CONFIG))
    deliver_events(core)
    monkeypatch.setattr(core.loop, "call_later", clock.call_later)
    core.scenes = SceneManager(core)
    core.integrations = IntegrationManager(core)
    core.now_playing = NowPlayingService(core)
    core.song_moments = SongMoments(core)
    core.integrations.create_from_config(core.config.integrations)
    started: list[str] = []

    def note(event: SceneActivatedEvent) -> None:
        started.append(core.scenes.get(event.scene_id).name)

    core.events.add_listener(note, Event.SCENE_ACTIVATED)
    return Player(core, clock, started)


def spotify_of(player: Player) -> Spotify:
    return player.ledfx.integrations.get_of_type("int_mvs1c00000", Spotify)


async def test_each_scene_starts_once_at_its_moment(player: Player) -> None:
    await player.tells(5.0)
    await player.clock.go_on(5.0)
    assert player.started == []
    await player.clock.go_on(0.001)
    assert player.started == ["Verse"]
    await player.clock.go_on(180.0)
    assert player.started == ["Verse", "Chorus"]


async def test_a_pause_holds_the_scene_back(player: Player) -> None:
    await player.tells(5.0)
    await player.clock.go_on(3.0)
    await player.tells(8.0, playing=False)
    await player.clock.go_on(60.0)
    assert player.started == []
    await player.tells(8.0)
    await player.clock.go_on(2.1)
    assert player.started == ["Verse"]


async def test_a_jump_past_a_moment_does_not_start_its_scene(player: Player) -> None:
    await player.tells(5.0)
    await player.tells(12.0)
    await player.clock.go_on(5.0)
    assert player.started == []


async def test_after_a_jump_back_the_scene_starts_again(player: Player) -> None:
    await player.tells(9.0)
    await player.clock.go_on(5.0)
    await player.tells(9.0)
    await player.clock.go_on(5.0)
    assert player.started == ["Verse", "Verse"]


async def test_a_song_that_loads_slowly_starts_its_scene_when_it_gets_there(
    player: Player,
) -> None:
    """A correction of less than 2 s comes without a notice."""
    await player.tells(5.0)
    await player.clock.go_on(1.6)
    await player.tells(5.0)
    await player.clock.go_on(4.9)
    assert player.started == []
    await player.clock.go_on(0.2)
    assert player.started == ["Verse"]


async def test_the_same_song_again_starts_its_scenes_again(player: Player) -> None:
    await player.tells(9.0)
    await player.clock.go_on(190.0)
    await player.tells(0.0)
    await player.clock.go_on(190.0)
    assert player.started == ["Verse", "Chorus"] * 2


async def test_a_moment_at_the_very_start_is_not_missed(player: Player) -> None:
    """A player tells of a new song a little after it began."""
    spotify_of(player).create_trigger("scn_ch0rus0000", SONG, "Our Song", 0)
    await player.tells(0.4)
    await player.clock.go_on(1.0)
    assert player.started == ["Chorus"]


async def test_a_scene_at_the_start_starts_once_though_the_player_tells_more(
    player: Player,
) -> None:
    spotify_of(player).create_trigger("scn_ch0rus0000", SONG, "Our Song", 0)
    await player.tells(0.0)
    await player.clock.go_on(0.5)
    player.ledfx.events.fire_event(ResourceChangedEvent(Resource.NOW_PLAYING, None))
    await player.clock.go_on(0.5)
    await player.tells(1.0, playing=False)
    await player.tells(1.0)
    await player.clock.go_on(5.0)
    assert player.started == ["Chorus"]


async def test_a_pause_that_sets_the_position_back_does_not_start_a_scene_again(
    player: Player,
) -> None:
    """As Soloist and Music Assistant do, by up to a second."""
    await player.tells(9.0)
    await player.clock.go_on(1.5)
    await player.tells(9.6, playing=False)
    await player.clock.go_on(60.0)
    await player.tells(9.6)
    await player.clock.go_on(5.0)
    assert player.started == ["Verse"]


async def test_a_new_moment_counts_in_the_song_that_plays(player: Player) -> None:
    await player.tells(1.0)
    spotify_of(player).create_trigger("scn_ch0rus0000", SONG, "Our Song", 4000)
    await player.clock.go_on(5.0)
    assert player.started == ["Chorus"]


async def test_a_new_moment_that_the_song_is_long_past_does_not_start(
    player: Player,
) -> None:
    await player.tells(1.0)
    await player.clock.go_on(7.0)
    spotify_of(player).create_trigger("scn_ch0rus0000", SONG, "Our Song", 4000)
    await player.clock.go_on(1.0)
    assert player.started == []


@pytest.mark.parametrize(
    ("title", "artist", "track_id", "started"),
    [
        ("Our Song", "First Singer", None, ["Verse"]),
        ("our song", "First Singer, Second Singer", "library://track/7", ["Verse"]),
        ("Our Song", "Second Singer", None, []),
        ("Another Song", "First Singer", None, []),
        ("Our Song", "First Singer", "spotify:track:0therS0ng", []),
        ("In Spotify", "Any", f"spotify:track:{SONG}", ["Verse"]),
    ],
)
async def test_a_song_is_known_by_spotifys_id_or_else_by_title_and_artist(
    player: Player, title: str, artist: str, track_id: str | None, started: list[str]
) -> None:
    await player.tells(9.0, title=title, artist=artist, track_id=track_id)
    await player.clock.go_on(5.0)
    assert player.started == started


@pytest.mark.parametrize("playing", [None, False])
async def test_nothing_starts_while_no_song_is_known_to_play(
    player: Player, playing: bool | None
) -> None:
    await player.tells(9.0, playing=playing)
    await player.clock.go_on(5.0)
    assert player.started == []


async def test_nothing_starts_once_the_player_is_gone(player: Player) -> None:
    await player.tells(9.0)
    player.ledfx.now_playing.clear("sendspin")
    await player.clock.go_on(5.0)
    assert player.started == []


async def test_a_scene_starts_with_the_integration_off(player: Player) -> None:
    """The moments are LedFx's own: another player can play the song."""
    await player.ledfx.integrations.set_active("int_mvs1c00000", False)
    await player.tells(9.0, track_id=None)
    await player.clock.go_on(5.0)
    assert player.started == ["Verse"]


async def test_nothing_starts_without_a_spotify_integration(player: Player) -> None:
    """Nobody can see or remove the moments then."""
    player.ledfx.config.integrations.clear()
    await player.tells(9.0)
    await player.clock.go_on(5.0)
    assert player.started == []


async def test_nothing_starts_once_the_last_spotify_integration_is_removed(
    player: Player,
) -> None:
    """Nobody could see or remove its moments then."""
    integrations = player.ledfx.integrations
    second = integrations.add("spotify", {"name": "Second"})
    await integrations.remove("int_mvs1c00000")
    assert len(player.ledfx.config.song_moments) == 3
    await integrations.remove(second.id)
    assert player.ledfx.config.song_moments == []
    await player.tells(9.0)
    await player.clock.go_on(5.0)
    assert player.started == []


async def test_nothing_starts_in_safe_mode(player: Player) -> None:
    await player.tells(9.0)
    enter_safe_mode(player.ledfx)
    await player.clock.go_on(5.0)
    assert player.started == []
