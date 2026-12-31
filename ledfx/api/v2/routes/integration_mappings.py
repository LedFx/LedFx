"""v2 mappings of a DMX input: which DMX channels control which lights, and
the DMX that it hears."""

from collections.abc import Collection
from typing import TYPE_CHECKING

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial, Patch
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.dmx_input import (
    ColorMappingBody,
    ColorMappingView,
    FixtureMappingBody,
    FixtureMappingView,
    LiveDmx,
    Mapping,
    MappingBody,
    MappingUpdate,
    MappingView,
    TriggerMappingBody,
    TriggerMappingView,
    mapping_view,
    shown_mapping,
    stored_channels,
)
from ledfx.api.v2.models.ids import IntegrationIdParam, MappingIdParam
from ledfx.errors import Conflict, Invalid, UnknownId, ensure_writable
from ledfx.integrations.dmx_input import DMXInput
from ledfx.messages import Message

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

router = Router(tag="integrations")


_LIGHTS = frozenset({"pad_set_id", "virtual_id", "pad_index"})


def _check_lights(
    ledfx: "LedFxCore", body: MappingBody, changed: Collection[str] = _LIGHTS
) -> None:
    """Raises Invalid for a set of pads, a virtual or a pad that is not there, of those
    that changed names. The others may be gone: they were stored before."""
    has_pad_set = body.pad_set_id in ledfx.venues.list_venues()
    if "pad_set_id" in changed and body.pad_set_id is not None and not has_pad_set:
        raise UnknownId("pad_set", body.pad_set_id, loc=("body", "pad_set_id"))
    match body:
        case (
            ColorMappingBody(virtual_id=str(virtual_id))
            | FixtureMappingBody(virtual_id=str(virtual_id))
        ) if "virtual_id" in changed and ledfx.virtuals.get(virtual_id) is None:
            raise UnknownId("virtual", virtual_id, loc=("body", "virtual_id"))
        case TriggerMappingBody(pad_set_id=None, pad_index=int()):
            # v1 stores one, which does nothing.
            raise Invalid(
                Message("pad_set_id_missing", "A pad needs a pad_set_id"),
                loc=("body", "pad_index"),
            )
        case TriggerMappingBody(pad_set_id=str(pad_set_id), pad_index=int(pad_index)):
            if not has_pad_set:
                raise UnknownId("pad_set", pad_set_id, loc=("body", "pad_index"))
            ledfx.venues.pad_or_raise(pad_set_id, pad_index)


def _stored(mapping: MappingBody | MappingView) -> dict[str, object]:
    """As v1 stores it, with null for what it has none of."""
    stored = {
        "venue_id" if name == "pad_set_id" else name: value for name, value in mapping
    }
    channels = mapping.channels.model_dump()
    return {**stored, "channels": stored_channels(channels, mapping.type)}


def _without_nulls(stored: dict[str, object]) -> dict[str, object]:
    return {name: value for name, value in stored.items() if value is not None}


@router.get("/integrations/{integration_id}/mappings")
async def list_mappings(
    integration_id: IntegrationIdParam, ledfx: LedFxDep
) -> list[Mapping]:
    """List the mappings of a DMX input.

    A mapping that LedFx can't use, which v1 may have stored, is shown as
    stored, with the type unusable. An integration of another type has none: a
    404.
    """
    integration = ledfx.integrations.loaded_of_type(integration_id, DMXInput)
    return [shown_mapping(mapping) for mapping in integration.stored_mappings()]


