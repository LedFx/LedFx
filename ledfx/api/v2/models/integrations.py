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
from ledfx.integrations.dmx_input import DMXInput

if TYPE_CHECKING:
    from ledfx.integrations import Integration as IntegrationObject

_CLOSED = ConfigDict(extra="forbid", frozen=True)
# As in models/virtuals.py: built on first use, after the plugins have loaded.
_LAZY = ConfigDict(extra="forbid", frozen=True, defer_build=True)

# The names of ledfx.integrations.Status.
ConnectionStatus = Literal["disconnected", "connected", "disconnecting", "connecting"]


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


class _LoadedIntegration(BaseModel):
    """What every loaded integration has, besides its type and its config."""

    model_config = _CLOSED

    id: str
    name: str
    active: bool = Field(description="Whether the integration is switched on")
    status: ConnectionStatus = Field(
        description="How its connection is. One that is switched on and connecting "
        "keeps trying; one that is switched on and disconnected gave up, until it "
        "is switched off and on again."
    )
    trouble: Trouble | None = Field(
        description="Why the integration is not connected, and since when. Null "
        "until something has failed, while it is connected, and while it is "
        "switched off."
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
            partial(
                loaded_or_not, "integration", _LoadedIntegration, IntegrationNotLoaded
            )
        ),
    ]


def shown_integration(integration: "IntegrationObject") -> Integration:
    config = integration.config.as_dict(mode="json")
    return loaded_models("integration", _LoadedIntegration)[
        integration.type
    ].model_construct(
        id=integration.id,
        name=integration.name,
        type=integration.type,
        config=shown_config("integration", integration.type, config),
        active=integration.active,
        status=integration.status.name.lower(),
        trouble=Trouble.of(integration.trouble),
        secrets_set=secrets_set(integration.config),
        dmx_paused=integration.paused if isinstance(integration, DMXInput) else None,
    )
