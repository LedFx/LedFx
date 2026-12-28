"""Every config_updated of a device or an effect passes the config on with
super(), so each class in its hierarchy hears about a change once
(Device.update_config and Effect.update_config call only the most derived one)."""

import importlib
import pkgutil
from collections.abc import Iterator
from unittest.mock import MagicMock, create_autospec, patch

import numpy as np
import pytest
from numpy.typing import NDArray

import ledfx.devices
import ledfx.effects
from ledfx.devices import Device, MatrixShape
from ledfx.effect_builder.saved_type import SavedEffect
from ledfx.effects import Effect
from ledfx.effects.gradient import GradientEffect
from ledfx.effects.number import Number
from ledfx.effects.texter2d import Texter2d
from ledfx.effects.twod import Twod
from tests.test_utilities.fake_ledfx import fake_ledfx


class ReachedTheBase(Exception):
    """Raised by the patched config_updated of the base: the chain got there."""


def class_name(cls: type[Device] | type[Effect]) -> str:
    return f"{cls.__module__.rpartition('.')[2]}.{cls.__name__}"


def device_classes() -> list[type[Device]]:
    """Every registered device class: importing a device module registers
    its classes."""
    for module in pkgutil.iter_modules(ledfx.devices.__path__):
        importlib.import_module(f"ledfx.devices.{module.name}")
    return sorted(Device.registry().values(), key=class_name)


def effect_classes() -> list[type[Effect]]:
    """Every registered effect class, and that of the effects people build."""
    for module in pkgutil.iter_modules(ledfx.effects.__path__):
        importlib.import_module(f"ledfx.effects.{module.name}")
    return sorted([*Effect.registry().values(), SavedEffect], key=class_name)


@pytest.mark.parametrize("cls", device_classes(), ids=class_name)
def test_config_updated_reaches_device(cls: type[Device]) -> None:
    # A stand-in with the class's interface, not a built device: the chain
    # is all the test calls, and some devices open hardware in __init__.
    # super() accepts it, as it is an instance of cls (its __class__).
    device = create_autospec(cls, instance=True)
    config = MagicMock()
    with (
        patch.object(
            Device, "config_updated", autospec=True, side_effect=ReachedTheBase
        ),
        pytest.raises(ReachedTheBase),
    ):
        cls.config_updated(device, config)


@pytest.mark.parametrize("cls", effect_classes(), ids=class_name)
def test_config_updated_reaches_effect(cls: type[Effect]) -> None:
    effect = create_autospec(cls, instance=True)
    config = MagicMock()
    with (
        patch.object(
            Effect, "config_updated", autospec=True, side_effect=ReachedTheBase
        ),
        pytest.raises(ReachedTheBase),
    ):
        cls.config_updated(effect, config)


@pytest.fixture
def number() -> Iterator[Number]:
    core = fake_ledfx()
    core.audio_service = MagicMock()
    effect = Number(core, {"gradient_roll": 5})
    matrix = MagicMock(
        pixel_count=64, effective_pixel_count=64, shape=MatrixShape(8, 8)
    )
    effect.activate(matrix)
    yield effect
    effect._deactivate()


@pytest.mark.parametrize("cls", [Number, Texter2d, Twod, GradientEffect])
def test_each_class_of_an_effect_hears_of_a_change_once(
    cls: type[Effect], number: Number
) -> None:
    own = cls.config_updated
    with patch.object(cls, "config_updated", autospec=True, side_effect=own) as hears:
        number.update_config({"brightness": 0.5})
    hears.assert_called_once()


def test_the_gradient_of_number_is_whole_again_once_it_stops_rolling(
    number: Number,
) -> None:
    def gradient() -> NDArray[np.float64]:
        colors = number.get_gradient()
        assert colors is not None
        return colors.copy()

    before = gradient()
    number.passed = 0.1
    number.roll_gradient()
    assert not np.array_equal(gradient(), before)

    number.update_config({"gradient_roll": 0})

    assert np.array_equal(gradient(), before)
