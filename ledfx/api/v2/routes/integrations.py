"""v2 integrations: list, add, read, change and delete."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import IntegrationIdParam
from ledfx.api.v2.models.integrations import (
    Integration,
    IntegrationCreate,
    IntegrationNotLoaded,
    IntegrationUpdate,
    shown_integration,
)
from ledfx.api.v2.models.plugins import (
    check_secrets_came_along,
    checked_change,
    checked_new_config,
    plugin_checks_config,
    registered_variant,
)
from ledfx.errors import Invalid, ensure_writable
from ledfx.integrations.dmx_input import DMXInput
from ledfx.messages import Message

router = Router(tag="integrations")


@router.get("/integrations")
async def list_integrations(ledfx: LedFxDep) -> list[Integration]:
    """List the integrations.

    Those that LedFx could not load come last, with available: false.
    """
    return [
        *(
            shown_integration(integration)
            for integration in ledfx.integrations.values()
        ),
        *(IntegrationNotLoaded.of(entry) for entry in ledfx.integrations.not_loaded()),
    ]


@router.post("/integrations", status=201)
async def create_integration(body: IntegrationCreate, ledfx: LedFxDep) -> Integration:
    """Add an integration, switched on or off as active says.

    The answer does not wait for its connection: the status of one that is
    switched on is then connecting, and later connected or failed. A name another
    integration has, ignoring case and surrounding spaces, is a 409.
    """
    ensure_writable(ledfx)  # safe mode answers before a 422
    variant = registered_variant("integration", body.type)
    config = checked_new_config(variant, body.config)
    with plugin_checks_config():
        integration = ledfx.integrations.add(body.type, config)
    if body.active:
        await ledfx.integrations.set_active(integration.id, True)
    return shown_integration(integration)


@router.get("/integrations/{integration_id}")
async def get_integration(
    integration_id: IntegrationIdParam, ledfx: LedFxDep
) -> Integration:
    """Get an integration."""
    for entry in ledfx.integrations.not_loaded():
        if entry.id == integration_id:
            return IntegrationNotLoaded.of(entry)
    return shown_integration(ledfx.integrations.get_or_raise(integration_id))


@router.patch("/integrations/{integration_id}")
async def update_integration(
    integration_id: IntegrationIdParam,
    body: Partial[IntegrationUpdate],
    ledfx: LedFxDep,
) -> Integration:
    """Change some of an integration's settings, switch it on or off, or pause DMX.

    Only what is sent changes, all or nothing. The settings are checked against
    the integration's type; one the change leaves alone is kept even if it lies
    outside the bounds v2 accepts in a request. A secret that is not sent keeps
    its value; null clears it. A stored secret goes only to the address it was
    entered for: with another ip_address or port, or with tls switched off, send
    it too, or null. Without it, the answer is a 422. A change of settings closes
    the connection of one that is on, and opens it again with the new ones. The
    answer does not wait for the connection: its status is then connecting.

    dmx_paused lets go of the lights of a DMX input, which goes on listening. For
    an integration of another type it is a 422.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    integration = ledfx.integrations.get_or_raise(integration_id)
    is_dmx_input = isinstance(integration, DMXInput)
    update = body.apply(
        IntegrationUpdate(
            config={},
            active=integration.active,
            dmx_paused=is_dmx_input and integration.paused,
        )
    )
    active = update.active if ("active",) in body.changed else None
    sets_the_pause = ("dmx_paused",) in body.changed
    if sets_the_pause and not is_dmx_input:
        raise Invalid(
            Message("integration_not_pausable", "Only a DMX input can be paused"),
            loc=("body", "dmx_paused"),
        )
    if update.config:
        variant = registered_variant("integration", integration.type)
        changes = checked_change(variant, integration.config, update.config)
        check_secrets_came_along(integration.config, changes)
        with plugin_checks_config():
            integration = await ledfx.integrations.update(
                integration_id,
                {**integration.config.as_dict(), **changes},
                active=active,
            )
    elif active is not None:
        await ledfx.integrations.set_active(integration_id, active)
    if sets_the_pause:
        # New settings made another object of it.
        dmx_input = ledfx.integrations.get_of_type(integration_id, DMXInput)
        dmx_input.set_paused(update.dmx_paused)
    return shown_integration(integration)


@router.delete("/integrations/{integration_id}", status=204)
async def delete_integration(
    integration_id: IntegrationIdParam, ledfx: LedFxDep
) -> None:
    """Delete an integration, and what it keeps: song triggers, event listeners.

    One that is on closes its connection first.
    """
    await ledfx.integrations.remove(integration_id)
