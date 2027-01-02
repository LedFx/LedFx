"""v2 buttons and faders: what those of a phone, a lighting desk or a show program do."""

from typing import TYPE_CHECKING

from ledfx.actions import (
    Action,
    Brightness,
    EffectSlider,
    PressPad,
    StartPlaylist,
    StartScene,
    has_slider,
)
from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.control_mappings import ControlMappingBody, MappingDid
from ledfx.api.v2.models.ids import ControlMappingIdParam
from ledfx.controls.mappings import ControlMapping
from ledfx.errors import Invalid, UnknownId, ensure_writable, unknown_type
from ledfx.messages import Message

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

router = Router(tag="control-mappings")

_AT = ("body", "action")


def _check_target(ledfx: "LedFxCore", action: Action) -> None:
    """Raises Invalid for a scene, a playlist, a pad, a light or an effect that is not
    there."""
    match action:
        case StartScene(scene_id=scene_id) if ledfx.scenes.get(scene_id) is None:
            raise UnknownId("scene", scene_id, loc=(*_AT, "scene_id"))
        case StartPlaylist(playlist_id=playlist_id) if (
            playlist_id not in ledfx.playlists.ids()
        ):
            raise UnknownId("playlist", playlist_id, loc=(*_AT, "playlist_id"))
        case PressPad(pad_set_id=pad_set_id, pad_index=pad_index):
            if pad_set_id not in ledfx.venues.list_venues():
                raise UnknownId("pad_set", pad_set_id, loc=(*_AT, "pad_set_id"))
            ledfx.venues.pad_or_raise(pad_set_id, pad_index, loc=(*_AT, "pad_index"))
        case (
            Brightness(virtual_id=str(virtual_id))
            | EffectSlider(virtual_id=str(virtual_id))
        ) if ledfx.virtuals.get(virtual_id) is None:
            raise UnknownId("virtual", virtual_id, loc=(*_AT, "virtual_id"))
        case EffectSlider(effect_type=str(effect_type), setting=setting):
            if not ledfx.effects.lights_can_run(effect_type):
                told = unknown_type("effect", effect_type)
                raise Invalid(told, loc=(*_AT, "effect_type"))
            effect_class = ledfx.effects.get_class(effect_type)
            if not has_slider(effect_class, setting):
                told = Message(
                    "effect_type_without_slider",
                    "{effect} has no slider with this name.",
                    effect=effect_class.NAME,
                )
                raise Invalid(told, loc=(*_AT, "setting"))


@router.get("/control-mappings")
async def list_control_mappings(ledfx: LedFxDep) -> list[ControlMapping]:
    """List what buttons and faders do.

    The scene, playlist, pad, light or effect of one can be gone: it stays, and does
    nothing until it gets another one.
    """
    return ledfx.controls.mappings()


@router.post("/control-mappings", status=201)
async def create_control_mapping(
    body: ControlMappingBody, ledfx: LedFxDep
) -> ControlMapping:
    """Have a button or a fader do something.

    The message subscribe_controls of the websocket finds the one that somebody uses. A
    button does one thing. A fader can have several mappings, each for another virtual, setting
    or effect. What can't be beside the one that is there is a 409.
    """
    ensure_writable(ledfx)  # safe mode answers before a 422
    _check_target(ledfx, body.action)
    return ledfx.controls.create(body)


@router.get("/control-mappings/outcomes")
async def list_outcomes_of_control_mappings(ledfx: LedFxDep) -> list[MappingDid]:
    """List what each mapping did last, whatever its button or fader sends.

    It begins anew when LedFx starts, and when somebody changes the mapping.
    """
    return [MappingDid.of(*one) for one in ledfx.controls.results()]


@router.get("/control-mappings/{control_mapping_id}")
async def get_control_mapping(
    control_mapping_id: ControlMappingIdParam, ledfx: LedFxDep
) -> ControlMapping:
    """Read what one button or fader does."""
    return ledfx.controls.get_or_raise(control_mapping_id)


@router.patch("/control-mappings/{control_mapping_id}")
async def update_control_mapping(
    control_mapping_id: ControlMappingIdParam,
    body: Partial[ControlMappingBody],
    ledfx: LedFxDep,
) -> ControlMapping:
    """Change what a button or a fader does, or which one does it, or switch it off.

    A control and an action take the place of the whole old one.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    before = ledfx.controls.get_or_raise(control_mapping_id)
    changed = body.apply(
        ControlMappingBody.model_validate(before.model_dump(exclude={"id"}))
    )
    if changed.action != before.action:
        _check_target(ledfx, changed.action)
    return ledfx.controls.update(control_mapping_id, changed)


@router.delete("/control-mappings/{control_mapping_id}", status=204)
async def delete_control_mapping(
    control_mapping_id: ControlMappingIdParam, ledfx: LedFxDep
) -> None:
    """Delete a mapping: its button or fader no longer does this."""
    ledfx.controls.remove(control_mapping_id)
