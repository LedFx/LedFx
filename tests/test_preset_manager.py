"""The PresetManager owns the user presets; the v1 preset writes go
through it."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.api import RestEndpoint
from ledfx.api.preset_delete import PresetDeleteEndpoint
from ledfx.api.presets import PresetsEndpoint
from ledfx.api.virtual_presets import VirtualPresetsEndpoint
from ledfx.configuration.models import Preset
from ledfx.errors import NotFound, SafeMode
from ledfx.preset_manager import PresetManager
from tests.test_utilities.virtuals_core import enter_safe_mode, running_core
from tests.v1_golden.harness import Step, build_app, replay

SLOW = Preset(name="Slow", config={"speed": 0.5})


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


@pytest.fixture
def presets(ledfx: MagicMock) -> PresetManager:
    """The core's PresetManager, with one user preset for rainbow."""
    ledfx.config.user_presets["rainbow"] = {"slow": SLOW.model_copy()}
    return ledfx.presets


def user_presets(ledfx: MagicMock) -> dict[str, dict[str, Preset]]:
    return ledfx.config.user_presets


def test_create_or_replace_stores_a_preset_under_an_id_from_its_name(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    preset_id = presets.create_or_replace("rainbow", "My Rainbow", {"speed": 2.0})

    assert preset_id == "my-rainbow"
    assert user_presets(ledfx)["rainbow"]["my-rainbow"] == Preset(
        name="My Rainbow", config={"speed": 2.0}
    )
    ledfx.config_store.request_save.assert_called_once()


def test_create_or_replace_replaces_the_preset_with_that_id(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    presets.create_or_replace("rainbow", "SLOW", {"speed": 0.1})

    assert user_presets(ledfx)["rainbow"] == {
        "slow": Preset(name="SLOW", config={"speed": 0.1})
    }


def test_rename_keeps_the_id_and_settings(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    presets.rename("rainbow", "slow", "Very Slow")

    assert user_presets(ledfx)["rainbow"] == {
        "slow": Preset(name="Very Slow", config={"speed": 0.5})
    }
    ledfx.config_store.request_save.assert_called_once()


def test_delete_keeps_the_effects_empty_entry(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    presets.delete("rainbow", "slow")

    # v1 tells an effect with no entry from one whose presets are all gone.
    assert user_presets(ledfx)["rainbow"] == {}
    ledfx.config_store.request_save.assert_called_once()


@pytest.mark.parametrize(
    ("effect_type", "preset_id"), [("rainbow", "fast"), ("singleColor", "slow")]
)
def test_rename_and_delete_raise_not_found_for_a_missing_preset(
    ledfx: MagicMock, presets: PresetManager, effect_type: str, preset_id: str
) -> None:
    with pytest.raises(NotFound):
        presets.rename(effect_type, preset_id, "X")
    with pytest.raises(NotFound):
        presets.delete(effect_type, preset_id)

    ledfx.config_store.request_save.assert_not_called()


def test_safe_mode_refuses_every_change_and_changes_nothing(
    ledfx: MagicMock, presets: PresetManager
) -> None:
    enter_safe_mode(ledfx)

    with pytest.raises(SafeMode):
        presets.create_or_replace("rainbow", "New", {})
    with pytest.raises(SafeMode):
        presets.rename("rainbow", "slow", "Renamed")
    with pytest.raises(SafeMode):
        presets.delete("rainbow", "slow")

    assert user_presets(ledfx) == {"rainbow": {"slow": SLOW}}
    ledfx.config_store.request_save.assert_not_called()


def test_resolve_finds_built_in_then_user_presets(presets: PresetManager) -> None:
    assert presets.resolve("rainbow", "slow") == {"speed": 0.5}
    assert presets.resolve("rainbow", "slow", category="ledfx_presets") is None
    reset = presets.resolve("rainbow", "reset")
    assert reset is not None
    assert reset["speed"] == 1.0
    assert presets.resolve("rainbow", "no-such-preset") is None


ENDPOINTS: tuple[type[RestEndpoint], ...] = (
    PresetsEndpoint,
    PresetDeleteEndpoint,
    VirtualPresetsEndpoint,
)

# Each v1 request that creates, renames or deletes a user preset.
V1_PRESET_WRITES: dict[str, Step] = {
    "save running effect": (
        "POST",
        "/api/virtuals/dj%20bird/presets",
        {"name": "New"},
    ),
    "rename": (
        "PUT",
        "/api/effects/rainbow/presets",
        {"category": "user_presets", "preset_id": "slow", "name": "Renamed"},
    ),
    "delete": (
        "DELETE",
        "/api/effects/rainbow/presets",
        {"category": "user_presets", "preset_id": "slow"},
    ),
    "delete by id": ("DELETE", "/api/effects/rainbow/presets/slow", None),
}


@pytest.mark.parametrize(
    "step", list(V1_PRESET_WRITES.values()), ids=list(V1_PRESET_WRITES)
)
async def test_v1_preset_writes_are_refused_in_safe_mode(
    ledfx: MagicMock, presets: PresetManager, step: Step
) -> None:
    """They go through the PresetManager's safe-mode check: a change that
    could never be saved is refused, not made in memory only."""
    ledfx.virtuals.set_effect("dj bird", "rainbow", None)
    enter_safe_mode(ledfx)
    ledfx.config_store.request_save.reset_mock()

    records = await replay(build_app(ledfx, ENDPOINTS), [step])

    assert records == [
        {
            "request": list(step),
            "status": 200,
            "body": '{"status": "failed", "payload": {"type": "error", "reason": '
            '"Config changes are disabled in safe mode: config.json is not '
            'valid JSON"}}',
        }
    ]
    assert user_presets(ledfx) == {"rainbow": {"slow": SLOW}}
    ledfx.config_store.request_save.assert_not_called()
