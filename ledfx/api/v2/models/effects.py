"""v2 models of the effects: those that come with LedFx, and those that people
build and save."""

from collections.abc import Set as AbstractSet
from typing import TYPE_CHECKING, Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.api.v2.core.message import as_params
from ledfx.api.v2.models.effect_nodes import EffectDescription
from ledfx.api.v2.models.names import Name
from ledfx.api.v2.models.plugins import ObjectDocumentedAs
from ledfx.effect_builder.node_types import Suits
from ledfx.effect_builder.recipes import Recipe
from ledfx.effects import Effect
from ledfx.messages import MessageValue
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
    msg: str = Field(
        description="What is wrong, for people, in English. Its wording can change"
    )
    type: str = Field(
        description="What is wrong, for programs. A later LedFx can add types"
    )
    params: dict[str, MessageValue] = Field(
        description="The values in msg by name, such as the limit"
    )


class _Effect(BaseModel):
    model_config = _CLOSED

    id: str = Field(description="Its effect type, for lights, scenes and presets")
    name: str


class BuiltinEffect(_Effect):
    """An effect that comes with LedFx. It can't change, and has no definition."""

    builtin: Literal[True]
    available: Literal[True]

    @classmethod
    def of(cls, type_id: str, effect: type[Effect]) -> Self:
        return cls(id=type_id, name=effect.NAME, builtin=True, available=True)


class _Saved(_Effect):
    builtin: Literal[False] = Field(description="Somebody built it")


MissingPictures = Annotated[
    list[str],
    Field(
        description="The pictures in the definition that LedFx doesn't have now, such "
        "as one that was deleted. Lights show nothing in their place. One that is "
        "uploaded shows when the effect is set, or the draft sent, again"
    ),
]


class SavedEffect(_Saved):
    """An effect that somebody built and saved."""

    definition: DescriptionDocument = Field(description="As it was sent")
    available: Literal[True] = Field(description="Lights can run it")
    missing_pictures: MissingPictures


class UnavailableEffect(_Saved):
    """A saved effect that no light can run: a newer LedFx made it, say."""

    definition: dict[str, object] = Field(description="As it was stored")
    available: Literal[False]
    problems: list[DefinitionProblem] = Field(description="Why it is not available")


class SettingsHolder(BaseModel):
    """Something with settings for a saved effect."""

    model_config = _CLOSED

    kind: HolderKind
    id: str


class ChangedEffect(SavedEffect):
    """A saved effect after a change."""

    adjusted: list[SettingsHolder] = Field(
        description="The virtuals, scenes and presets that had a value for a dial "
        "that is gone, or one out of its new range. LedFx took it out or brought it "
        "into the range"
    )


AnySavedEffect = SavedEffect | UnavailableEffect
AnyEffect = BuiltinEffect | AnySavedEffect


def shown_saved(entry: SavedEntry, missing: AbstractSet[str]) -> AnySavedEffect:
    """missing has the pictures that LedFx doesn't have, of this entry or of more."""
    if entry.problems:
        return UnavailableEffect(
            id=entry.id,
            name=entry.name,
            builtin=False,
            definition=dict(entry.document),
            available=False,
            problems=[
                DefinitionProblem(
                    loc=list(p.loc),
                    msg=p.message,
                    type=p.kind,
                    params=as_params(p.params),
                )
                for p in entry.problems
            ],
        )
    return SavedEffect(
        id=entry.id,
        name=entry.name,
        builtin=False,
        definition=dict(entry.document),
        available=True,
        missing_pictures=sorted(entry.pictures & missing),
    )


def shown_change(
    change: SavedChange, missing: AbstractSet[str]
) -> ChangedEffect | UnavailableEffect:
    shown = shown_saved(change.entry, missing)
    if isinstance(shown, UnavailableEffect):
        return shown
    adjusted = [SettingsHolder(kind=h.kind, id=h.id) for h in change.adjusted]
    return ChangedEffect(
        id=shown.id,
        name=shown.name,
        builtin=False,
        definition=shown.definition,
        available=True,
        missing_pictures=shown.missing_pictures,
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


class EffectBody(BaseModel):
    """POST /effects and PUT /effects/{effect_id}."""

    model_config = _CLOSED

    name: Name
    definition: DescriptionDocument


class DefinitionToCheck(BaseModel):
    """POST /effects/validate."""

    model_config = _CLOSED

    definition: DescriptionDocument
