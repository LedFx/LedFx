"""v2 models of a QLC+ integration: its event listeners, the events they can
listen to, and QLC+'s widgets. Closed and bounded."""

from collections.abc import Sequence
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator
from typing_extensions import override

from ledfx.integrations.qlc import (
    ConsoleWidget,
    StoredEvent,
    WidgetAction,
    action_of,
    level_of,
    stored_action,
)
from ledfx.messages import BadValue, Message

_CLOSED = ConfigDict(extra="forbid", frozen=True)

# The events of ledfx.events.Event that a listener can listen to.
EventType = Literal["effect_set", "effect_cleared", "scene_activated"]
FilterName = Literal["effect_type", "scene_id"]
WidgetType = Literal["button", "slider", "audio_triggers"]

# By the names that QLC.console_widgets gives them.
_WIDGET_TYPES: dict[str, WidgetType] = {
    "Button": "button",
    "Slider": "slider",
    "Audio Triggers": "audio_triggers",
}

MAX_WIDGETS = 1024


class FilterChoice(BaseModel):
    """One value that a filter can have."""

    model_config = _CLOSED

    value: str
    label: str = Field(description="What to show people for the value")


class ListenerFilterChoices(BaseModel):
    """A filter that a listener can have, and its values."""

    model_config = _CLOSED

    name: FilterName
    choices: list[FilterChoice]


class ListenerEventType(BaseModel):
    """An event that a listener can listen to."""

    model_config = _CLOSED

    type: EventType
    name: str = Field(description="What to show people for the type")
    filters: list[ListenerFilterChoices] = Field(
        description="The filters that a listener to this event can have"
    )


class ListenerFilter(BaseModel):
    """Listen only to the events with this value."""

    model_config = _CLOSED

    name: FilterName
    value: str = Field(min_length=1, max_length=256)


class WidgetValue(BaseModel):
    """What to send to one widget: a value to a slider, an action to any other.
    Exactly one of the two; the other is null or left out."""

    model_config = _CLOSED

    widget_id: str = Field(
        pattern="^(0|[1-9][0-9]{0,9})$",
        description="The id of a widget (GET …/widgets)",
    )
    value: Annotated[int, Field(ge=0, le=255)] | None = Field(
        None, description="A slider's level"
    )
    action: WidgetAction | None = Field(
        None,
        description="One of the widget's actions (GET …/widgets). LedFx can only "
        "check it while it is connected to QLC+.",
    )

    @model_validator(mode="after")
    def _one_meaning(self) -> Self:
        if self.action is None and self.value is None:
            raise BadValue(
                Message("qlc_widget_value_missing", "Send a value or an action")
            )
        if self.action is not None and self.value is not None:
            raise BadValue(
                Message(
                    "qlc_widget_value_and_action", "Send a value or an action, not both"
                )
            )
        return self


def _each_widget_once(values: list[WidgetValue]) -> list[WidgetValue]:
    widget_ids = [value.widget_id for value in values]
    if len(set(widget_ids)) != len(widget_ids):
        raise BadValue(
            Message("qlc_widget_listed_twice", "A widget can have only one value")
        )
    return values


WidgetValues = Annotated[
    list[WidgetValue],
    Field(max_length=MAX_WIDGETS, description="What to send to each widget"),
    AfterValidator(_each_widget_once),
]


ListenerFilters = Annotated[
    list[ListenerFilter],
    Field(max_length=1, description="Without one, every event of the type counts"),
]


class ListenerCreate(BaseModel):
    """POST /integrations/{integration_id}/listeners."""

    model_config = _CLOSED

    event_type: EventType
    filters: ListenerFilters = []
    values: WidgetValues
    active: bool = True


class ListenerUpdate(BaseModel):
    """PATCH /integrations/{integration_id}/listeners/{listener_id}: any of these."""

    model_config = _CLOSED

    event_type: EventType
    filters: ListenerFilters
    values: WidgetValues
    active: bool


class ShownFilter(BaseModel):
    """A listener's filter. v1 also stores names that v2 does not offer."""

    model_config = _CLOSED

    name: str
    value: str


class ShownWidgetValue(BaseModel):
    """What a listener sends to one widget, as it was sent to LedFx: exactly one
    of value and action, and null for the other."""

    model_config = _CLOSED

    widget_id: str = Field(
        description="The id of a widget (GET …/widgets). One that v1 stored can be "
        "any text; QLC+ gets nothing for one that is no number."
    )
    value: int | None = Field(
        ge=0,
        le=255,
        description="A slider's level. v1 stored one for every kind of widget: to a "
        "button, 255 is press and 0 is release.",
    )
    action: WidgetAction | None = Field(description="One of the widget's actions")

    @classmethod
    def of(cls, widget_id: str, value: object) -> Self:
        action = action_of(value)
        return cls(
            widget_id=widget_id,
            value=level_of(value) if action is None else None,
            action=action,
        )


def stored_payload(
    values: Sequence[WidgetValue | ShownWidgetValue],
) -> dict[str, object]:
    """values as a stored event has them."""
    return {
        value.widget_id: value.value
        if value.action is None
        else stored_action(value.action)
        for value in values
    }


class ListenerView(BaseModel):
    """ListenerUpdate without the request bounds: what is stored."""

    model_config = _CLOSED

    event_type: str
    filters: list[ShownFilter]
    values: list[ShownWidgetValue]
    active: bool

    @classmethod
    def of(cls, event: StoredEvent) -> Self:
        return cls(
            event_type=event.event_type,
            filters=[
                ShownFilter(name=name, value=str(value))
                for name, value in (event.event_filter or {}).items()
            ],
            values=[
                ShownWidgetValue.of(widget_id, value)
                for widget_id, value in event.payload.items()
            ],
            active=bool(event.active),
        )


class Listener(ListenerView):
    """Sends its values to QLC+ whenever its event happens, while it is active
    and the integration is connected."""

    id: str

    @classmethod
    @override
    def of(cls, event: StoredEvent) -> Self:
        shown = ListenerView.of(event)
        return cls(id=event.id, **dict(shown))


class Widget(BaseModel):
    """A widget on QLC+'s virtual console that LedFx can send a value to."""

    model_config = _CLOSED

    id: str
    type: WidgetType
    name: str = Field(description="Its caption in QLC+")
    actions: list[WidgetAction] = Field(
        description="What a listener can tell it to do. A slider has none: it takes "
        "a value. A button with only press does its work at each press: one that "
        "toggles goes on, then off."
    )

    @classmethod
    def of(cls, widget: ConsoleWidget) -> Self:
        return cls(
            id=widget.id,
            type=_WIDGET_TYPES[widget.type],
            name=widget.caption,
            actions=list(widget.actions),
        )
