"""v2 integrations models: closed and bounded.

An integration is one of Integration_<type>, built per registered type, so a
client that looks at type knows the settings in config. One that LedFx could not
load is an IntegrationNotLoaded.
"""

from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field

from ledfx.api.v2.core.message import WHICH_SENTENCE, MessageKey, message_key
from ledfx.api.v2.models.jobs import Job
from ledfx.api.v2.models.plugins import (
    IntegrationConfigBody,
    IntegrationConfigPatchBody,
    Lazy,
    PluginNotLoaded,
    TypeId,
    loaded_models,
    loaded_or_not,
    secrets_set,
    shown_config,
)
from ledfx.api.v2.models.trouble import Trouble
from ledfx.integrations import Status
from ledfx.integrations.dmx_input import DMXInput
from ledfx.integrations.wled_audio_sync import (
    ChosenWled as KnownWled,
)
from ledfx.integrations.wled_audio_sync import (
    WledAudioSync,
    WledState,
)
from ledfx.wled_audio_reactive import SettingChange

if TYPE_CHECKING:
    from ledfx.integrations import Integration as IntegrationObject

_CLOSED = ConfigDict(extra="forbid", frozen=True)
# As in models/virtuals.py: built on first use, after the plugins have loaded.
_LAZY = ConfigDict(extra="forbid", frozen=True, defer_build=True)

IntegrationStatus = Literal["off", "connecting", "connected", "failed"]


class IntegrationCreate(BaseModel):
    """POST /integrations. LedFx makes the id."""

    model_config = _LAZY

    type: TypeId
    config: IntegrationConfigBody
    active: bool = Field(False, description="Whether to switch it on")


class IntegrationUpdate(BaseModel):
    """PATCH /integrations/{integration_id} (as Partial[IntegrationUpdate]): any
    of these."""

    model_config = _LAZY

    config: IntegrationConfigPatchBody
    active: bool
    dmx_paused: bool = Field(
        description="Only for a DMX input: whether its lights go on with their effects"
    )


class ChosenWled(BaseModel):
    """Whether one of the WLEDs that Sound for WLED sends to can follow the sound."""

    model_config = _CLOSED

    device_id: str
    state: WledState = Field(
        description="ready: nothing is known to be wrong. lit_by_ledfx: neither, but "
        "LedFx lights it, so its own effects don't show. off: AudioReactive is "
        "switched off in it. not_receiving: it is not set to receive. other_port: it "
        "listens on another port. not_hearing: its settings are right and it gets no "
        "sound, so it may need a restart. no_sound_effects: it has no AudioReactive. "
        "unknown_settings: LedFx doesn't know its version's settings. cannot_set_up: it "
        "needs changes, and LedFx can't make them without changing something else in "
        "it. For these two, reason says what a person has to choose in the WLED "
        "itself. locked: it needs changes, and takes none before somebody has entered "
        "its PIN. no_answer: it does not answer, or another WLED does at its address. "
        "restarting: LedFx sets it up now, and it can take some minutes until it can be "
        "reached again; changes is empty meanwhile. "
        "not_checked: LedFx has not looked yet, or the integration is off."
    )
    reason: str = Field(
        description="A sentence for people, in English, also when all is well. Show it "
        "as it is: the wording can change."
    )
    message: MessageKey | None = Field(description=WHICH_SENTENCE.format("reason"))
    lit_by_ledfx: bool = Field(
        description="Whether LedFx lights it, whatever its state: with a light that is "
        "on, or with a draft or a pad on one that is off. Its own effects don't show "
        "then"
    )
    changes: list[SettingChange] = Field(
        description="What POST …/devices/{device_id}/set-up would change in its "
        "settings before it restarts it. Show it first, and say that the restart ends "
        "what the WLED shows now. Empty when they are right, or not known"
    )
    set_up_job_id: str | None = Field(
        description="The last job that set up this WLED, running or ended, for GET "
        "/jobs/{job_id}. Also one that another integration started. Null when there was "
        "none since LedFx started, or once LedFx has forgotten it, which the websocket "
        "tells as the removal of that job"
    )

    @classmethod
    def of(cls, wled: KnownWled, set_up_job: Job | None) -> Self:
        return cls(
            device_id=wled.device_id,
            state=wled.state,
            reason=wled.reason,
            message=message_key(wled.told),
            lit_by_ledfx=wled.lit_by_ledfx,
            changes=list(wled.changes),
            set_up_job_id=None if set_up_job is None else set_up_job.id,
        )


