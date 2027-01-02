"""The definition of a built effect, for the API's documents.

LedFx reads a definition with read_description, which finds everything wrong with
it at once. These models only say what one looks like, made from the same node
types.
"""

import copy
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Union, cast

from pydantic import BaseModel, ConfigDict, Field, create_model
from pydantic.config import JsonDict
from pydantic.fields import FieldInfo

from ledfx.api.v2.models.plugins import EffectConfigBody, TypeId, literal_of
from ledfx.configuration.jsonshape import as_dict
from ledfx.effect_builder.description import MAX_DIALS, MAX_NODES, VERSION
from ledfx.effect_builder.description import Dial as EngineDial
from ledfx.effect_builder.node_types import (
    NODE_TYPES,
    EffectParams,
    NodeId,
    NodeType,
    Params,
)
from ledfx.effect_builder.parameters import X_VARIES, Number, Varies, number_of
from ledfx.effect_builder.sources import SourceName


def _without_defaults(schema: JsonDict) -> None:
    """An answer has a definition as it was sent. A default would promise a client
    that the property is always there."""
    for shown in as_dict(schema.get("properties")).values():
        as_dict(shown).pop("default", None)


_CLOSED = ConfigDict(extra="forbid", frozen=True, json_schema_extra=_without_defaults)
_Milliseconds = Annotated[float, Field(ge=0, le=10_000)]
_NUMBERS = [
    number
    for node_type in NODE_TYPES.values()
    for field in node_type.params.model_fields.values()
    if (number := number_of(field)) is not None
]
# Each setting has a range of its own. These are the ends of the widest.
_InSomeRange = Annotated[
    float,
    Field(
        ge=min(number.lowest for number in _NUMBERS),
        le=max(number.highest for number in _NUMBERS),
    ),
]
_PlainValue = Annotated[
    _InSomeRange | None, Field(description="The plain value to go back to. Not drawn")
]


class FollowsSound(BaseModel):
    """A number that follows the sound, both ends within the setting's range."""

    model_config = _CLOSED

    follow: SourceName
    from_: _InSomeRange = Field(alias="from", description="When there is no sound")
    to: _InSomeRange = Field(description="When it is loudest")
    rise_ms: _Milliseconds | None = Field(None, description="null: suits the source")
    fall_ms: _Milliseconds | None = Field(None, description="null: suits the source")
    value: _PlainValue = None


class ByFormula(BaseModel):
    """A number that a formula works out, as in "0.5 + bass * wave(t)"."""

    model_config = _CLOSED

    formula: str = Field(max_length=500)
    value: _PlainValue = None


class EffectInLayer(BaseModel):
    """An effect that comes with LedFx: one with usable_as_layer in GET /schemas/effect.
    Settings left out have their defaults."""

    model_config = _CLOSED

    type: TypeId
    config: EffectConfigBody = Field(default_factory=dict)


def _number(field: FieldInfo, number: Number) -> tuple[object, object]:
    plain = Annotated[float, Field(ge=number.lowest, le=number.highest)]
    is_plain = number.varies is Varies.NEVER
    return (
        plain if is_plain else plain | FollowsSound | ByFormula,
        Field(
            field.default,
            title=field.title,
            description=field.description,
            json_schema_extra={X_VARIES: str(number.varies)},
        ),
    )


def _params_model(type_id: str, params: type[Params]) -> type[BaseModel]:
    fields: dict[str, tuple[object, object]] = {}
    for name, field in params.model_fields.items():
        number = number_of(field)
        if params is EffectParams:
            fields[name] = EffectInLayer | None, copy.copy(field)
        elif number is None:
            fields[name] = field.annotation, copy.copy(field)
        else:
            fields[name] = _number(field, number)
    return _model(f"EffectNodeParams_{type_id}", None, fields)


def _documented(part: type[BaseModel]) -> type[BaseModel]:
    """part of a definition as the engine reads it, under its own name."""
    build = cast("Callable[..., type[BaseModel]]", create_model)
    return build(
        part.__name__,
        __base__=part,
        __doc__=part.__doc__,
        __cls_kwargs__={"json_schema_extra": _without_defaults},
    )


def _node_model(type_id: str, node_type: NodeType) -> type[BaseModel]:
    params = _params_model(type_id, node_type.params)
    inputs_model = _INPUTS[node_type.inputs]
    needs_inputs = any(f.is_required() for f in node_type.inputs.model_fields.values())
    inputs = Field() if needs_inputs else Field(default_factory=inputs_model)
    return _model(
        f"EffectNode_{type_id}",
        node_type.help,
        {
            "id": (NodeId, Field()),
            "type": (literal_of(type_id), Field()),
            "name": (
                Annotated[str, Field(max_length=64)] | None,
                Field(None, description="For people"),
            ),
            "params": (params, Field(default_factory=params)),
            "inputs": (inputs_model, inputs),
        },
    )


def _model(
    name: str, doc: str | None, fields: dict[str, tuple[object, object]]
) -> type[BaseModel]:
    # create_model's overloads can't take fields built at runtime
    build = cast("Callable[..., type[BaseModel]]", create_model)
    return build(name, __config__=_CLOSED, __doc__=doc, **fields)


_INPUTS = {kind: _documented(kind) for kind in {t.inputs for t in NODE_TYPES.values()}}

if TYPE_CHECKING:
    Dial = EngineDial
    EffectNode = BaseModel
else:
    Dial = _documented(EngineDial)
    EffectNode = Annotated[
        Union[tuple(_node_model(*item) for item in NODE_TYPES.items())],  # noqa: UP007 - built at run time
        Field(discriminator="type"),
    ]


class EffectDescription(BaseModel):
    """What a built effect is made of: nodes that draw images and lay them over
    each other."""

    model_config = _CLOSED

    version: int = Field(ge=1, le=VERSION)
    nodes: list[EffectNode] = Field(max_length=MAX_NODES)
    output: NodeId | None = Field(
        description="The node whose image the lights show. null: they stay dark"
    )
    dials: list[Dial] = Field(
        default_factory=list[Dial],
        max_length=MAX_DIALS,
        description="The settings of nodes that the effect shows as its own",
    )
