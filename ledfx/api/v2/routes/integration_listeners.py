"""v2 event listeners of a QLC+ integration, and what to choose for them from."""

from collections.abc import Sequence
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
    ListenerView,
    ShownFilter,
    Widget,
    WidgetValue,
    stored_payload,
)
from ledfx.effects import Effect
from ledfx.errors import Conflict, InUse, Invalid, NotReady, ensure_writable
from ledfx.integrations.qlc import QLC, StoredEvent
from ledfx.messages import Message

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

router = Router(tag="integrations")


def _event_types(ledfx: "LedFxCore") -> list[ListenerEventType]:
    effects = sorted(
        (
            FilterChoice(value=effect_type, label=effect.NAME)
            for effect_type, effect in Effect.registry().items()
            if not effect.ONLY_AS_PART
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
    ledfx: "LedFxCore",
    event_type: str,
    filters: Sequence[ListenerFilter | ShownFilter],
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
                Message(
                    "qlc_event_filter_unknown",
                    "{event} has no filter {filter}",
                    event=event_type,
                    filter=chosen.name,
                ),
                loc=("body", "filters", index, "name"),
            )
        if chosen.value not in choices[chosen.name]:
            raise Invalid(
                Message(
                    "qlc_event_filter_value_unknown",
                    "{filter} can't be {value}",
                    filter=chosen.name,
                    value=chosen.value,
                ),
                loc=("body", "filters", index, "value"),
            )


async def _check_actions(qlc: QLC, values: list[WidgetValue]) -> None:
    """Raises Invalid for an action that its widget does not have. Only QLC+
    knows, so nothing is refused while it is not connected or does not answer."""
    if all(value.action is None for value in values):
        return
    try:
        widgets = await qlc.console_widgets()
    except (Conflict, NotReady):
        return
    actions = {widget.id: widget.actions for widget in widgets}
    for index, value in enumerate(values):
        if value.action is None or value.widget_id not in actions:
            continue
        possible = actions[value.widget_id]
        if value.action not in possible:
            if possible:
                refusal = Message(
                    "qlc_widget_action_not_possible",
                    "Widget {widget} can't do {action}. It takes: {actions}",
                    widget=value.widget_id,
                    action=value.action,
                    actions=", ".join(possible),
                )
            else:
                refusal = Message(
                    "qlc_widget_takes_a_value",
                    "Widget {widget} takes a value, not {action}",
                    widget=value.widget_id,
                    action=value.action,
                )
            raise Invalid(refusal, loc=("body", "values", index, "action"))


def _filter_of(filters: Sequence[ListenerFilter | ShownFilter]) -> dict[str, object]:
    """As an event stores them."""
    return {chosen.name: chosen.value for chosen in filters}


def _check_nobody_listens(
    qlc: QLC, event_type: str, event_filter: dict[str, object]
) -> None:
    """Raises InUse when a listener already listens to this event."""
    for event in qlc.events():
        # A stored event without a filter has null or {}.
        if (event.event_type, event.event_filter or {}) == (event_type, event_filter):
            raise InUse(
                Message(
                    "qlc_event_has_a_listener",
                    "Another listener already listens to this event",
                ),
                "listener",
                event.id,
            )


@router.get("/integrations/{integration_id}/event-types")
async def list_listener_event_types(
    integration_id: IntegrationIdParam, ledfx: LedFxDep
) -> list[ListenerEventType]:
    """List the events that a QLC+ integration can listen to.

    Each comes with the filters that a listener to it can have, and their values.
    """
    ledfx.integrations.loaded_of_type(integration_id, QLC)
    return _event_types(ledfx)


@router.get("/integrations/{integration_id}/widgets", errors=(NotReady,))
async def list_widgets(
    integration_id: IntegrationIdParam, ledfx: LedFxDep
) -> list[Widget]:
    """List the widgets on QLC+'s virtual console that a listener can send to.

    LedFx asks QLC+ each time. A 409 when the integration is not connected, and
    a 503 when QLC+ does not answer.
    """
    qlc = ledfx.integrations.loaded_of_type(integration_id, QLC)
    return [Widget.of(widget) for widget in await qlc.console_widgets()]


@router.get("/integrations/{integration_id}/listeners")
async def list_listeners(
    integration_id: IntegrationIdParam, ledfx: LedFxDep
) -> list[Listener]:
    """List the event listeners of a QLC+ integration.

    An integration of another type has none: a 404.
    """
    return [
        Listener.of(event)
        for event in ledfx.integrations.loaded_of_type(integration_id, QLC).events()
    ]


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
    await _check_actions(
        ledfx.integrations.loaded_of_type(integration_id, QLC), body.values
    )
    # From here on nothing awaits, so nothing changes in between.
    qlc = ledfx.integrations.loaded_of_type(integration_id, QLC)
    _check_filters(ledfx, body.event_type, body.filters)
    event_filter = _filter_of(body.filters)
    _check_nobody_listens(qlc, body.event_type, event_filter)
    event = qlc.save_event(
        body.event_type,
        event_filter,
        active=body.active,
        payload=stored_payload(body.values),
    )
    return Listener.of(event)


@router.patch("/integrations/{integration_id}/listeners/{listener_id}")
async def update_listener(
    integration_id: IntegrationIdParam,
    listener_id: ListenerIdParam,
    body: Partial[ListenerUpdate],
    ledfx: LedFxDep,
) -> Listener:
    """Change a listener's event, filters or values, or switch it on or off.

    filters and values each replace the whole list. Another event has other
    filters, so send both, unless the listener has none. An event and its filter
    that another listener has are a 409.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    qlc = ledfx.integrations.loaded_of_type(integration_id, QLC)
    update = _updated(qlc.event_with_id(listener_id), body)
    if ("values",) in body.changed:
        await _check_actions(qlc, update.values)
        # The listener may have changed or gone while QLC+ answered.
        qlc = ledfx.integrations.loaded_of_type(integration_id, QLC)
    event = qlc.event_with_id(listener_id)
    changed = _changed(ledfx, qlc, event, _updated(event, body))
    if changed != event:
        qlc.change_event(changed)
    return Listener.of(changed)


def _updated(event: StoredEvent, body: Patch[ListenerUpdate]) -> ListenerUpdate:
    return body.apply(ListenerView.of(event), view=ListenerView)


def _changed(
    ledfx: "LedFxCore", qlc: QLC, event: StoredEvent, update: ListenerUpdate
) -> StoredEvent:
    """event as update has it. What update leaves alone stays as v1 may have
    stored it, also what v2 would not take. Raises Invalid for a filter that the
    event does not have, and InUse when another listener has the event."""
    before = ListenerView.of(event)
    after = ListenerView.model_validate(update.model_dump())
    changed = event
    if after.active != before.active:
        changed = changed._replace(active=after.active)
    if (after.event_type, after.filters) != (before.event_type, before.filters):
        _check_filters(ledfx, after.event_type, after.filters)
        event_filter = _filter_of(after.filters)
        _check_nobody_listens(qlc, after.event_type, event_filter)
        changed = changed._replace(
            event_type=after.event_type, event_filter=event_filter
        )
    if after.values != before.values:
        changed = changed._replace(payload=stored_payload(after.values))
    return changed


@router.delete("/integrations/{integration_id}/listeners/{listener_id}", status=204)
async def delete_listener(
    integration_id: IntegrationIdParam, listener_id: ListenerIdParam, ledfx: LedFxDep
) -> None:
    """Delete an event listener."""
    ensure_writable(ledfx)  # safe mode answers before a 404
    qlc = ledfx.integrations.loaded_of_type(integration_id, QLC)
    event = qlc.event_with_id(listener_id)
    qlc.remove_event(event.event_type, event.event_filter)
