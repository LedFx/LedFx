"""v2 models of effects that are being made."""

from collections.abc import Set as AbstractSet
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from ledfx.api.v2.core.message import WHICH_SENTENCE, MessageKey, message_key
from ledfx.api.v2.models.effects import DescriptionDocument, MissingPictures
from ledfx.api.v2.models.ids import SavedEffectIdParam, VirtualIdParam
from ledfx.api.v2.models.names import Name
from ledfx.api.v2.models.plugins import MAX_PIXEL, MAX_ROWS, TypeId
from ledfx.drafts import Draft, DraftSound, LightLost, loc_of_node
from ledfx.effect_builder.effect import Failure
from ledfx.effect_builder.pace import Pace
from ledfx.effect_builder.program import pictures_to_have
from ledfx.effect_builder.screen import Shape
from ledfx.messages import BadValue, Message

_CLOSED = ConfigDict(extra="forbid", frozen=True)

_OWN_SHAPE = (
    "What to draw it on while it is on no light, for subscribe_draft_preview. A light "
    "has its own. Without one it keeps that of the light it was on last"
)

# A browser wakes a tab in the background about once a minute.
Lease = Annotated[float, Field(ge=5, le=300)]

_SLOWED: dict[Pace, Literal["half_size", "half_rate"] | None] = {
    Pace.FULL: None,
    Pace.HALF_SIZE: "half_size",
    Pace.EVERY_SECOND_FRAME: "half_rate",
    Pace.HALF_RATE: "half_rate",
}


class DraftProblem(BaseModel):
    """Why a definition that passed the check can't be drawn, or not in its shape."""

    model_config = _CLOSED

    node: str | None = Field(description="The node that failed, if it was a single one")
    loc: list[str | int] = Field(
        description="Where that is, as an error of a refused definition has it"
    )
    msg: str
    message: MessageKey | None = Field(description=WHICH_SENTENCE.format("msg"))


class EffectDraftShape(BaseModel):
    """What a draft is drawn on."""

    model_config = _CLOSED

    pixel_count: int = Field(
        ge=1,
        le=MAX_PIXEL,
        description="Those after the last full row aren't drawn",
    )
    rows: int = Field(ge=1, le=MAX_ROWS, description="1 for a strip")

    @field_validator("rows")
    @classmethod
    def _no_more_rows_than_pixels(cls, rows: int, info: ValidationInfo) -> int:
        if rows > info.data.get("pixel_count", MAX_PIXEL):
            raise BadValue(
                Message("more_rows_than_pixels", "There can't be more rows than LEDs")
            )
        return rows

    @classmethod
    def of(cls, shape: Shape) -> Self:
        return cls(pixel_count=shape.pixel_count, rows=shape.rows)

    def as_shape(self) -> Shape:
        return Shape(self.pixel_count, self.rows)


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
        "frame. half_size: at half the width and height. half_rate: only every second "
        "frame, and also at half the size where that helps. It doesn't help a node of "
        "the type effect"
    )
    slowest_node: str | None = Field(
        description="The id of the node that takes the most time, while slowed isn't "
        "null. Null too until that is known"
    )
    virtual_id: str | None = Field(description="The light that shows it")
    light_lost: LightLost | None = Field(
        description="Why it no longer shows on its light, unless a request took it off"
    )
    shape: EffectDraftShape | None = Field(
        description="What it is drawn on now, as it hangs on the wall: that of its "
        "light. After that it keeps this shape, unless a request gave it another. "
        "Null when it has had neither, so it isn't drawn"
    )
    duration_s: float = Field(
        description="It ends this many seconds after the last PATCH that was accepted"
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
        return cls(
            id=draft.id,
            name=draft.name,
            effect_id=draft.effect_id,
            definition=dict(draft.description.document),
            revision=draft.revision,
            running_revision=status.revision,
            problem=_problem_of(draft, status.failure),
            missing_pictures=sorted(pictures_to_have(draft.description) & missing),
            slowed=_SLOWED[status.pace],
            slowest_node=status.slowest_node,
            virtual_id=draft.virtual_id,
            light_lost=draft.light_lost,
            shape=EffectDraftShape.of(draft.shape) if draft.shape else None,
            duration_s=draft.duration_s,
            sound=draft.effect.sound,
        )


def _problem_of(draft: Draft, failure: Failure | None) -> DraftProblem | None:
    if failure is not None:
        node, told = failure.node_id, failure.error
        loc = ["body", *loc_of_node(draft.description, node)]
    elif draft.virtual_id is None and draft.screen_problem is not None:
        node, told, loc = None, draft.screen_problem, ["body", "shape"]
    else:
        return None
    return DraftProblem(node=node, loc=loc, msg=str(told), message=message_key(told))


class EffectOnLight(BaseModel):
    """An effect that a light runs, or ran before."""

    model_config = _CLOSED

    virtual_id: VirtualIdParam
    type: TypeId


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
    shape: EffectDraftShape | None = Field(default=None, description=_OWN_SHAPE)
    as_on_light: EffectOnLight | None = Field(
        default=None,
        description="For a new effect that takes the place of this one: on that light, "
        "the draft and the effect that it is saved as have the settings that every "
        "effect has (brightness, flip, mirror, blur and the background) as this one "
        "has them there now, or had them last, wherever the draft is when it is "
        "saved. On another light they have their defaults",
    )


class EffectDraftUpdate(BaseModel):
    """PATCH /effect-drafts/{draft_id} (as Partial[EffectDraftUpdate]): any of these.
    An empty object only renews the draft."""

    model_config = _CLOSED

    definition: DescriptionDocument = Field(
        description="A new one takes the place of the whole one before. So send all "
        "of it: what POST /effect-drafts requires in it is required here too, even "
        "where this schema has it as optional"
    )
    name: Name | None
    duration_s: Lease
    sound: DraftSound
    virtual_id: VirtualIdParam | None = Field(
        description="The light to show it on, also one that it lost. Null for none"
    )
    shape: EffectDraftShape | None = Field(
        description="What to draw it on while it is on no light, for "
        "subscribe_draft_preview. Null: the one that it has, until a light gives it "
        "another"
    )

    @classmethod
    def of(cls, draft: Draft) -> Self:
        """The draft as a PATCH finds it. Without its definition: of that, nothing is
        left under a new one."""
        return cls.model_construct(
            definition={},
            name=draft.name,
            duration_s=draft.duration_s,
            sound=draft.effect.sound,
            virtual_id=draft.virtual_id,
            shape=EffectDraftShape.of(draft.shape) if draft.shape else None,
        )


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
