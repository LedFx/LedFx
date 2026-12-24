"""v2: what plays now, and what LedFx does with it."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.now_playing import (
    NowPlaying,
    NowPlayingUpdate,
    NowPlayingUpdateView,
    to_store,
)
from ledfx.errors import ensure_writable
from ledfx.now_playing_references import ensure_references_exist

router = Router(tag="now-playing")


@router.get("/now-playing")
async def get_now_playing(ledfx: LedFxDep) -> NowPlaying:
    """Get the track that plays, its cover, and the settings.

    A player on this computer, or the Sendspin server LedFx takes its audio
    from, says what plays. track and artwork are null when none does. LedFx
    asks the players on this computer only while local_players is true.
    """
    return NowPlaying.of(ledfx)


@router.patch("/now-playing")
async def update_now_playing(
    body: Partial[NowPlayingUpdate], ledfx: LedFxDep
) -> NowPlaying:
    """Change where LedFx gets the track from, and what it does with it.

    Only the settings sent change, and a list replaces the stored one. All or
    nothing: a 4xx means nothing changed. A virtual or a preset that does not
    exist is a 422; a virtual_ids list may keep the ids it has of virtuals
    that are gone.

    The gradient colours every virtual when its virtual_ids is null. An empty
    list is a 422 there: enabled = false stops the gradient. The track text and
    the cover show on the virtuals that are listed, so on none by default.

    Turning local_players off also clears the track of such a player, and
    deletes its cover. Sending false again tries again, should that have failed.
    """
    ensure_writable(ledfx)  # safe mode answers before a 422
    update = body.apply(NowPlayingUpdateView.of(ledfx), view=NowPlayingUpdateView)
    settings = to_store(update.config)
    ensure_references_exist(ledfx, settings, loc=("body", "config"))
    if ("local_players",) in body.changed:
        if update.local_players != ledfx.settings.stored.now_playing_enabled:
            ledfx.settings.update({"now_playing_enabled": update.local_players})
        # A listener of the change does this too, but only after this answer. Sent
        # again as it is, off tries again to delete a cover that is still there.
        ledfx.reconcile_now_playing_runtime("v2")
    ledfx.now_playing.update_config(settings.model_dump())
    return NowPlaying.of(ledfx)


@router.post("/now-playing/play", status=204)
async def play_song(ledfx: LedFxDep) -> None:
    """Have the player go on with the song that it paused.

    The player tells what comes of it: a change notice follows. When nothing plays,
    or actions doesn't list it, it is a 409."""
    await ledfx.now_playing.control("play")


@router.post("/now-playing/pause", status=204)
async def pause_song(ledfx: LedFxDep) -> None:
    """Have the player pause the song.

    The player tells what comes of it: a change notice follows. When nothing plays,
    or actions doesn't list it, it is a 409."""
    await ledfx.now_playing.control("pause")


@router.post("/now-playing/next", status=204)
async def play_next_song(ledfx: LedFxDep) -> None:
    """Have the player go to the next song.

    The player tells what comes of it: a change notice follows. When nothing plays,
    or actions doesn't list it, it is a 409."""
    await ledfx.now_playing.control("next")


@router.post("/now-playing/previous", status=204)
async def play_previous_song(ledfx: LedFxDep) -> None:
    """Have the player go to the song before.

    It may go to the start of this song first, as the previous button of most players
    does.

    The player tells what comes of it: a change notice follows. When nothing plays,
    or actions doesn't list it, it is a 409."""
    await ledfx.now_playing.control("previous")
