"""The v2 playlist player: start a playlist, and control the one that plays."""

import asyncio
from typing import TYPE_CHECKING

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import PlaylistIdParam
from ledfx.api.v2.models.playlist_player import (
    PlaylistPlayer,
    PlaylistPlayerUpdate,
    PlaylistStart,
)
from ledfx.errors import Conflict
from ledfx.messages import Message

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

router = Router(tag="playlists")

_AS_STORED = PlaylistStart()


def _shown(ledfx: "LedFxCore") -> PlaylistPlayer:
    return PlaylistPlayer.of(ledfx.playlists.player())


async def _shown_once_it_begins(ledfx: "LedFxCore") -> PlaylistPlayer:
    """What plays after a start, a skip or a resume. A new scene begins in the next
    turn of the loop; before that it has no time to show."""
    await asyncio.sleep(0)
    return _shown(ledfx)


def _nothing_plays() -> Conflict:
    return Conflict(
        Message(
            "no_playlist_playing",
            "No playlist is playing",
        )
    )


@router.post("/playlists/{playlist_id}/start")
async def start_playlist(
    playlist_id: PlaylistIdParam, ledfx: LedFxDep, body: PlaylistStart = _AS_STORED
) -> PlaylistPlayer:
    """Start a playlist, from the beginning.

    It takes the place of the one that plays. A mode or timing in the body is not
    saved. It holds until the playlist stops, or until that setting of the
    playlist is changed. With no scene to play it is a 409.
    """
    await ledfx.playlists.start_or_raise(
        playlist_id,
        mode=body.mode,
        timing=None if body.timing is None else body.timing.stored(),
    )
    return await _shown_once_it_begins(ledfx)


@router.get("/playlist-player")
async def get_playlist_player(ledfx: LedFxDep) -> PlaylistPlayer:
    """Get what plays now, and how much of it is left."""
    return _shown(ledfx)


@router.patch("/playlist-player")
async def update_playlist_player(
    body: Partial[PlaylistPlayerUpdate], ledfx: LedFxDep
) -> PlaylistPlayer:
    """Pause the playlist that plays, or let it go on.

    Its scene stays on the lights while it is paused. When nothing plays, paused
    is a 409.
    """
    update = body.apply(PlaylistPlayerUpdate(paused=_shown(ledfx).paused))
    if ("paused",) in body.changed and not await ledfx.playlists.set_paused(
        update.paused
    ):
        raise _nothing_plays()
    return await _shown_once_it_begins(ledfx)


@router.post("/playlist-player/stop")
async def stop_playlist(ledfx: LedFxDep) -> PlaylistPlayer:
    """Stop the playlist that plays, if one does. The lights stay as they are."""
    await ledfx.playlists.stop()
    return _shown(ledfx)


@router.post("/playlist-player/next")
async def play_next_scene(ledfx: LedFxDep) -> PlaylistPlayer:
    """Go to the next scene now. When nothing plays it is a 409."""
    if not await ledfx.playlists.next():
        raise _nothing_plays()
    return await _shown_once_it_begins(ledfx)


@router.post("/playlist-player/previous")
async def play_previous_scene(ledfx: LedFxDep) -> PlaylistPlayer:
    """Go back to the previous scene now. When nothing plays it is a 409."""
    if not await ledfx.playlists.prev():
        raise _nothing_plays()
    return await _shown_once_it_begins(ledfx)
