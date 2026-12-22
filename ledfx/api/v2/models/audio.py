"""v2 audio models."""

from typing import Self

from pydantic import BaseModel, ConfigDict

from ledfx.audio_inputs import InputKind, InputState, InputStatus, KnownInput

_CLOSED = ConfigDict(extra="forbid", frozen=True)


def _as_text(text: str) -> str:
    """text without half characters, which no JSON answer can hold: a name can
    be cut in the middle of an emoji."""
    return text.encode("utf-8", "replace").decode("utf-8")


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
            name=_as_text(audio_input.name),
            kind=kind,
            host_api=audio_input.host_api if kind == "system" else None,
            available=available,
        )


class AudioDevices(BaseModel):
    """The audio inputs, and what LedFx hears."""

    model_config = _CLOSED

    inputs: list[AudioDevice]
    chosen_id: str | None
    active_id: str | None
    state: InputState
    reason: str | None

    @classmethod
    def of(cls, status: InputStatus) -> Self:
        inputs = [AudioDevice.of(i, available=True) for i in status.inputs]
        if status.missing is not None:
            inputs.append(AudioDevice.of(status.missing, available=False))
        return cls(
            inputs=inputs,
            chosen_id=status.chosen_id,
            active_id=status.active_id,
            state=status.state,
            reason=None if status.reason is None else _as_text(status.reason),
        )
