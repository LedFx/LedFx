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
    from, says what plays. track and artwork are null when none does.
    """
    return NowPlaying.of(ledfx.now_playing)


@router.patch("/now-playing")
async def update_now_playing(
    body: Partial[NowPlayingUpdate], ledfx: LedFxDep
) -> NowPlaying:
    """Change what LedFx does with the track and its cover.

    Only the settings sent change, and a list replaces the stored one. All or
    nothing: a 4xx means nothing changed. A virtual or a preset that does not
    exist is a 422; a virtual_ids list may keep the ids it has of virtuals
    that are gone.

    The gradient colours every virtual when its virtual_ids is null. An empty
    list is a 422 there: enabled = false stops the gradient. The track text and
    the cover show on the virtuals that are listed, so on none by default.
    """
    ensure_writable(ledfx)  # safe mode answers before a 422
    service = ledfx.now_playing
    update = body.apply(NowPlayingUpdateView.of(service), view=NowPlayingUpdateView)
    settings = to_store(update.config)
    ensure_references_exist(ledfx, settings, loc=("body", "config"))
    service.update_config(settings.model_dump())
    return NowPlaying.of(service)
