"""Device.update_config tells a device about its new config once, through
config_updated, and each override passes it on with super(): every class
in the hierarchy hears about it exactly once, however deep the hierarchy."""

from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray
from pydantic import Field
from typing_extensions import override

from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.devices import Device
from ledfx.utils import BaseRegistry


@BaseRegistry.no_registration
class GrandparentDevice(Device):
    class Config(Device.Config):
        pixel_count: int = Field(1, ge=1)

    config = TypedConfig(Config)

    def __init__(self, ledfx: MagicMock, config: PluginConfig) -> None:
        super().__init__(ledfx, config)
        self.heard: list[str] = []

    @override
    def config_updated(self, config: PluginConfig) -> None:
        super().config_updated(config)
        self.heard.append("grandparent")

    @override
    def flush(self, data: NDArray[np.generic]) -> None:
        pass


@BaseRegistry.no_registration
class ParentDevice(GrandparentDevice):
    @override
    def config_updated(self, config: PluginConfig) -> None:
        super().config_updated(config)
        self.heard.append("parent")


@BaseRegistry.no_registration
class ChildDevice(ParentDevice):
    @override
    def config_updated(self, config: PluginConfig) -> None:
        super().config_updated(config)
        self.heard.append("child")


@BaseRegistry.no_registration
class ChildWithoutOverride(ParentDevice):
    pass


def make(device_class: type[GrandparentDevice]) -> GrandparentDevice:
    config = device_class.Config.model_validate({"name": "device"})
    return device_class(MagicMock(), config)


def test_every_class_in_a_three_level_hierarchy_hears_once() -> None:
    device = make(ChildDevice)
    device.update_config({"pixel_count": 2})
    assert device.heard == ["grandparent", "parent", "child"]


def test_a_class_without_an_override_inherits_its_parents() -> None:
    device = make(ChildWithoutOverride)
    device.update_config({"pixel_count": 2})
    assert device.heard == ["grandparent", "parent"]


@BaseRegistry.no_registration
class FailingChildDevice(ParentDevice):
    @override
    def config_updated(self, config: PluginConfig) -> None:
        super().config_updated(config)
        raise ValueError("rejected")


def test_a_failed_config_updated_keeps_the_running_config() -> None:
    device = make(FailingChildDevice)
    running = device.config
    with pytest.raises(ValueError, match="rejected"):
        device.update_config({"pixel_count": 2})
    assert device.config is running
    assert device.heard == ["grandparent", "parent"]
