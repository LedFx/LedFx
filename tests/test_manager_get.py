"""Each manager's get takes the id alone: get(id) -> the object or None.

No default argument: a caller that wants a fallback says so with an
explicit check, so every lookup reads the same way (#2208)."""

import inspect

import pytest

from ledfx.devices import DeviceManager
from ledfx.effects import EffectRegistry
from ledfx.integrations import IntegrationManager
from ledfx.scenes import SceneManager
from ledfx.virtuals import VirtualManager

Manager = (
    VirtualManager | DeviceManager | EffectRegistry | IntegrationManager | SceneManager
)
MANAGERS: list[type[Manager]] = [
    VirtualManager,
    DeviceManager,
    EffectRegistry,
    IntegrationManager,
    SceneManager,
]


@pytest.mark.parametrize("manager", MANAGERS, ids=lambda manager: manager.__name__)
def test_get_takes_the_id_alone(manager: type[Manager]) -> None:
    parameters = list(inspect.signature(manager.get).parameters.values())
    assert len(parameters) == 2  # self and the id
    id_parameter = parameters[1]
    assert id_parameter.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert id_parameter.default is inspect.Parameter.empty
    assert id_parameter.annotation is str
