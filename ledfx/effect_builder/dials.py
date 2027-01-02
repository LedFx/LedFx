"""The dials of a built effect: settings of its nodes that it shows as its own.

A dial is a plain value for whoever uses the effect, also where the node's
setting follows the sound: then it is one end of that. It can also be a setting of
the effect of LedFx that a node shows.
"""

import copy
from collections.abc import Mapping
from dataclasses import replace
from typing import Annotated

from pydantic import AfterValidator, Field
from pydantic.fields import FieldInfo

from ledfx.configuration.fields import (
    CoercedFloat,
    Color,
    Gradient,
    InForms,
    PaletteSetting,
)
from ledfx.configuration.plugin import PluginConfig
from ledfx.effect_builder.description import Description, Dial, Node
from ledfx.effect_builder.node_types import Params
from ledfx.effect_builder.parameters import IS_PLAIN, Choices, Follow, number_of
from ledfx.ids import IdKind

# The name in Follow of each part that a dial can have.
_ENDS = {"from": "from_", "to": "to"}


def dial_fields(description: Description) -> dict[str, tuple[object, object]]:
    """The type and the field of each dial, for a config model."""
    nodes = {node.id: node for node in description.nodes}
    return {dial.id: _field_of(dial, nodes[dial.node]) for dial in description.dials}


def with_dials(description: Description, settings: Mapping[str, object]) -> Description:
    """description with the value that each dial has in settings, which have been
    checked by a model with its dial_fields."""
    dials: dict[str, list[Dial]] = {}
    for dial in description.dials:
        dials.setdefault(dial.node, []).append(dial)

    def turned(node: Node) -> Node:
        params = node.params
        of_effect: dict[str, object] = {}
        for dial in dials.get(node.id, ()):
            if dial.setting is None:
                params = _with_value(params, dial, settings[dial.id])
            else:
                of_effect[dial.setting] = settings[dial.id]
        effect = node.effect
        if effect is not None and of_effect:
            own = effect.settings.with_values(**of_effect)
            effect = replace(effect, settings=own)
        if params is node.params and effect is node.effect:
            return node
        return replace(node, params=params, effect=effect)

    return replace(
        description,
        nodes=tuple(turned(node) for node in description.nodes),
        drawn_nodes=tuple(turned(node) for node in description.drawn_nodes),
    )


def _value_of(params: Params, dial: Dial) -> object:
    value: object = getattr(params, dial.param)
    if isinstance(value, Follow) and dial.part is not None:
        return getattr(value, _ENDS[dial.part])
    return value


def _with_value(params: Params, dial: Dial, value: object) -> Params:
    present: object = getattr(params, dial.param)
    if isinstance(present, Follow) and dial.part is not None:
        value = present.model_copy(update={_ENDS[dial.part]: value})
    return params.model_copy(update={dial.param: value})


def _field_of(dial: Dial, node: Node) -> tuple[object, object]:
    if node.effect is not None and dial.setting is not None:
        return _field_of_effect(dial, dial.setting, node.effect.settings)
    param = type(node.params).model_fields[dial.param]
    default = _value_of(node.params, dial)
    title = dial.label or param.title
    help_text = param.description
    number = number_of(param)
    if number is not None:
        shown = InForms(percent_of=number.percent_of)
        return Annotated[CoercedFloat, shown], Field(
            default,
            title=title,
            description=help_text,
            ge=number.lowest,
            le=number.highest,
            allow_inf_nan=False,
        )
    kind = _palette_kind(param)
    if kind is not None:
        field = Field(default, title=title, description=help_text)
        return (Color if kind is IdKind.COLOR else Gradient), field
    # A switch, a choice or a whole number: as the node has it.
    own = copy.copy(param)
    own.default = default
    own.title = title
    own.metadata = [
        data
        for data in param.metadata
        if not isinstance(data, Choices) and data is not IS_PLAIN
    ]
    return param.annotation, own


def _field_of_effect(
    dial: Dial, setting: str, settings: PluginConfig
) -> tuple[object, object]:
    """As the effect has it, but always in sight: somebody chose to have it there."""
    param = type(settings).model_fields[setting]
    own = copy.copy(param)
    own.default = getattr(settings, setting)
    own.default_factory = None
    own.metadata = [
        replace(data, default=None, advanced=False, hidden=False, leads=False)
        if isinstance(data, InForms)
        else data
        for data in param.metadata
    ]
    if dial.label:
        own.title = dial.label
        own.metadata.append(InForms(title=dial.label))
    return param.annotation, own


def _palette_kind(param: FieldInfo) -> IdKind | None:
    for data in param.metadata:
        if isinstance(data, AfterValidator) and isinstance(data.func, PaletteSetting):
            return data.func.id_kind
    return None
