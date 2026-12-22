"""v2 event listeners of a QLC+ integration, and what to choose for them from."""

from typing import TYPE_CHECKING

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial, Patch
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import IntegrationIdParam, ListenerIdParam
from ledfx.api.v2.models.qlc import (
    FilterChoice,
    Listener,
    ListenerCreate,
    ListenerEventType,
    ListenerFilter,
    ListenerFilterChoices,
    ListenerUpdate,
    ListenerUpdateView,
    Widget,
    WidgetValue,
)
from ledfx.effects import Effect
from ledfx.errors import Conflict, InUse, Invalid, NotReady, ensure_writable
from ledfx.integrations.qlc import QLC, StoredEvent, event_id_of

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

router = Router(tag="integrations")


def _qlc(ledfx: "LedFxCore", integration_id: str) -> QLC:
    """Raises NotFound for an integration of another type, and Conflict for one
    that LedFx could not load."""
    ledfx.integrations.get_or_raise(integration_id)
    return ledfx.integrations.get_of_type(integration_id, QLC)


def _event_types(ledfx: "LedFxCore") -> list[ListenerEventType]:
    effects = sorted(
        (
            FilterChoice(value=effect_type, label=effect.NAME)
            for effect_type, effect in Effect.registry().items()
        ),
        key=lambda choice: choice.label.casefold(),
    )
    scenes = [
        FilterChoice(value=scene_id, label=name)
        for scene_id, name in ledfx.scenes.names_by_id().items()
    ]
    return [
        ListenerEventType(
            type="effect_set",
            name="Effect starts",
            filters=[ListenerFilterChoices(name="effect_type", choices=effects)],
        ),
        ListenerEventType(
            type="effect_cleared", name="Light loses its effect", filters=[]
        ),
        ListenerEventType(
            type="scene_activated",
            name="Scene starts",
            filters=[ListenerFilterChoices(name="scene_id", choices=scenes)],
        ),
    ]


def _check_filters(
    ledfx: "LedFxCore", event_type: str, filters: list[ListenerFilter]
) -> None:
    """Raises Invalid for a filter that GET .../event-types does not offer."""
    choices = {
        offered.name: {choice.value for choice in offered.choices}
        for event in _event_types(ledfx)
        if event.type == event_type
        for offered in event.filters
    }
    for index, chosen in enumerate(filters):
        if chosen.name not in choices:
            raise Invalid(
                f"{event_type} has no filter {chosen.name}",
                loc=("body", "filters", index, "name"),
            )
        if chosen.value not in choices[chosen.name]:
            raise Invalid(
                f"{chosen.name} can't be {chosen.value}",
                loc=("body", "filters", index, "value"),
            )


async def _check_actions(qlc: QLC, values: list[WidgetValue]) -> None:
    """Raises Invalid for an action that its widget does not have. Only QLC+
    knows, so nothing is refused while it is not connected or does not answer."""
    if all(value.only_action is None for value in values):
        return
    try:
        widgets = await qlc.console_widgets()
    except (Conflict, NotReady):
        return
    actions = {widget.id: widget.actions for widget in widgets}
    for index, value in enumerate(values):
        action = value.only_action
        if action is None or value.widget_id not in actions:
            continue
        possible = actions[value.widget_id]
        if action not in possible:
            takes = " or ".join(possible) or "a value"
            raise Invalid(
                f"Widget {value.widget_id} takes {takes}, not {action}",
                loc=("body", "values", index, "action"),
            )


@router.get("/integrations/{integration_id}/event-types")
async def list_listener_event_types(
    integration_id: IntegrationIdParam, ledfx: LedFxDep
) -> list[ListenerEventType]:
    """List the events that a QLC+ integration can listen to.

    Each comes with the filters that a listener to it can have, and their values.
    """
    _qlc(ledfx, integration_id)
    return _event_types(ledfx)


