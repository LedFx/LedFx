"""v2 audio models."""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.api.v2.core.message import (
    WHICH_SENTENCE,
    MessageKey,
    message_key,
    without_half_characters,
)
from ledfx.audio_inputs import InputKind, InputState, InputStatus, KnownInput
from ledfx.effects.audio import name_for_people

_CLOSED = ConfigDict(extra="forbid", frozen=True)


class AudioDevice(BaseModel):
    """An audio input. host_api is the system's audio interface that lists it,
    such as "ALSA" or "Windows WASAPI", and null for the other kinds: a browser
    that sends its audio (web), a Sendspin server and a Snapcast server."""

    model_config = _CLOSED

    id: str
    name: str
    kind: InputKind
    host_api: str | None
    available: bool

    @classmethod
    def of(cls, audio_input: KnownInput, *, available: bool) -> Self:
        kind = audio_input.kind
        return cls(
            id=audio_input.id,
            name=without_half_characters(name_for_people(audio_input.full_name)),
            kind=kind,
            host_api=audio_input.host_api if kind == "system" else None,
            available=available,
        )


class AudioDevices(BaseModel):
    """The audio inputs, and what LedFx hears."""

    model_config = _CLOSED

    items: list[AudioDevice]
    chosen_id: str | None
    active_id: str | None
    state: InputState
    reason: str | None
    message: MessageKey | None = Field(description=WHICH_SENTENCE.format("reason"))
    beat_reason: str | None
    beat_reason_message: MessageKey | None = Field(
        description=WHICH_SENTENCE.format("beat_reason")
    )

    @classmethod
    def of(cls, status: InputStatus) -> Self:
        inputs = [AudioDevice.of(i, available=True) for i in status.inputs]
        if status.missing is not None:
            inputs.append(AudioDevice.of(status.missing, available=False))
        return cls(
            items=inputs,
            chosen_id=status.chosen_id,
            active_id=status.active_id,
            state=status.state,
            reason=None
            if status.reason is None
            else without_half_characters(str(status.reason)),
            message=message_key(status.reason),
            beat_reason=None if status.beat_reason is None else str(status.beat_reason),
            beat_reason_message=message_key(status.beat_reason),
        )
