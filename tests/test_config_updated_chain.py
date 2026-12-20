"""Every device's config_updated passes the config on with super(), so
each class in its hierarchy hears about a change once (Device.update_config
calls only the most derived one)."""

import importlib
import pkgutil
from unittest.mock import MagicMock, create_autospec, patch

import pytest

import ledfx.devices
from ledfx.devices import Device


class ReachedDevice(Exception):
    """Raised by the patched Device.config_updated: the chain got there."""


def class_name(cls: type[Device]) -> str:
    return cls.__name__


def device_classes() -> list[type[Device]]:
    """Every registered device class: importing a device module registers
    its classes."""
    for module in pkgutil.iter_modules(ledfx.devices.__path__):
        importlib.import_module(f"ledfx.devices.{module.name}")
    return sorted(Device.registry().values(), key=class_name)


@pytest.mark.parametrize("cls", device_classes(), ids=class_name)
def test_config_updated_reaches_device(cls: type[Device]) -> None:
    # A stand-in with the class's interface, not a built device: the chain
    # is all the test calls, and some devices open hardware in __init__.
    # super() accepts it, as it is an instance of cls (its __class__).
    device = create_autospec(cls, instance=True)
    config = MagicMock()
    with (
        patch.object(
            Device, "config_updated", autospec=True, side_effect=ReachedDevice
        ),
        pytest.raises(ReachedDevice),
    ):
        cls.config_updated(device, config)
