"""Presets and scenes say that they changed (ResourceChangedEvent), so that
every client can read them again."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import Preset, Scene
from ledfx.errors import Conflict, NotFound, SafeMode
from ledfx.scenes import SceneManager
from tests.test_utilities.resource_changes import resource_changes
from tests.test_utilities.virtuals_core import (
    another_light,
    enter_safe_mode,
    lights_shown,
    running_core,
)

RAINBOW_PRESETS = ("preset", "rainbow", "changed")


def scene(name: str, virtuals: dict[str, object] | None = None) -> Scene:
    return Scene.model_validate({"name": name, "virtuals": virtuals or {}})


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for ledfx in running_core(monkeypatch):
        ledfx.config.user_presets = {
            "rainbow": {
                "slow": Preset(name="Slow", config={"speed": 0.5}),
                "fast": Preset(name="Fast", config={"speed": 5.0}),
            }
        }
        ledfx.config.scenes = {
            "bird": scene(
                "Bird", {"dj bird": {"type": "rainbow", "config": {"speed": 2.0}}}
            ),
            "masked": scene(
                "Masked",
                {
                    "matrix": {
                        "type": "blender",
                        "parts": {"mask": another_light("dj bird")},
                    }
                },
            ),
            "other": scene(
                "Other", {"matrix": {"type": "rainbow", "config": {"speed": 2.0}}}
            ),
        }
        ledfx.scenes = SceneManager(ledfx)
        ledfx.events.fire_event.reset_mock()
        yield ledfx


def test_saving_a_preset_names_its_effect_type(core: MagicMock) -> None:
    core.presets.create_or_replace("rainbow", "New", {"speed": 1.0})
    core.presets.create_or_replace("rainbow", "New", {"speed": 2.0})

    assert resource_changes(core) == [RAINBOW_PRESETS, RAINBOW_PRESETS]


def test_renaming_a_preset_names_its_effect_type(core: MagicMock) -> None:
    core.presets.update("rainbow", "slow", name="Calm")

    assert resource_changes(core) == [RAINBOW_PRESETS]


def test_a_preset_that_keeps_its_name_did_not_change(core: MagicMock) -> None:
    core.presets.update("rainbow", "slow", name="Slow")

    assert resource_changes(core) == []


def test_new_settings_and_a_new_name_name_the_effect_type_once(
    core: MagicMock,
) -> None:
    core.presets.update("rainbow", "slow", name="Calm", changes={"speed": 2.0})

    assert resource_changes(core) == [RAINBOW_PRESETS]


def test_a_preset_given_its_own_settings_did_not_change(core: MagicMock) -> None:
    core.presets.update("rainbow", "slow", changes={"speed": 0.5})

    assert resource_changes(core) == []


def test_deleting_a_preset_names_its_effect_type(core: MagicMock) -> None:
    """ "changed", not "removed": the list of the effect type is still there."""
    core.presets.delete("rainbow", "slow")

    assert resource_changes(core) == [RAINBOW_PRESETS]


def test_a_refused_preset_change_names_nothing(core: MagicMock) -> None:
    with pytest.raises(Conflict):
        core.presets.update("rainbow", "slow", name="Fast")
    with pytest.raises(NotFound):
        core.presets.delete("rainbow", "no-such-preset")
    enter_safe_mode(core)
    with pytest.raises(SafeMode):
        core.presets.create_or_replace("rainbow", "New", {})

    assert resource_changes(core) == []


def test_a_new_scene_is_named(core: MagicMock) -> None:
    scene_id = core.scenes.create(scene("New"))

    assert resource_changes(core) == [("scene", scene_id, "changed")]


def test_a_scene_with_other_contents_is_named(core: MagicMock) -> None:
    core.scenes.replace("bird", scene("Bird", {"dj bird": {"action": "stop"}}))

    assert resource_changes(core) == [("scene", "bird", "changed")]


def test_a_scene_replaced_by_an_equal_one_did_not_change(core: MagicMock) -> None:
    core.scenes.replace("bird", core.config.scenes["bird"].model_copy(deep=True))

    assert resource_changes(core) == []


def test_a_refused_scene_change_names_nothing(core: MagicMock) -> None:
    with pytest.raises(Conflict):
        core.scenes.create(scene("Bird"))
    with pytest.raises(NotFound):
        core.scenes.replace("ghost", scene("Ghost"))

    assert resource_changes(core) == []


def test_deleting_a_virtual_names_the_scenes_that_had_it(core: MagicMock) -> None:
    """In an entry of its own, or in the settings of another entry's effect."""
    core.virtuals.remove(VirtualId("dj bird"))

    assert "dj bird" not in core.config.scenes["bird"].virtuals
    masked = core.config.scenes["masked"].virtuals["matrix"]
    assert lights_shown(masked.parts) == {"mask": ""}
    scenes = [change for change in resource_changes(core) if change[0] == "scene"]
    assert scenes == [("scene", "bird", "changed"), ("scene", "masked", "changed")]