@router.post("/integrations/{integration_id}/mappings", status=201)
async def create_mapping(
    integration_id: IntegrationIdParam, body: MappingBody, ledfx: LedFxDep
) -> Mapping:
    """Let DMX channels control lights.

    A trigger presses a color pad, a color mapping colors lights, and a
    fixture makes them a wash light. A pad_set_id or virtual_id names the lights,
    and must be there.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    integration = ledfx.integrations.loaded_of_type(integration_id, DMXInput)
    _check_lights(ledfx, body)
    mapping_id = integration.create_mapping(_without_nulls(_stored(body)))
    return shown_mapping(integration.stored_mapping(mapping_id))


@router.get("/integrations/{integration_id}/mappings/{mapping_id}")
async def get_mapping(
    integration_id: IntegrationIdParam, mapping_id: MappingIdParam, ledfx: LedFxDep
) -> Mapping:
    """Read one mapping of a DMX input."""
    integration = ledfx.integrations.loaded_of_type(integration_id, DMXInput)
    return shown_mapping(integration.stored_mapping(mapping_id))


@router.put("/integrations/{integration_id}/mappings/{mapping_id}")
async def replace_mapping(
    integration_id: IntegrationIdParam,
    mapping_id: MappingIdParam,
    body: MappingBody,
    ledfx: LedFxDep,
) -> Mapping:
    """Put another mapping in the place of one, under its id.

    The lights that the old one held go back to their effects.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    integration = ledfx.integrations.loaded_of_type(integration_id, DMXInput)
    integration.stored_mapping(mapping_id)  # a 404 before a 422
    _check_lights(ledfx, body)
    integration.update_mapping(mapping_id, _without_nulls(_stored(body)))
    return shown_mapping(integration.stored_mapping(mapping_id))


def _updated(before: MappingView, body: Patch[MappingUpdate]) -> MappingBody:
    """before with the changes of body, held to what a mapping of its type can
    have."""
    match before:
        case TriggerMappingView():
            trigger = Patch(TriggerMappingBody, body.data, body.changed)
            return trigger.apply(before, view=TriggerMappingView)
        case ColorMappingView():
            color = Patch(ColorMappingBody, body.data, body.changed)
            return color.apply(before, view=ColorMappingView)
        case FixtureMappingView():
            fixture = Patch(FixtureMappingBody, body.data, body.changed)
            return fixture.apply(before, view=FixtureMappingView)


@router.patch("/integrations/{integration_id}/mappings/{mapping_id}")
async def update_mapping(
    integration_id: IntegrationIdParam,
    mapping_id: MappingIdParam,
    body: Partial[MappingUpdate],
    ledfx: LedFxDep,
) -> Mapping:
    """Change some settings of a mapping, or switch it on or off.

    The lights that it held go back to their effects, until its channels change
    them again. A mapping that LedFx can't use is a 409: PUT one in its place.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    integration = ledfx.integrations.loaded_of_type(integration_id, DMXInput)
    mapping = integration.stored_mapping(mapping_id)
    if mapping.settings is None:
        raise Conflict(
            Message(
                "dmx_mapping_not_usable",
                "LedFx can't use this mapping. Replace it with another one.",
            )
        )
    before = mapping_view(mapping.settings)
    update = _updated(before, body)
    # The rest stays as v1 stored it, with what only its editor reads.
    was = _stored(before)
    changes = {
        name: value for name, value in _stored(update).items() if value != was[name]
    }
    changed = {name for name, value in update if value != getattr(before, name)}
    if changed & _LIGHTS:
        _check_lights(ledfx, update, changed)
    if changes:
        integration.update_mapping(
            mapping_id, _without_nulls({**mapping.stored, **changes})
        )
    return shown_mapping(integration.stored_mapping(mapping_id))


@router.delete("/integrations/{integration_id}/mappings/{mapping_id}", status=204)
async def delete_mapping(
    integration_id: IntegrationIdParam, mapping_id: MappingIdParam, ledfx: LedFxDep
) -> None:
    """Delete a mapping. Its lights go back to their effects."""
    ensure_writable(ledfx)  # safe mode answers before a 404
    ledfx.integrations.loaded_of_type(integration_id, DMXInput).remove_mapping(
        mapping_id
    )


@router.get("/integrations/{integration_id}/dmx")
async def get_live_dmx(integration_id: IntegrationIdParam, ledfx: LedFxDep) -> LiveDmx:
    """Read the DMX that a DMX input heard last, in each universe.

    It shows the channels of a light while it is set up. It changes many times a
    second: to follow it, send subscribe_dmx over the websocket.
    """
    return LiveDmx.of(
        ledfx.integrations.loaded_of_type(integration_id, DMXInput).get_live_dmx()
    )
