"""The node types that a definition can use, for a client's forms.

All of it comes from the node types themselves, which also check a definition
and draw it.
"""

from collections.abc import Sequence
from functools import cache
from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.api.v2.models.schemas import ObjectSchema, schema_of
from ledfx.effect_builder.node_types import NODE_TYPES, Inputs, NodeType, Suits
from ledfx.effect_builder.sources import SOURCES, Source, SourceKind, SourceName

_CLOSED = ConfigDict(extra="forbid", frozen=True)


class NodeInput(BaseModel):
    """A place for the id of another node, whose image this one uses."""

    model_config = _CLOSED

    id: str
    name: str
    help: str = Field(description="One line about it")
    required: bool

    @classmethod
    def all_of(cls, inputs: type[Inputs]) -> list[Self]:
        return [
            cls(
                id=name,
                name=field.title or name,
                help=field.description or "",
                required=field.is_required(),
            )
            for name, field in inputs.model_fields.items()
        ]


class EffectNodeType(BaseModel):
    """A type of node."""

    model_config = _CLOSED

    type: str
    name: str
    help: str = Field(description="One line about it")
    suits: Suits = Field(description="The lights it looks best on")
    inputs: Sequence[NodeInput] = Field(
        description="Empty for a type that draws an image of its own"
    )
    json_schema: ObjectSchema = Field(
        alias="schema",
        description="The params, as JSON Schema (draft 2020-12). A node that leaves "
        "one out has its default. A number shows its plain value; x-ledfx-varies says "
        "whether it can also follow the sound or be a formula",
    )

    @classmethod
    def of(cls, type_id: str, node_type: NodeType) -> Self:
        schema = schema_of(node_type.params)
        schema["title"] = node_type.label
        return cls(
            type=type_id,
            name=node_type.label,
            help=node_type.help,
            suits=node_type.suits,
            inputs=NodeInput.all_of(node_type.inputs),
            schema=schema,
        )


class SoundSource(BaseModel):
    """Something in the sound that a number can follow, and a formula can use."""

    model_config = _CLOSED

    id: SourceName
    name: str
    help: str = Field(description="One line about it")
    kind: SourceKind = Field(
        description="level: from 0 to 1 all the time. ramp: from 0 to 1, and again "
        "from 0. hit: 1 at a moment, and then it falls"
    )
    rise_ms: float = Field(description="What a follow that gives none gets")
    fall_ms: float = Field(description="What a follow that gives none gets")

    @classmethod
    def of(cls, source_id: SourceName, source: Source) -> Self:
        return cls(
            id=source_id,
            name=source.label,
            help=source.help,
            kind=source.kind,
            rise_ms=source.rise_ms,
            fall_ms=source.fall_ms,
        )


class EffectNodeTypes(BaseModel):
    """What a definition can be made of."""

    model_config = _CLOSED

    nodes: Sequence[EffectNodeType]
    sources: Sequence[SoundSource]


@cache
def effect_node_types() -> EffectNodeTypes:
    return EffectNodeTypes(
        nodes=[EffectNodeType.of(*item) for item in NODE_TYPES.items()],
        sources=[SoundSource.of(*item) for item in SOURCES.items()],
    )
