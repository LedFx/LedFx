"""v2 OSC control: what the messages of buttons and faders do, and which ones come."""

from typing import TYPE_CHECKING

from ledfx.actions import Action, Brightness, PressPad, StartPlaylist, StartScene
from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import IntegrationIdParam, OscMappingIdParam
from ledfx.api.v2.models.osc_control import LiveOsc, OscMappingBody
from ledfx.errors import UnknownId, ensure_writable
from ledfx.integrations.osc_control import OSCControl, OscMapping

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

router = Router(tag="integrations")


def _check_target(ledfx: "LedFxCore", action: Action) -> None:
    """Raises Invalid for a scene, a playlist, a pad or a light that is not there."""
    at = ("body", "action")
    match action:
        case StartScene(scene_id=scene_id) if ledfx.scenes.get(scene_id) is None:
            raise UnknownId("scene", scene_id, loc=(*at, "scene_id"))
        case StartPlaylist(playlist_id=playlist_id) if (
            playlist_id not in ledfx.playlists.ids()
        ):
            raise UnknownId("playlist", playlist_id, loc=(*at, "playlist_id"))
        case PressPad(pad_set_id=pad_set_id, pad_index=pad_index):
            if pad_set_id not in ledfx.venues.list_venues():
                raise UnknownId("pad_set", pad_set_id, loc=(*at, "pad_set_id"))
            ledfx.venues.pad_or_raise(pad_set_id, pad_index, loc=(*at, "pad_index"))
        case Brightness(virtual_id=str(virtual_id)) if (
            ledfx.virtuals.get(virtual_id) is None
        ):
            raise UnknownId("virtual", virtual_id, loc=(*at, "virtual_id"))


@router.get("/integrations/{integration_id}/osc-mappings")
async def list_osc_mappings(
    integration_id: IntegrationIdParam, ledfx: LedFxDep
) -> list[OscMapping]:
    """List what each message does.

    The scene, playlist, pad or light of one can be gone: then the message does
    nothing. An integration of another type has none: a 404.
    """
    return ledfx.integrations.loaded_of_type(integration_id, OSCControl).mappings()


@router.post("/integrations/{integration_id}/osc-mappings", status=201)
async def create_osc_mapping(
    integration_id: IntegrationIdParam, body: OscMappingBody, ledfx: LedFxDep
) -> OscMapping:
    """Have an OSC message do something.

    GET /integrations/{integration_id}/osc lists the messages that come. One message
    does one thing: a second mapping of it is a 409.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    osc = ledfx.integrations.loaded_of_type(integration_id, OSCControl)
    _check_target(ledfx, body.action)
    return osc.create_mapping(
        body.message,
        body.action,
        active=body.active,
        dark_at=body.dark_at,
        full_at=body.full_at,
    )


@router.get("/integrations/{integration_id}/osc-mappings/{osc_mapping_id}")
async def get_osc_mapping(
    integration_id: IntegrationIdParam,
    osc_mapping_id: OscMappingIdParam,
    ledfx: LedFxDep,
) -> OscMapping:
    """Read what one message does."""
    osc = ledfx.integrations.loaded_of_type(integration_id, OSCControl)
    return osc.mapping(osc_mapping_id)


@router.patch("/integrations/{integration_id}/osc-mappings/{osc_mapping_id}")
async def update_osc_mapping(
    integration_id: IntegrationIdParam,
    osc_mapping_id: OscMappingIdParam,
    body: Partial[OscMappingBody],
    ledfx: LedFxDep,
) -> OscMapping:
    """Change what a message does, or which message does it, or switch it off.

    An action takes the place of the whole old one.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    osc = ledfx.integrations.loaded_of_type(integration_id, OSCControl)
    before = osc.mapping(osc_mapping_id)
    changed = body.apply(
        OscMappingBody.model_validate(before.model_dump(exclude={"id"}))
    )
    if changed.action != before.action:
        _check_target(ledfx, changed.action)
    mapping = OscMapping(id=osc_mapping_id, **dict(changed))
    if mapping != before:
        osc.update_mapping(mapping)
    return mapping


@router.delete(
    "/integrations/{integration_id}/osc-mappings/{osc_mapping_id}", status=204
)
async def delete_osc_mapping(
    integration_id: IntegrationIdParam,
    osc_mapping_id: OscMappingIdParam,
    ledfx: LedFxDep,
) -> None:
    """Delete a mapping: its message does nothing any more."""
    ensure_writable(ledfx)  # safe mode answers before a 404
    osc = ledfx.integrations.loaded_of_type(integration_id, OSCControl)
    osc.remove_mapping(osc_mapping_id)


@router.get("/integrations/{integration_id}/osc")
async def get_live_osc(integration_id: IntegrationIdParam, ledfx: LedFxDep) -> LiveOsc:
    """Read which OSC messages come, and what they did.

    It changes many times a second: to follow it, send subscribe_osc over the
    websocket.
    """
    osc = ledfx.integrations.loaded_of_type(integration_id, OSCControl)
    return LiveOsc.of(osc.live())
