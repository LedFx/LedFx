"""A replaced effect and a removed light go at once, with their pictures.

Python itself finds objects that name each other in a circle, but seldom: large
pictures of effects from long ago would fill the memory until then."""

import gc
import time
import weakref
from collections.abc import Callable, Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import DeviceId, VirtualId
from ledfx.effects import EffectRegistry
from ledfx.virtuals import Virtual
from tests.test_clone_lifecycle import capture
from tests.test_utilities.device_core import add_device, real_devices
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import (
    add_virtual,
    cfg,
    install_virtuals,
    stop_virtuals,
)

LIGHT = VirtualId("matrix")
MATRIX = DeviceId("matrix")
WAIT_S = 5.0


@pytest.fixture
def core() -> Iterator[MagicMock]:
    """Its lights are drawn on the drawing thread, as in LedFx, for real devices."""
    ledfx = install_virtuals(fake_ledfx())
    real_devices(ledfx)
    yield ledfx
    stop_virtuals(ledfx)


@pytest.fixture
def no_search_for_circles() -> Iterator[None]:
    gc.collect()
    gc.disable()
    yield
    gc.enable()


def wait_until(done: Callable[[], bool]) -> None:
    until = time.monotonic() + WAIT_S
    while not done() and time.monotonic() < until:
        time.sleep(0.01)
    assert done()


def light_with(core: MagicMock, effect_type: str) -> Virtual:
    """A light on two devices that has shown a frame of such an effect. "matrix" is its
    own one."""
    add_device(core, MATRIX, {"pixel_count": 60})
    add_device(core, DeviceId("strip"), {"pixel_count": 50})
    segments: list[list[object]] = [["matrix", 0, 59, False], ["strip", 0, 3, False]]
    light = add_virtual(core, LIGHT, "matrix", segments, is_device=MATRIX)
    light.replace_config(
        light.config.model_copy(update={"rows": 8, "transition_time": 0})
    )
    core.virtuals.set_effect(LIGHT, effect_type, cfg({}))
    wait_until(lambda: light.shown_frame() is not None)
    return light


def is_gone(ref: Callable[[], object], *mocks: object) -> bool:
    for mock in mocks:  # it keeps what it was called with
        if isinstance(mock, MagicMock):
            mock.reset_mock()
    return ref() is None


@pytest.mark.usefixtures("no_search_for_circles")
@pytest.mark.parametrize("effect_type", sorted(EffectRegistry(fake_ledfx()).classes()))
def test_a_replaced_effect_goes_at_once(
    core: MagicMock, effect_type: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.effects.clone.mss.mss", capture)
    light = light_with(core, effect_type)
    first = light.active_effect
    assert first is not None
    assert first.type == effect_type
    audio = getattr(first, "audio", None)
    its_place = weakref.ref(first)
    del first

    other = "rainbow" if effect_type == "single_color" else "single_color"
    core.virtuals.set_effect(LIGHT, other, cfg({}))

    wait_until(lambda: is_gone(its_place, core, audio))


@pytest.mark.usefixtures("no_search_for_circles")
def test_a_removed_light_goes_at_once(core: MagicMock) -> None:
    its_place = weakref.ref(light_with(core, "single_color"))

    core.virtuals.remove(LIGHT)

    wait_until(lambda: is_gone(its_place, core))
