"""v2 models of effects that are being made."""

from collections.abc import Set as AbstractSet
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.api.v2.core.message import WHICH_SENTENCE, MessageKey, message_key
from ledfx.api.v2.models.effect_definitions import DescriptionDocument, MissingPictures
from ledfx.api.v2.models.ids import SavedEffectIdParam, VirtualIdParam
from ledfx.api.v2.models.names import Name
from ledfx.drafts import Draft, DraftSound, LightLost, loc_of_node
from ledfx.effect_builder.pace import Pace
from ledfx.effect_builder.program import picture_srcs

_CLOSED = ConfigDict(extra="forbid", frozen=True)

# A browser wakes a tab in the background about once a minute.
Lease = Annotated[float, Field(ge=5, le=300)]

_SLOWED: dict[Pace, Literal["half_size", "half_rate"] | None] = {
    Pace.FULL: None,
    Pace.HALF_SIZE: "half_size",
    Pace.HALF_RATE: "half_rate",
}


class DraftProblem(BaseModel):
    """Why a definition that passed the check can't be drawn."""

    model_config = _CLOSED

    node: str | None = Field(description="The node that failed, if it was a single one")
    loc: list[str | int] = Field(
        description="Where that is, as an error of a refused definition has it"
    )
    msg: str
    message: MessageKey | None = Field(description=WHICH_SENTENCE.format("msg"))


class EffectDraft(BaseModel):
    """An effect that is being made, and how it runs."""

    model_config = _CLOSED

    id: str
    name: str | None
    effect_id: str | None = Field(description="The saved effect that it is to change")
    definition: DescriptionDocument = Field(description="As it was sent last")
    revision: int = Field(description="Goes up with each definition that is taken")
    running_revision: int = Field(
        description="Lower than revision when the last definition can't be drawn: "
        "then the one before is shown again"
    )
    problem: DraftProblem | None
    missing_pictures: MissingPictures
    slowed: Literal["half_size", "half_rate"] | None = Field(
        description="How it is drawn to stay within the time that its light has for a "
        "frame: at half the width and height, and then only every second frame too"
    )
    virtual_id: str | None = Field(description="The light that shows it")
    light_lost: LightLost | None = Field(
        description="Why it no longer shows on its light, unless a request took it off"
    )
    duration_s: float = Field(
        description="It ends this many seconds after the last PUT that was accepted"
    )
    sound: DraftSound = Field(
        description="live: the sound that every effect hears. test: a made-up beat of "
        "120 a minute, which only this draft hears"
    )

    @classmethod
    def of(cls, draft: Draft, missing: AbstractSet[str]) -> Self:
        """missing has the pictures that LedFx doesn't have, of this draft or of
        more."""
        status = draft.effect.status
        failure = status.failure
        return cls(
            id=draft.id,
            name=draft.name,
            effect_id=draft.effect_id,
            definition=dict(draft.description.document),
            revision=draft.revision,
            running_revision=status.revision,
            problem=DraftProblem(
                node=failure.node_id,
                loc=["body", *loc_of_node(draft.description, failure.node_id)],
                msg=str(failure.error),
                message=message_key(failure.error),
            )
            if failure is not None
            else None,
            missing_pictures=sorted(picture_srcs(draft.description) & missing),
            slowed=_SLOWED[status.pace],
            virtual_id=draft.virtual_id,
            light_lost=draft.light_lost,
            duration_s=draft.duration_s,
            sound=draft.effect.sound,
        )


class EffectDraftCreate(BaseModel):
    """POST /effect-drafts."""

    model_config = _CLOSED

    definition: DescriptionDocument
    virtual_id: VirtualIdParam | None = Field(
        default=None, description="The light to show it on"
    )
    name: Name | None = None
    effect_id: SavedEffectIdParam | None = Field(
        default=None,
        description="The saved effect that it is to change. On a light that runs it, "
        "the draft goes on from where that is",
    )
    duration_s: Lease = 60
    sound: DraftSound = Field(
        default=DraftSound.LIVE,
        description="test: a made-up beat, for when no music plays",
    )


class EffectDraftChange(BaseModel):
    """PUT /effect-drafts/{draft_id}. Without anything, it renews the draft."""

    model_config = _CLOSED

    definition: DescriptionDocument | None = None
    name: Name | None = None
    duration_s: Lease | None = None
    sound: DraftSound | None = None


class EffectDraftOutput(BaseModel):
    """PUT /effect-drafts/{draft_id}/output."""

    model_config = _CLOSED

    virtual_id: VirtualIdParam | None = Field(description="Null for no light")


class EffectDraftSave(BaseModel):
    """POST /effect-drafts/{draft_id}/save."""

    model_config = _CLOSED

    effect_id: SavedEffectIdParam | None = Field(
        default=None, description="The saved effect to change. Null for a new one"
    )
    name: Name | None = Field(
        default=None,
        description="A new effect needs one. A saved one keeps its own without it",
    )
