"""Every effect survives being stopped and started again. A virtual does that to
its running effect when its pixel count or grouping changes, and settings may
change in between."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import replace_model
from ledfx.configuration.plugin import PluginConfig
from ledfx.effects import Effect, EffectRegistry
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import running_core

BIRD = VirtualIdStr("dj bird")
EFFECT_TYPES = sorted(EffectRegistry(fake_ledfx()).types())


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def _start(core: MagicMock, effect_type: str) -> Effect:
    core.virtuals.set_effect(BIRD, effect_type, PluginConfig.model_validate({}))
    effect = core.virtuals.get_or_raise(BIRD).active_effect
    assert effect is not None
    return effect


@pytest.mark.parametrize("effect_type", EFFECT_TYPES)
def test_an_effect_started_again_draws_and_stops(
    effect_type: str, core: MagicMock
) -> None:
    effect = _start(core, effect_type)
    effect._render()

    core.virtuals.get_or_raise(BIRD)._reactivate_effect()

    effect._render()
    effect._deactivate()  # as when another effect takes its place


def test_a_light_without_an_effect_takes_a_new_grouping(core: MagicMock) -> None:
    virtual = core.virtuals.get_or_raise(BIRD)
    assert virtual.effective_pixel_count == 50
    core.virtuals.set_config(BIRD, replace_model(virtual.config, grouping=5))
    effect = _start(core, "rainbow")
    assert effect.pixel_count == 10


@pytest.mark.parametrize("effect_type", EFFECT_TYPES)
def test_a_stopped_effect_takes_new_settings(effect_type: str, core: MagicMock) -> None:
    effect = _start(core, effect_type)
    effect._deactivate()

    effect.update_config({"background_color": "#102030"})

    effect.activate(core.virtuals.get_or_raise(BIRD))
    effect._render()
