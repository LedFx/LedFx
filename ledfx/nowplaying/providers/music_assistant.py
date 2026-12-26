"""What plays on the speakers of a Music Assistant server, by what it tells of them:
/api-docs of every server."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Iterable
from functools import partial
from typing import TYPE_CHECKING, Protocol

from pydantic import BaseModel
from yarl import URL

from ledfx.errors import LedFxError
from ledfx.loop_thread import log_failure_of
from ledfx.nowplaying.album_art.resolver import prepare_off_the_loop
from ledfx.nowplaying.cover_downloads import CoverDownloads
from ledfx.nowplaying.models import PlayerAction, TrackMetadata
from ledfx.nowplaying.service import ARTWORK_DOWNLOAD_SECONDS, PAUSE_COUNTS_AFTER_S
from ledfx.nowplaying.sources import Source, add_source
from ledfx.utils import download_picture

if TYPE_CHECKING:
    from ledfx.assets import AssetWork
    from ledfx.nowplaying.service import NowPlayingService

_LOGGER = logging.getLogger(__name__)

SOURCE_ID = "music_assistant"
add_source(Source(SOURCE_ID, rank=4, brings_covers=True))
# The server's clock is told in whole seconds, and takes a moment to get here.
_CLOCK_ROUNDED_BY_S = 1.5
_PICTURES_OF_THE_SERVER = "/imageproxy"


class _Media(BaseModel):
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    image_url: str | None = None
    duration: float | None = None
    # Where the song was, and when that was by the server's clock. It is told anew
    # after a pause or a seek, not while the song goes on.
    elapsed_time: float | None = None
    elapsed_time_last_updated: float | None = None


class _Source(BaseModel):
    """Where a speaker's sound comes from: Music Assistant's own queue, or a cable."""

    id: str
    can_play_pause: bool = False
    can_next_previous: bool = False


class Player(BaseModel):
    """A speaker, or a group of them."""

    player_id: str
    name: str
    playback_state: str
    available: bool = True
    hide_in_ui: bool = False
    # The speaker or group that it plays along with.
    synced_to: str | None = None
    active_group: str | None = None
    active_source: str | None = None
    source_list: list[_Source] = []
    # Stays after the end of a song.
    current_media: _Media | None = None

    @property
    def is_playing(self) -> bool:
        return self.playback_state == "playing"

    @property
    def is_paused(self) -> bool:
        return self.playback_state == "paused"

    @property
    def actions(self) -> list[PlayerAction]:
        """What it can do now."""
        actions: list[PlayerAction] = []
        for source in self.source_list:
            if source.id == self.active_source:
                if source.can_play_pause:
                    actions.append("pause" if self.is_playing else "play")
                if source.can_next_previous:
                    actions += ["next", "previous"]
        return actions


class LedFxNowPlaying(Protocol):
    @property
    def now_playing(self) -> "NowPlayingService": ...

    @property
    def asset_work(self) -> "AssetWork": ...


class MusicAssistantProvider:
    """Tells the now-playing service what one of the speakers plays: the one that the
    user picked, or else one that plays, until it stops. Loop only."""

    def __init__(
        self,
        ledfx: LedFxNowPlaying,
        server: URL,
        picked: str,
        control: Callable[[PlayerAction, str], Awaitable[None]],
    ) -> None:
        """picked is the id of a speaker, or empty for whichever plays. control has the
        speaker with this id do something."""
        self._ledfx = ledfx
        self._control = control
        self._server = server
        self._picked = picked
        self._players: dict[str, Player] = {}
        self._followed: str | None = None
        # Who of them is paused, or stopped, and whether for so long that it counts. A
        # song that loads is paused for a moment, and a speaker is idle for up to two
        # seconds between two songs.
        self._quiet: tuple[str, str] | None = None
        self._is_quiet_for_long = False
        self._quiet_timer: asyncio.TimerHandle | None = None
        self._is_shown = False
        # What the server's clock has more than monotonic(). LedFx's own can be set
        # while it runs.
        self._server_clock_ahead = 0.0
        self._downloads = CoverDownloads()
        self._cover_url: str | None = None
        self._getting_cover: asyncio.Task[None] | None = None

    def connected(self, server_time: float) -> None:
        """server_time is its clock now, in whole seconds."""
        now = time.time()
        if now - _CLOCK_ROUNDED_BY_S < server_time < now:
            server_time = now  # both clocks are right
        self._server_clock_ahead = server_time - time.monotonic()
        self._downloads.forget_failures()

    def hear_all(self, players: Iterable[Player]) -> None:
        self._players = {player.player_id: player for player in players}
        self._show_what_plays()

    def hear(self, player: Player) -> None:
        media = player.current_media
        if media is not None and media.elapsed_time_last_updated is not None:
            # Told after that moment, so the clock is there at least.
            ahead = media.elapsed_time_last_updated - time.monotonic()
            self._server_clock_ahead = max(self._server_clock_ahead, ahead)
        self._players[player.player_id] = player
        self._show_what_plays()

    def forget(self, player_id: str) -> None:
        self._players.pop(player_id, None)
        self._show_what_plays()

    @property
    def players(self) -> list[Player]:
        return list(self._players.values())

    def clear(self) -> None:
        """The connection ended."""
        self._players = {}
        self._show_what_plays()

    def _bring_cover(self) -> None:
        service = self._ledfx.now_playing
        player = self._players.get(self._followed or "")
        media = None if player is None else player.current_media
        url = None if media is None else self._address_of(media.image_url)
        if url is None:
            self._stop_getting_cover()
            service.clear_artwork(SOURCE_ID)
            return
        has_it = service.state_of(SOURCE_ID).artwork is not None
        if url == self._cover_url and (has_it or self._getting_cover is not None):
            return
        self._stop_getting_cover()
        self._cover_url = url
        self._getting_cover = asyncio.create_task(self._get_cover(url))
        log_failure_of(self._getting_cover)

    def _show_what_plays(self) -> None:
        candidates = self._candidates()
        followed = candidates.get(self._followed or "")
        self._time_quiet(followed)
        player = followed
        if followed is None or followed.is_playing or self._is_quiet_for_long:
            player = _first_choice(followed, candidates.values())
            self._time_quiet(player)
        elif not followed.is_paused:
            return  # what it showed last stays
        self._followed = None if player is None else player.player_id
        track = None if player is None else self._track_of(player)
        if track is not None:
            self._is_shown = True
            self._ledfx.now_playing.set_metadata(SOURCE_ID, track)
        elif self._is_shown:
            self._is_shown = False
            self._ledfx.now_playing.clear(SOURCE_ID)
        self._bring_cover()

    def _time_quiet(self, player: Player | None) -> None:
        quiet = None
        if player is not None and not player.is_playing:
            quiet = (player.player_id, player.playback_state)
        if quiet == self._quiet:
            return
        self._quiet = quiet
        self._is_quiet_for_long = False
        if self._quiet_timer is not None:
            self._quiet_timer.cancel()
            self._quiet_timer = None
        if quiet is not None:
            self._quiet_timer = asyncio.get_running_loop().call_later(
                PAUSE_COUNTS_AFTER_S, self._quiet_counts
            )

    def _quiet_counts(self) -> None:
        self._is_quiet_for_long = True
        self._show_what_plays()

    def _candidates(self) -> dict[str, Player]:
        """Those that LedFx may follow, by their ids. Speakers that play together count
        as one: only the first of them surely tells the right song."""
        that_count = {
            self._first_of(player).player_id
            for player in self._players.values()
            if (
                player.player_id == self._picked
                if self._picked
                else not player.hide_in_ui  # that of a browser or an app is hidden
            )
        }
        return {
            player.player_id: player
            for player in self._players.values()
            if self._first_of(player) is player
            and player.current_media is not None
            and player.current_media.title
            and player.player_id in that_count
        }

    def _first_of(self, player: Player) -> Player:
        """The one that player plays along with, or itself."""
        first = player.synced_to or player.active_group or player.player_id
        return self._players.get(first, player)

    def _track_of(self, player: Player) -> TrackMetadata | None:
        media = player.current_media
        if media is None:
            return None
        return TrackMetadata(
            source_id=SOURCE_ID,
            title=media.title,
            artist=media.artist,
            album=media.album,
            position=self._position_in(media, player.is_playing),
            duration=media.duration or None,
            playing=player.is_playing,
            controls={
                action: partial(self._control, action, player.player_id)
                for action in player.actions
            },
        )

    def _position_in(self, media: _Media, is_playing: bool) -> float | None:
        if media.elapsed_time is None:
            return None
        if not is_playing or media.elapsed_time_last_updated is None:
            return media.elapsed_time
        server_time = time.monotonic() + self._server_clock_ahead
        since = max(0, server_time - media.elapsed_time_last_updated)
        return media.elapsed_time + since

    def _address_of(self, image_url: str | None) -> str | None:
        """The server names itself as it sees itself, where LedFx may not reach it. So
        its own pictures come from the address that the user entered. What a speaker or
        a radio station tells it goes through as it is, and can be no address."""
        try:
            url = URL(image_url or "")
        except ValueError:
            return None
        if not url.absolute:
            return None
        if f"{url.path}/".startswith(f"{_PICTURES_OF_THE_SERVER}/"):
            url = self._server.join(url.relative())
        return str(url)

    async def _get_cover(self, url: str) -> None:
        """Try until it is there. Another song cancels this."""
        service = self._ledfx.now_playing
        try:
            while (cover := await self._downloads.get(url, self._download)) is None:
                service.clear_artwork(SOURCE_ID)  # it is the last song's
                await asyncio.sleep(self._downloads.seconds_to_wait(url))
            self._downloads.worked(url)
            prepared = await prepare_off_the_loop(
                service, self._ledfx.asset_work, SOURCE_ID, *cover
            )
            if prepared is not None:
                service.publish_artwork(prepared)
        finally:
            if self._getting_cover is asyncio.current_task():
                self._getting_cover = None

    def _download(self, url: str) -> tuple[bytes, str] | tuple[None, None]:
        """Only the server itself may be in the user's network. Any thread."""
        host, port = self._server.host, self._server.port
        own_server = None if host is None or port is None else (host, port)
        try:
            picture = download_picture(
                url, timeout=ARTWORK_DOWNLOAD_SECONDS, own_server=own_server
            )
        except LedFxError as error:
            _LOGGER.warning("No cover: %s", error.detail)
            return None, None
        return picture.data, picture.content_type

    def _stop_getting_cover(self) -> None:
        self._cover_url = None
        if self._getting_cover is not None:
            self._getting_cover.cancel()
            self._getting_cover = None


def _first_choice(followed: Player | None, players: Iterable[Player]) -> Player | None:
    """One that plays before one that is paused, and else the one followed so far."""
    in_order = [*([] if followed is None else [followed]), *players]
    playing = [player for player in in_order if player.is_playing]
    paused = [player for player in in_order if player.is_paused]
    return next(iter(playing + paused), None)
