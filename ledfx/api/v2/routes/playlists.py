"""v2 playlists: list, create, read, change and delete. What plays now is in
routes/playlist_player.py."""

from typing import TYPE_CHECKING

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import PlaylistIdParam
from ledfx.api.v2.models.playlists import (
    Playlist,
    PlaylistCreate,
    PlaylistUpdate,
    changed_playlist,
)
from ledfx.configuration.models import Playlist as StoredPlaylist
from ledfx.errors import ensure_writable

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

router = Router(tag="playlists")


def _shown(ledfx: "LedFxCore", playlist_id: str) -> Playlist:
    playlist = ledfx.playlists.get_or_raise(playlist_id)
    missing_scene_ids = ledfx.playlists.missing_scene_ids(playlist)
    return Playlist.of(playlist_id, playlist, missing_scene_ids)


@router.get("/playlists")
async def list_playlists(ledfx: LedFxDep) -> list[Playlist]:
    """List the playlists."""
    return [_shown(ledfx, playlist_id) for playlist_id in ledfx.playlists.ids()]


@router.post("/playlists", status=201)
async def create_playlist(body: PlaylistCreate, ledfx: LedFxDep) -> Playlist:
    """Create a playlist.

    It plays the scenes in items, or every scene. An empty items list is a 422,
    and so is an item whose scene does not exist. A name another playlist has,
    ignoring case and surrounding spaces, is a 409.
    """

    def settings() -> dict[str, object]:
        return body.settings(ledfx.scenes.ids())

    return _shown(ledfx, await ledfx.playlists.create(settings))


@router.get("/playlists/{playlist_id}")
async def get_playlist(playlist_id: PlaylistIdParam, ledfx: LedFxDep) -> Playlist:
    """Get a playlist."""
    return _shown(ledfx, playlist_id)


@router.patch("/playlists/{playlist_id}")
async def update_playlist(
    playlist_id: PlaylistIdParam, body: Partial[PlaylistUpdate], ledfx: LedFxDep
) -> Playlist:
    """Change a playlist. One that is playing goes on with the change at once.

    Only the fields sent change, in timing too; items replaces the whole list.
    every_scene: true drops the items, and items make it a list again. An empty
    items list is a 422, and so is a new item whose scene does not exist; one that
    was in the list before may stay. All or nothing: a 4xx means nothing changed.
    """

    def changed(playlist: StoredPlaylist) -> StoredPlaylist:
        return changed_playlist(playlist, body, ledfx.scenes.ids())

    await ledfx.playlists.update(playlist_id, changed)
    return _shown(ledfx, playlist_id)


@router.delete("/playlists/{playlist_id}", status=204)
async def delete_playlist(playlist_id: PlaylistIdParam, ledfx: LedFxDep) -> None:
    """Delete a playlist.

    It stops first if it is playing, and LedFx no longer starts with it. Its
    scenes stay.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404
    ledfx.playlists.get_or_raise(playlist_id)
    await ledfx.playlists.delete(playlist_id)
