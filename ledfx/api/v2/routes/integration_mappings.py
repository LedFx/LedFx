"""v2 mappings of a DMX input: which DMX channels control which lights, and
the DMX that it hears."""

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
from ledfx.errors import Conflict, Invalid, ensure_writable
from ledfx.integrations.dmx_input import DMXInput

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

router = Router(tag="integrations")


def dmx_input_of(ledfx: "LedFxCore", integration_id: str) -> DMXInput:
    """Raises NotFound for an integration of another type, and Conflict for one
    that LedFx could not load."""
    ledfx.integrations.get_or_raise(integration_id)
    return ledfx.integrations.get_of_type(integration_id, DMXInput)


def _check_lights(ledfx: "LedFxCore", body: MappingBody) -> None:
    """Raises Invalid for a venue, a virtual or a pad that is not there."""
    venues = ledfx.venues.list_venues()
    if body.venue_id is not None and body.venue_id not in venues:
        raise Invalid(f"There is no venue {body.venue_id}", loc=("body", "venue_id"))
    match body:
        case (
            ColorMappingBody(virtual_id=str(virtual_id))
            | FixtureMappingBody(virtual_id=str(virtual_id))
        ) if ledfx.virtuals.get(virtual_id) is None:
            raise Invalid(
                f"There is no virtual {virtual_id}", loc=("body", "virtual_id")
            )
        case TriggerMappingBody(venue_id=None, pad_index=int()):
            # v1 stores one, which does nothing.
            raise Invalid("A pad needs a venue_id", loc=("body", "pad_index"))
        case TriggerMappingBody(venue_id=str(venue_id), pad_index=int(pad_index)):
            venue = venues[venue_id]
            pads = venue.color_pads.pads
            if pad_index >= len(pads):
                raise Invalid(
                    f'"{venue.name}" has {len(pads)} pads', loc=("body", "pad_index")
                )


def _stored(mapping: MappingBody | MappingView) -> dict[str, object]:
    """As v1 stores it, with null for what it has none of."""
    channels = mapping.channels.model_dump()
    return {**dict(mapping), "channels": stored_channels(channels, mapping.type)}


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
    integration = dmx_input_of(ledfx, integration_id)
    return [shown_mapping(mapping) for mapping in integration.stored_mappings()]


@router.post("/integrations/{integration_id}/mappings", status=201)
async def create_mapping(
    integration_id: IntegrationIdParam, body: MappingBody, ledfx: LedFxDep
) -> Mapping:
    """Let DMX channels control lights.

    A trigger presses a venue's colour pad, a color mapping colours lights, and
    a fixture makes them a wash light. A venue_id or virtual_id names the
    lights, and must be there.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    integration = dmx_input_of(ledfx, integration_id)
    _check_lights(ledfx, body)
    mapping_id = integration.create_mapping(_without_nulls(_stored(body)))
    return shown_mapping(integration.stored_mapping(mapping_id))


@router.get("/integrations/{integration_id}/mappings/{mapping_id}")
async def get_mapping(
    integration_id: IntegrationIdParam, mapping_id: MappingIdParam, ledfx: LedFxDep
) -> Mapping:
    """Read one mapping of a DMX input."""
    integration = dmx_input_of(ledfx, integration_id)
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
    integration = dmx_input_of(ledfx, integration_id)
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
    integration = dmx_input_of(ledfx, integration_id)
    mapping = integration.stored_mapping(mapping_id)
    if mapping.settings is None:
        raise Conflict("LedFx can't use this mapping. Put another in its place.")
    before = mapping_view(mapping.settings)
    update = _updated(before, body)
    # The rest stays as v1 stored it, with what only its editor reads.
    was = _stored(before)
    changes = {
        name: value for name, value in _stored(update).items() if value != was[name]
    }
    if changes.keys() & {"venue_id", "virtual_id", "pad_index"}:
        _check_lights(ledfx, update)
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
    dmx_input_of(ledfx, integration_id).remove_mapping(mapping_id)


@router.get("/integrations/{integration_id}/dmx")
async def get_live_dmx(integration_id: IntegrationIdParam, ledfx: LedFxDep) -> LiveDmx:
    """Read the DMX that a DMX input heard last, in each universe.

    It shows the channels of a light while it is set up. It changes many times a
    second: to follow it, send subscribe_dmx over the websocket.
    """
    return LiveDmx.of(dmx_input_of(ledfx, integration_id).get_live_dmx())
