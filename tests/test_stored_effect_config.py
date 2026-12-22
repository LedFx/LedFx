"""An effect has its settings twice: config, as it draws them, and
stored_config, as they are stored. What stores or copies a running effect uses
the second, and so does API v2; what draws, compares or answers v1 the first.

The two are equal until a setting can refer to a saved colour. These tests
make them differ, so that each reader shows which one it takes."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.api.v2.models.virtuals import current_effect
from ledfx.configuration.fields import VirtualIdStr
from ledfx.effects import Effect
from ledfx.scenes import SceneManager
from ledfx.silence_scene import SilenceSceneController
from ledfx.temporary_effects import effect_to_bring_back
from ledfx.virtuals import Virtual
from tests.test_utilities.virtuals_core import cfg, running_core

BIRD = VirtualIdStr("dj bird")
MATRIX = VirtualIdStr("matrix")
DRAWN = "#000000"
STORED = "#123456"


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


@pytest.fixture
def virtual(ledfx: MagicMock) -> Virtual:
    """BIRD, running a rainbow that draws one background and stores another."""
    virtual = ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({}))
    effect = _effect_on(virtual)
    effect._stored_config = effect.config.with_values(background_color=STORED)
    return virtual


def _effect_on(virtual: Virtual) -> Effect:
    effect = virtual.active_effect
    assert isinstance(effect, Effect)
    return effect


def test_they_are_equal_for_plain_settings(ledfx: MagicMock) -> None:
    effect = _effect_on(ledfx.virtuals.set_effect(BIRD, "rainbow", cfg({"speed": 2})))
    assert effect.stored_config == effect.config


def test_a_virtual_stores_it(virtual: Virtual) -> None:
    virtual.update_effect_config(virtual.active_effect)
    entry = virtual.entry
    assert entry is not None
    assert entry.effect is not None
    assert entry.effect.config["background_color"] == STORED
    assert entry.effects["rainbow"].config["background_color"] == STORED


def test_a_change_of_another_setting_keeps_it(
    ledfx: MagicMock, virtual: Virtual
) -> None:
    ledfx.virtuals.patch_effect(BIRD, cfg({"speed": 2}))
    assert _effect_on(virtual).stored_config.as_dict()["background_color"] == STORED


def test_a_change_that_restarts_the_effect_keeps_it(ledfx: MagicMock) -> None:
    virtual = ledfx.virtuals.set_effect(BIRD, "single_color", cfg({}))
    before = _effect_on(virtual)
    before._stored_config = before.config.with_values(background_color=STORED)
    ledfx.virtuals.patch_effect(BIRD, cfg({"color": "#ff0000"}))
    after = _effect_on(virtual)
    assert after is not before
    assert after.stored_config.as_dict()["background_color"] == STORED


def test_a_scene_takes_it(ledfx: MagicMock, virtual: Virtual) -> None:
    entry = SceneManager(ledfx).snapshot_virtuals()[BIRD]
    assert entry.config is not None
    assert entry.config["background_color"] == STORED


def test_a_preset_takes_it(ledfx: MagicMock, virtual: Virtual) -> None:
    preset_id = ledfx.presets.save_running_effect(BIRD, "Mine")
    preset = ledfx.config.user_presets["rainbow"][preset_id]
    assert preset.config["background_color"] == STORED


def test_a_copy_takes_it(ledfx: MagicMock, virtual: Virtual) -> None:
    ledfx.virtuals.copy_effect(BIRD, [MATRIX])
    copy = _effect_on(ledfx.virtuals.get(MATRIX))
    assert copy.stored_config.as_dict()["background_color"] == STORED


def test_a_temporary_effect_brings_it_back(virtual: Virtual) -> None:
    previous = effect_to_bring_back(virtual)
    assert previous is not None
    assert previous.config.as_dict()["background_color"] == STORED


def test_the_recovery_file_of_a_silence_scene_has_it(
    ledfx: MagicMock, virtual: Virtual
) -> None:
    saved = SilenceSceneController(ledfx)._capture_virtuals()[BIRD]
    assert saved["effect_config"] is not None
    assert saved["effect_config"]["background_color"] == STORED


def test_v2_shows_it(ledfx: MagicMock, virtual: Virtual) -> None:
    shown = current_effect(virtual, ledfx.effects)
    assert shown is not None
    assert shown.model_dump()["config"]["background_color"] == STORED


def test_what_v1_and_the_presets_compare_is_what_is_drawn(
    ledfx: MagicMock, virtual: Virtual
) -> None:
    _, config = ledfx.virtuals.running_effect(BIRD)
    assert config.as_dict()["background_color"] == DRAWN
    _, config = ledfx.virtuals.running_effect_as_stored(BIRD)
    assert config.as_dict()["background_color"] == STORED