@router.get("/integrations/{integration_id}/widgets", errors=(NotReady,))
async def list_widgets(
    integration_id: IntegrationIdParam, ledfx: LedFxDep
) -> list[Widget]:
    """List the widgets on QLC+'s virtual console that a listener can send to.

    LedFx asks QLC+ each time. A 409 when the integration is not connected, and
    a 503 when QLC+ does not answer.
    """
    qlc = _qlc(ledfx, integration_id)
    return [Widget.of(widget) for widget in await qlc.console_widgets()]


@router.get("/integrations/{integration_id}/listeners")
async def list_listeners(
    integration_id: IntegrationIdParam, ledfx: LedFxDep
) -> list[Listener]:
    """List the event listeners of a QLC+ integration.

    An integration of another type has none: a 404.
    """
    return [Listener.of(event) for event in _qlc(ledfx, integration_id).events()]


@router.post("/integrations/{integration_id}/listeners", status=201)
async def create_listener(
    integration_id: IntegrationIdParam, body: ListenerCreate, ledfx: LedFxDep
) -> Listener:
    """Send values to QLC+'s widgets whenever an event happens.

    An event and its filter have one listener at most: a second one is a 409.
    To send other values then, PATCH the listener. A slider takes a value from 0 to
    255, and any other widget one of its actions. GET .../event-types lists
    the events and filters, and GET .../widgets the widgets.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    await _check_actions(_qlc(ledfx, integration_id), body.values)
    # From here on nothing awaits, so nothing changes in between.
    qlc = _qlc(ledfx, integration_id)
    _check_filters(ledfx, body.event_type, body.filters)
    event_filter: dict[str, object] = {
        chosen.name: chosen.value for chosen in body.filters
    }
    for event in qlc.events():
        # A stored event without a filter has null or {}.
        if (event.event_type, event.event_filter or {}) == (
            body.event_type,
            event_filter,
        ):
            listener_id = event_id_of(event.event_type, event.event_filter)
            raise InUse(
                f"Listener {listener_id} already listens to this event",
                "listener",
                listener_id,
            )
    qlc.save_event(
        body.event_type,
        event_filter,
        active=body.active,
        payload={value.widget_id: value.sent() for value in body.values},
    )
    return Listener.of(qlc.event_with_id(event_id_of(body.event_type, event_filter)))


def _updated(event: StoredEvent, body: Patch[ListenerUpdate]) -> ListenerUpdate:
    shown = Listener.of(event)
    return body.apply(
        ListenerUpdateView(values=shown.values, active=shown.active),
        view=ListenerUpdateView,
    )


@router.patch("/integrations/{integration_id}/listeners/{listener_id}")
async def update_listener(
    integration_id: IntegrationIdParam,
    listener_id: ListenerIdParam,
    body: Partial[ListenerUpdate],
    ledfx: LedFxDep,
) -> Listener:
    """Change the values that a listener sends, or switch it on or off.

    values replaces the whole list. The event and its filter stay: for another
    one, create another listener.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    qlc = _qlc(ledfx, integration_id)
    update = _updated(qlc.event_with_id(listener_id), body)
    if ("values",) in body.changed:
        await _check_actions(qlc, update.values)
        # The listener may have changed or gone while QLC+ answered.
        qlc = _qlc(ledfx, integration_id)
    event = qlc.event_with_id(listener_id)
    update = _updated(event, body)
    if body.changed:
        qlc.save_event(
            event.event_type,
            event.event_filter,
            active=update.active,
            payload=(
                {value.widget_id: value.sent() for value in update.values}
                if ("values",) in body.changed
                else event.payload
            ),
        )
    return Listener.of(qlc.event_with_id(listener_id))


@router.delete("/integrations/{integration_id}/listeners/{listener_id}", status=204)
async def delete_listener(
    integration_id: IntegrationIdParam, listener_id: ListenerIdParam, ledfx: LedFxDep
) -> None:
    """Delete an event listener."""
    ensure_writable(ledfx)  # safe mode answers before a 404
    qlc = _qlc(ledfx, integration_id)
    event = qlc.event_with_id(listener_id)
    qlc.remove_event(event.event_type, event.event_filter)
