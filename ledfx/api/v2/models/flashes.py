"""v2 models of flashes."""

from datetime import UTC, datetime, timedelta
from typing import Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from ledfx.api.v2.models.virtuals import ColorStr, Fraction, Millis, VirtualIds
from ledfx.configuration.models import OneshotParams
from ledfx.flashes import RunningFlash

_CLOSED = ConfigDict(extra="forbid", frozen=True)


class FlashCreate(BaseModel):
    """POST /flashes: it comes up, is held, and fades out."""

    model_config = _CLOSED

    color: ColorStr = "#ffffff"
    ramp_ms: Millis = 0
    hold_ms: Millis = 0
    fade_ms: Millis = 0
    brightness: Fraction = 1.0
    virtual_ids: VirtualIds | None = Field(None, description="null: every light")

    def params(self) -> OneshotParams:
        return OneshotParams(
            color=self.color,
            ramp_ms=self.ramp_ms,
            hold_ms=self.hold_ms,
            fade_ms=self.fade_ms,
            brightness=self.brightness,
        )


class FlashUpdate(BaseModel):
    """PATCH /flashes/{flash_id}."""

    model_config = _CLOSED

    hold_ms: Millis = Field(
        description="Counts from now. 0: it fades out now, from where it is"
    )


class Flash(BaseModel):
    """A colour over what the lights show."""

    model_config = _CLOSED

    id: str
    color: str
    brightness: float
    virtual_ids: list[str] = Field(
        description="The lights that took it: those that were on when it started"
    )
    ends_at: AwareDatetime = Field(
        description="When it has faded out, unless it is held longer"
    )

    @classmethod
    def of(cls, flash: RunningFlash) -> Self:
        return cls(
            id=flash.id,
            color=flash.params.color,
            brightness=flash.params.brightness,
            virtual_ids=list(flash.on_lights),
            ends_at=datetime.now(UTC) + timedelta(seconds=flash.times.ends_in()),
        )
