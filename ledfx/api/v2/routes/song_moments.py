"""v2 moments of songs: when the song that plays gets there, a scene starts."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import SongMomentIdParam
from ledfx.api.v2.models.song_moments import (
    SongMoment,
    SongMomentCreate,
    SongMomentUpdate,
)
from ledfx.errors import ensure_writable

router = Router(tag="song-moments")


@router.get("/song-moments")
async def list_song_moments(ledfx: LedFxDep) -> list[SongMoment]:
    """List the moments of songs at which a scene starts."""
    return [SongMoment.of(moment) for moment in ledfx.song_moments.all()]


@router.post("/song-moments", status=201)
async def create_song_moment(body: SongMomentCreate, ledfx: LedFxDep) -> SongMoment:
    """Start a scene at a moment of a song, whatever plays it.

    A moment has one scene: a second one is a 409. To start another scene then,
    PATCH the moment.
    """
    moment = ledfx.song_moments.create(
        body.scene_id,
        title=body.title,
        artist=body.artist,
        song_id=body.song_id,
        duration_ms=body.duration_ms,
        position_ms=body.position_ms,
    )
    return SongMoment.of(moment)


@router.patch("/song-moments/{song_moment_id}")
async def update_song_moment(
    song_moment_id: SongMomentIdParam,
    body: Partial[SongMomentUpdate],
    ledfx: LedFxDep,
) -> SongMoment:
    """Start another scene at a moment of a song.

    The song and the position stay: for another moment, create a new one.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404
    moment = ledfx.song_moments.get_or_raise(song_moment_id)
    update = body.apply(
        SongMomentUpdate.model_construct(scene_id=moment.scene_id),
        view=SongMomentUpdate,
    )
    return SongMoment.of(ledfx.song_moments.set_scene(song_moment_id, update.scene_id))


@router.delete("/song-moments/{song_moment_id}", status=204)
async def delete_song_moment(
    song_moment_id: SongMomentIdParam, ledfx: LedFxDep
) -> None:
    """Delete a moment of a song: its scene no longer starts there."""
    ledfx.song_moments.delete(song_moment_id)
