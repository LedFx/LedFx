"""v2 song triggers of a Spotify integration."""

from typing import TYPE_CHECKING

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import IntegrationIdParam, TriggerIdParam
from ledfx.api.v2.models.triggers import (
    Trigger,
    TriggerCreate,
    TriggerUpdate,
    TriggerUpdateView,
)
from ledfx.errors import InUse, Invalid, ensure_writable
from ledfx.integrations.spotify import Spotify, trigger_id_of

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

router = Router(tag="integrations")


def _spotify(ledfx: "LedFxCore", integration_id: str) -> Spotify:
    """Raises NotFound for an integration of another type, and Conflict for one
    that LedFx could not load."""
    ledfx.integrations.get_or_raise(integration_id)
    return ledfx.integrations.get_of_type(integration_id, Spotify)


def _check_scene(ledfx: "LedFxCore", scene_id: str) -> None:
    if ledfx.scenes.get(scene_id) is None:
        raise Invalid(f"There is no scene {scene_id}", loc=("body", "scene_id"))


@router.get("/integrations/{integration_id}/triggers")
async def list_triggers(
    integration_id: IntegrationIdParam, ledfx: LedFxDep
) -> list[Trigger]:
    """List the song triggers of a Spotify integration.

    An integration of another type has none: a 404.
    """
    spotify = _spotify(ledfx, integration_id)
    return [Trigger.of(trigger) for trigger in spotify.song_triggers()]


@router.post("/integrations/{integration_id}/triggers", status=201)
async def create_trigger(
    integration_id: IntegrationIdParam, body: TriggerCreate, ledfx: LedFxDep
) -> Trigger:
    """Make a moment of a song activate a scene.

    A moment has one trigger at most: a second one is a 409. To activate
    another scene then, PATCH the trigger.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    spotify = _spotify(ledfx, integration_id)
    _check_scene(ledfx, body.scene_id)
    existing = spotify.song_trigger_at(body.song_id, body.position_ms)
    if existing is not None:
        raise InUse(
            "This moment of the song already activates a scene",
            "trigger",
            existing.id,
        )
    spotify.create_trigger(
        body.scene_id, body.song_id, body.song_name, body.position_ms
    )
    trigger_id = trigger_id_of(body.song_id, body.position_ms)
    return Trigger.of(spotify.song_trigger(trigger_id))


@router.patch("/integrations/{integration_id}/triggers/{trigger_id}")
async def update_trigger(
    integration_id: IntegrationIdParam,
    trigger_id: TriggerIdParam,
    body: Partial[TriggerUpdate],
    ledfx: LedFxDep,
) -> Trigger:
    """Change the scene that a trigger activates, or the song's name.

    The song and the moment stay: for another moment, create another trigger.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    spotify = _spotify(ledfx, integration_id)
    trigger = spotify.song_trigger(trigger_id)
    update = body.apply(
        TriggerUpdateView(scene_id=trigger.scene_id, song_name=str(trigger.song_name)),
        view=TriggerUpdateView,
    )
    if update.scene_id == trigger.scene_id:
        # v1 may have stored a number.
        if update.song_name != str(trigger.song_name):
            spotify.rename_song(trigger_id, update.song_name)
    else:
        _check_scene(ledfx, update.scene_id)
        spotify.move_trigger(
            update.scene_id, trigger.song_id, update.song_name, trigger.song_position
        )
    return Trigger.of(spotify.song_trigger(trigger_id))


@router.delete("/integrations/{integration_id}/triggers/{trigger_id}", status=204)
async def delete_trigger(
    integration_id: IntegrationIdParam, trigger_id: TriggerIdParam, ledfx: LedFxDep
) -> None:
    """Delete a song trigger."""
    ensure_writable(ledfx)  # safe mode answers before a 404
    _spotify(ledfx, integration_id).remove_trigger(trigger_id)
