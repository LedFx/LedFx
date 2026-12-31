"""User preset names are unique per effect type, ignoring case and
surrounding spaces. Saving under a name that a preset has updates that one,
as the bundled page does with its cloud presets."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import Preset
from ledfx.errors import Conflict, Invalid
from ledfx.ids import IdKind, is_id
from ledfx.preset_manager import PresetManager
from tests.test_utilities.sentences import refused_with
from tests.test_utilities.virtuals_core import running_core


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


@pytest.fixture
def presets(ledfx: MagicMock) -> PresetManager:
    """Rainbow presets "Slow" (id slow) and "Calm" (id fast: renamed after
    it was saved)."""
    ledfx.config.user_presets["rainbow"] = {
        "slow": Preset(name="Slow", config={"speed": 0.5}),
        "fast": Preset(name="Calm", config={"speed": 4.0}),
    }
    return ledfx.presets


def rainbow_presets(ledfx: MagicMock) -> dict[str, Preset]:
    return dict(ledfx.config.user_presets["rainbow"])


@pytest.mark.parametrize("name", ["Slow", "SLOW", " slow "])
def test_saving_under_a_presets_own_name_updates_it(
    ledfx: MagicMock, presets: PresetManager, name: str
) -> None:
    assert presets.create_or_replace("rainbow", name, {"speed": 0.1}) == "slow"
    assert rainbow_presets(ledfx)["slow"].config == {"speed": 0.1}


def test_a_name_that_differs_makes_another_preset(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    """ "Slow!" is not "Slow"."""
    before = rainbow_presets(ledfx)
    preset_id = presets.create_or_replace("rainbow", "Slow!", {"speed": 9.0})
    assert is_id(IdKind.USER_PRESET, preset_id)
    new = Preset(name="Slow!", config={"speed": 9.0})
    assert rainbow_presets(ledfx) == {**before, preset_id: new}


def test_a_stored_preset_without_a_name_may_not_get_another_blank_name(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    """A blank name gives the id "default"."""
    ledfx.config.user_presets["rainbow"]["default"] = Preset.model_construct(
        name="", config={"speed": 1.0}
    )
    presets.create_or_replace("rainbow", "", {"speed": 2.0})
    before = rainbow_presets(ledfx)
    with refused_with(Invalid, "preset_name_missing"):
        presets.create_or_replace("rainbow", "  ", {"speed": 9.0})
    assert rainbow_presets(ledfx) == before


def test_a_preset_needs_a_name(ledfx: MagicMock, presets: PresetManager) -> None:
    """Also when a preset has the id a blank name gives, "default"."""
    ledfx.config.user_presets["rainbow"]["default"] = Preset(name="Default", config={})
    before = rainbow_presets(ledfx)
    with refused_with(Invalid, "preset_name_missing"):
        presets.create_or_replace("rainbow", " ", {"speed": 9.0})
    with refused_with(Invalid, "preset_name_missing"):
        presets.update("rainbow", "slow", name="")
    assert rainbow_presets(ledfx) == before
    ledfx.config_store.request_save.assert_not_called()


def test_a_renamed_preset_is_found_by_its_new_name(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    assert presets.create_or_replace("rainbow", "calm", {"speed": 9.0}) == "fast"
    assert len(rainbow_presets(ledfx)) == 2


def test_a_rename_may_not_take_another_presets_name(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    with refused_with(Conflict, "preset_name_taken"):
        presets.update("rainbow", "slow", name="CALM")
    assert rainbow_presets(ledfx)["slow"].name == "Slow"
    presets.update("rainbow", "slow", name="slow")
    assert rainbow_presets(ledfx)["slow"].name == "slow"


def test_another_effects_presets_may_share_a_name(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    preset_id = presets.create_or_replace("scroll", "Calm", {})
    assert list(ledfx.config.user_presets["scroll"]) == [preset_id]


def test_stored_duplicate_names_stay_editable(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    ledfx.config.user_presets["rainbow"]["slow-1"] = Preset(name="slow ", config={})
    presets.update("rainbow", "slow-1", name="slow ")
    assert presets.create_or_replace("rainbow", "Slow", {"speed": 0.2}) == "slow"
    assert rainbow_presets(ledfx)["slow-1"].name == "slow "
    presets.update("rainbow", "slow-1", name="SLOW")
    assert rainbow_presets(ledfx)["slow-1"].name == "SLOW"
