"""v2 models of a QLC+ integration: its event listeners, the events they can
listen to, and QLC+'s widgets. Closed and bounded."""

from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator
from pydantic_core import PydanticCustomError

from ledfx.integrations.qlc import (
    ConsoleWidget,
    StoredEvent,
    WidgetAction,
    event_id_of,
)
from ledfx.utils import finite_number

_CLOSED = ConfigDict(extra="forbid", frozen=True)

# The events of ledfx.events.Event that a listener can listen to.
EventType = Literal["effect_set", "effect_cleared", "scene_activated"]
FilterName = Literal["effect_name", "scene_id"]
WidgetType = Literal["button", "slider", "audio_triggers"]

# By the names that QLC.console_widgets gives them.
_WIDGET_TYPES: dict[str, WidgetType] = {
    "Button": "button",
    "Slider": "slider",
    "Audio Triggers": "audio_triggers",
}

_SENT_FOR: dict[WidgetAction, int] = {"press": 255, "release": 0, "on": 255, "off": 0}
# What is stored can't tell which kind of widget it goes to, so an answer has
# what the number is to a button.
ButtonAction = Literal["press", "release"]
_BUTTON_ACTIONS: dict[object, ButtonAction] = {255: "press", 0: "release"}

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
    """What to send to one widget: a value to a slider, an action to any other."""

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
        # Both together are what an answer has, so that it can be sent back.
        if self.action is None and self.value is None:
            raise PydanticCustomError("missing", "Send a value or an action")
        if self.action is not None and self.value not in (
            None,
            _SENT_FOR[self.action],
        ):
            raise PydanticCustomError(
                "inconsistent", "Send a value or an action, not both"
            )
        return self

    @property
    def only_action(self) -> WidgetAction | None:
        """The action, when no value came with it. With both, it is what an
        answer has, and the value counts."""
        return self.action if self.value is None else None

    def sent(self) -> int:
        """What QLC+ gets."""
        if self.action is not None:
            return _SENT_FOR[self.action]
        assert self.value is not None  # _one_meaning
        return self.value


def _each_widget_once(values: list[WidgetValue]) -> list[WidgetValue]:
    widget_ids = [value.widget_id for value in values]
    if len(set(widget_ids)) != len(widget_ids):
        raise PydanticCustomError("duplicate", "A widget can have only one value")
    return values


WidgetValues = Annotated[
    list[WidgetValue],
    Field(max_length=MAX_WIDGETS, description="What to send to each widget"),
    AfterValidator(_each_widget_once),
]


class ListenerCreate(BaseModel):
    """POST /integrations/{integration_id}/listeners."""

    model_config = _CLOSED

    event_type: EventType
    filters: Annotated[
        list[ListenerFilter],
        Field(max_length=1, description="Without one, every event of the type counts"),
    ] = []
    values: WidgetValues
    active: bool = True


class ListenerUpdate(BaseModel):
    """PATCH /integrations/{integration_id}/listeners/{listener_id}: any of these.
    The event stays: another event or filter is another listener."""

    model_config = _CLOSED

    values: WidgetValues
    active: bool


class ShownFilter(BaseModel):
    """A listener's filter. v1 also stores names that v2 does not offer."""

    model_config = _CLOSED

    name: str
    value: str


class ShownWidgetValue(BaseModel):
    """What a listener sends to one widget. v1 also stores values that v2 does
    not take."""

    model_config = _CLOSED

    widget_id: str
    value: int | float | str = Field(description="What QLC+ gets")
    action: ButtonAction | None = Field(
        description="What the value means to a button. Null when it is neither."
    )

    @classmethod
    def of(cls, widget_id: str, value: object) -> Self:
        shown = _shown_value(value)
        return cls(widget_id=widget_id, value=shown, action=_BUTTON_ACTIONS.get(shown))


class ListenerUpdateView(BaseModel):
    """ListenerUpdate without the request bounds: what is stored."""

    model_config = _CLOSED

    values: list[ShownWidgetValue]
    active: bool


class Listener(BaseModel):
    """Sends its values to QLC+ whenever its event happens, while it is active
    and the integration is connected."""

    model_config = _CLOSED

    id: str = Field(description="Made from the event and the filters")
    event_type: str
    filters: list[ShownFilter]
    values: list[ShownWidgetValue]
    active: bool

    @classmethod
    def of(cls, event: StoredEvent) -> Self:
        return cls(
            id=event_id_of(event.event_type, event.event_filter),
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


def _shown_value(value: object) -> int | float | str:
    number = finite_number(value)
    return str(value) if number is None else number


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
