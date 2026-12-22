"""v2 integrations models: closed and bounded.

An integration is one of Integration_<type>, built per registered type, so a
client that looks at type knows the settings in config. One that LedFx could not
load is an IntegrationNotLoaded.
"""

from functools import partial
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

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


def shown_integration(integration: "IntegrationObject") -> Integration:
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
    )
