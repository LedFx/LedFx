"""v2 models of the effects that people build and save."""

from typing import TYPE_CHECKING, Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.api.v2.models.effect_nodes import EffectDescription
from ledfx.api.v2.models.palette import EntryName
from ledfx.api.v2.models.plugins import ObjectDocumentedAs
from ledfx.effect_builder.node_types import Suits
from ledfx.effect_builder.recipes import Recipe
from ledfx.saved_effects import HolderKind, SavedChange, SavedEntry

_CLOSED = ConfigDict(extra="forbid", frozen=True)


if TYPE_CHECKING:
    DescriptionDocument = dict[str, object]
else:
    # A document stays as it was sent, so it is not read into the model.
    DescriptionDocument = Annotated[
        dict[str, object], ObjectDocumentedAs(lambda: EffectDescription)
    ]


class DefinitionProblem(BaseModel):
    """What is wrong in a definition, and where in it."""

    model_config = _CLOSED

    loc: list[str | int]
    msg: str
    type: str


class _Saved(BaseModel):
    model_config = _CLOSED

    id: str = Field(description="Its effect type, for lights, scenes and presets")
    name: str


class EffectDefinition(_Saved):
    """An effect that somebody built and saved."""

    definition: DescriptionDocument = Field(description="As it was sent")
    available: Literal[True] = Field(description="Lights can run it")


class UnavailableEffectDefinition(_Saved):
    """A saved effect that no light can run: a newer LedFx made it, say."""

    definition: dict[str, object] = Field(description="As it was stored")
    available: Literal[False]
    problems: list[DefinitionProblem] = Field(description="Why it is not available")


class SettingsHolder(BaseModel):
    """Something with settings for a saved effect."""

    model_config = _CLOSED

    kind: HolderKind
    id: str


class ChangedEffectDefinition(EffectDefinition):
    """A saved effect after a change."""

    adjusted: list[SettingsHolder] = Field(
        description="The virtuals, scenes and presets that had a value for a dial "
        "that is gone, or one out of its new range. LedFx took it out or brought it "
        "into the range"
    )


AnyEffectDefinition = EffectDefinition | UnavailableEffectDefinition


def shown_definition(entry: SavedEntry) -> AnyEffectDefinition:
    if entry.problems:
        return UnavailableEffectDefinition(
            id=entry.id,
            name=entry.name,
            definition=dict(entry.document),
            available=False,
            problems=[
                DefinitionProblem(loc=list(p.loc), msg=p.message, type=p.kind)
                for p in entry.problems
            ],
        )
    return EffectDefinition(
        id=entry.id, name=entry.name, definition=dict(entry.document), available=True
    )


def shown_change(
    change: SavedChange,
) -> ChangedEffectDefinition | UnavailableEffectDefinition:
    shown = shown_definition(change.entry)
    if isinstance(shown, UnavailableEffectDefinition):
        return shown
    adjusted = [SettingsHolder(kind=h.kind, id=h.id) for h in change.adjusted]
    return ChangedEffectDefinition(
        id=shown.id,
        name=shown.name,
        definition=shown.definition,
        available=True,
        adjusted=adjusted,
    )


class EffectRecipe(BaseModel):
    """A ready-made effect to start from. Save a copy of its definition to use
    it."""

    model_config = _CLOSED

    id: str = Field(description="Stays the same in every version of LedFx")
    name: str
    help: str = Field(description="One line about it")
    suits: Suits = Field(description="The lights it looks best on")
    definition: DescriptionDocument

    @classmethod
    def of(cls, recipe: Recipe) -> Self:
        return cls(
            id=recipe.id,
            name=recipe.name,
            help=recipe.help,
            suits=recipe.suits,
            definition=dict(recipe.definition),
        )


class EffectDefinitionBody(BaseModel):
    """POST /effect-definitions and PUT /effect-definitions/{effect_id}."""

    model_config = _CLOSED

    name: EntryName
    definition: DescriptionDocument


class DefinitionToCheck(BaseModel):
    """POST /effect-definitions/validate."""

    model_config = _CLOSED

    definition: DescriptionDocument
