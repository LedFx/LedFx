"""What only runs on a light stays out of its stored effect, whatever changes
its settings or ends meanwhile (#2186)."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import GlobalEffectUpdate
from ledfx.configuration.plugin import PluginConfig
from tests.test_utilities.virtuals_core import running_core

BIRD = VirtualIdStr("dj bird")
GRADIENT = "linear-gradient(90deg, rgb(255, 0, 0) 0%, rgb(0, 0, 255) 100%)"


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch):
        core.virtuals.set_effect(BIRD, "gradient", PluginConfig.model_validate({}))
        yield core


def _stored(core: MagicMock) -> str | None:
    entry = core.virtuals.get_or_raise(BIRD).entry
    return entry.effect.type if entry.effect is not None else None


def _show(core: MagicMock, type_id: str, seconds: float | None) -> None:
    """As NowPlayingService shows a track's text or cover."""
    core.virtuals.set_effect(
        BIRD,
        type_id,
        PluginConfig.model_validate({}),
        fallback=seconds,
        store=False,
    )


@pytest.mark.parametrize("seconds", [None, 30.0], ids=["until replaced", "30 s"])
def test_a_gradient_for_every_light_leaves_the_stored_effect(
    core: MagicMock, seconds: float | None
) -> None:
    _show(core, "texter2d", seconds)

    result = core.virtuals.apply_global_config(GlobalEffectUpdate(gradient=GRADIENT))

    assert result.updated == 1
    assert _stored(core) == "gradient"


def test_an_unstored_effect_that_comes_back_stays_unstored(core: MagicMock) -> None:
    _show(core, "imagespin", None)
    _show(core, "texter2d", 30.0)

    core.virtuals.fire_fallback(BIRD)

    assert core.virtuals.get_or_raise(BIRD).active_effect.type == "imagespin"
    assert _stored(core) == "gradient"


def test_a_light_blanked_without_storing_it_keeps_its_stored_effect(
    core: MagicMock,
) -> None:
    """A silence scene blanks the light; then a track's text shows and ends."""
    core.virtuals.clear_effect(BIRD, store=False)
    _show(core, "texter2d", 30.0)

    core.virtuals.fire_fallback(BIRD)

    assert _stored(core) == "gradient"


def test_a_changed_temporary_effect_is_only_remembered(core: MagicMock) -> None:
    """The next texter2d started without settings uses the changed ones."""
    _show(core, "texter2d", 30.0)

    core.virtuals.patch_effect(BIRD, PluginConfig.model_validate({"flip": True}))

    virtual = core.virtuals.get_or_raise(BIRD)
    assert virtual.active_effect.config.flip is True
    assert virtual.get_effects_config("texter2d")["flip"] is True
    assert (_stored(core), virtual.entry.last_effect) == ("gradient", "gradient")


def test_a_change_the_user_makes_to_an_unstored_effect_stores_it(
    core: MagicMock,
) -> None:
    _show(core, "imagespin", None)

    core.virtuals.patch_effect(BIRD, PluginConfig.model_validate({"flip": True}))

    assert _stored(core) == "imagespin"


def test_a_gradient_after_a_text_leaves_the_stored_effect(core: MagicMock) -> None:
    """The cover that the text interrupted still runs unstored."""
    _show(core, "blade_power_plus", None)
    _show(core, "texter2d", 30.0)
    core.virtuals.fire_fallback(BIRD)
    assert core.virtuals.get_or_raise(BIRD).active_effect.type == "blade_power_plus"

    result = core.virtuals.apply_global_config(GlobalEffectUpdate(gradient=GRADIENT))

    assert result.updated == 1
    assert _stored(core) == "gradient"


def test_an_unstored_effect_that_comes_back_leaves_the_stored_pause(
    core: MagicMock,
) -> None:
    core.virtuals.set_active(BIRD, False)
    _show(core, "imagespin", None)
    _show(core, "texter2d", 30.0)

    core.virtuals.fire_fallback(BIRD)

    virtual = core.virtuals.get_or_raise(BIRD)
    assert (virtual.active, virtual.entry.active) == (True, False)


def test_a_gradient_after_the_user_changed_an_unstored_effect_is_stored(
    core: MagicMock,
) -> None:
    _show(core, "texter2d", None)
    core.virtuals.patch_effect(BIRD, PluginConfig.model_validate({"flip": True}))

    core.virtuals.apply_global_config(GlobalEffectUpdate(gradient=GRADIENT))

    entry = core.virtuals.get_or_raise(BIRD).entry
    assert (entry.effect.type, entry.effect.config["gradient"]) == (
        "texter2d",
        GRADIENT,
    )


def test_a_restarted_temporary_effect_stays_temporary(core: MagicMock) -> None:
    """A colour change and a reset restart the effect; that changes neither
    what comes back nor when."""
    _show(core, "single_color", 30.0)
    timers = core.loop.call_later.call_count

    colour = PluginConfig.model_validate({"color": "#00ff00"})
    virtual = core.virtuals.patch_effect(BIRD, colour)
    assert virtual.active_effect.config.color == "#00ff00"
    assert virtual.get_effects_config("single_color")["color"] == "#00ff00"
    core.virtuals.reset_effect(BIRD)
    assert virtual.active_effect.config.color != "#00ff00"
    core.virtuals.apply_global_config(GlobalEffectUpdate(brightness=0.5))

    assert _stored(core) == "gradient"
    assert core.loop.call_later.call_count == timers
    core.virtuals.fire_fallback(BIRD)
    assert virtual.active_effect.type == "gradient"