class WledEffectUpdate(BaseModel):
    """PATCH /integrations/{integration_id}/devices/{device_id}/wled-effect: another
    effect for one segment. Both numbers are WLED's own, from the GET."""

    model_config = _CLOSED

    segment_id: int = Field(ge=0, le=255)
    wled_effect_id: int = Field(ge=0, le=255)


class IntegrationBase(BaseModel):
    """What every loaded integration has, besides its type and its config."""

    model_config = _CLOSED

    id: str
    name: str
    available: Literal[True] = Field(
        description="False for one that LedFx could not load (IntegrationNotLoaded)"
    )
    active: bool = Field(description="Whether the integration is switched on")
    status: IntegrationStatus = Field(
        description="off: active is false. connecting: it goes on trying, also "
        "after a failure (trouble then says which). connected: it works; a DMX "
        "input listens, and Spotify needs no connection. failed: it gave up, until "
        "it is switched off and on again or its settings change."
    )
    trouble: Trouble | None = Field(
        description="Why the integration is not connected, and since when. Always "
        "there when status is failed. Null until something has failed, while it is "
        "connected, and while it is switched off."
    )
    secrets_set: list[str] = Field(
        description="The names of the secret settings that have a value. config "
        "never has a secret: to change one, send it; to clear it, send null."
    )
    dmx_paused: bool | None = Field(
        description="Whether a DMX input is paused: it goes on listening, and its "
        "lights go on with their effects. Null for every other type."
    )
    devices: list[ChosenWled] | None = Field(
        description="The WLEDs that Sound for WLED sends to, in the order of its "
        "device_ids: empty when it sends to all in the network. Null for every other "
        "type."
    )


class IntegrationNotLoaded(PluginNotLoaded):
    """A stored integration that LedFx could not load: its type is not there any
    more, or its settings are unusable. LedFx can't tell which of its settings
    are secret, so it shows none. It can only be shown and deleted."""


if TYPE_CHECKING:
    Integration = BaseModel
else:
    Integration = Annotated[
        object,
        Lazy(
            partial(loaded_or_not, "integration", IntegrationBase, IntegrationNotLoaded)
        ),
    ]


def _status_of(integration: "IntegrationObject") -> IntegrationStatus:
    if not integration.active:
        return "off"  # also while its connection still closes
    if integration.status is Status.CONNECTED:
        return "connected"
    # Without a trouble it did not give up: LedFx has not started it yet.
    if integration.status is Status.DISCONNECTED and integration.trouble is not None:
        return "failed"
    return "connecting"


def shown_integration(
    integration: "IntegrationObject", set_up_job_of: Callable[[str], Job | None]
) -> Integration:
    """set_up_job_of gives the last job that set up a WLED, by its device's id."""
    config = integration.config.as_dict(mode="json")
    return loaded_models("integration", IntegrationBase)[
        integration.type
    ].model_construct(
        id=integration.id,
        name=integration.name,
        available=True,
        type=integration.type,
        config=shown_config("integration", integration.type, config),
        active=integration.active,
        status=_status_of(integration),
        trouble=Trouble.of(integration.trouble),
        secrets_set=secrets_set("integration", integration.type, integration.config),
        dmx_paused=integration.paused if isinstance(integration, DMXInput) else None,
        devices=[
            ChosenWled.of(wled, set_up_job_of(wled.device_id))
            for wled in integration.chosen_wleds()
        ]
        if isinstance(integration, WledAudioSync)
        else None,
    )
