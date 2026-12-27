"""Deleting a virtual takes every stored reference to it along, in one save
(finding 10 of the ids plan): its scene entries, the now-playing targets,
and the effect settings that name it, which go back to their defaults.
User presets stay as they are."""

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import DeviceId, VirtualId
from ledfx.configuration.models import (
    EffectPart,
    NowPlayingConfig,
    Preset,
    Scene,
    VirtualEntry,
)
from ledfx.configuration.store import ConfigStore
from ledfx.effects import Effect
from ledfx.nowplaying.service import NowPlayingService
from ledfx.scenes import SceneManager
from tests.test_utilities.virtuals_core import (
    another_light,
    cfg,
    lights_shown,
    running_core,
)

MATRIX = VirtualId("matrix")
MIRROR = VirtualId("mirror")
ONLY_BIRD = {"mask": "", "foreground": "dj bird"}


def mirror_and_bird() -> dict[str, EffectPart]:
    return {"mask": another_light("mirror"), "foreground": another_light("dj bird")}


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[MagicMock]:
    """running_core()'s virtuals "dj bird", "mirror", "empty" and "matrix",
    with the real SceneManager and a real ConfigStore, so a transaction
    holds back the saves asked for inside it."""
    for core in running_core(monkeypatch):
        core.config_store = ConfigStore(str(tmp_path), core.config)
        core.scenes = SceneManager(core)
        yield core


@pytest.fixture
def saves(ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Called once for each write of config.json: with no loop running, the
    store writes as soon as a save is asked for."""
    save_now = MagicMock()
    monkeypatch.setattr(ledfx.config_store, "save_now", save_now)
    return save_now


def target(ledfx: MagicMock, now_playing: dict[str, dict[str, object]]) -> None:
    """Give the core these now-playing settings, and the service over them."""
    ledfx.config.now_playing = NowPlayingConfig.model_validate(now_playing)
    ledfx.now_playing = NowPlayingService(ledfx)


def running_effect(ledfx: MagicMock, virtual_id: VirtualId) -> Effect:
    effect = ledfx.virtuals.get_or_raise(virtual_id).active_effect
    assert isinstance(effect, Effect)
    return effect


def entry_of(ledfx: MagicMock, virtual_id: VirtualId) -> VirtualEntry:
    entry = ledfx.virtuals.get_or_raise(virtual_id).entry
    assert entry is not None
    return entry


def test_scenes_forget_the_virtual_and_reset_settings_naming_it(
    ledfx: MagicMock, saves: MagicMock
) -> None:
    ledfx.config.scenes["show"] = Scene.model_validate(
        {
            "name": "Show",
            "virtuals": {
                "mirror": {"action": "stop"},
                "matrix": {
                    "type": "blender",
                    "parts": mirror_and_bird(),
                },
                "empty": {"type": "gone", "config": {"mask": "mirror"}},
            },
        }
    )
    ledfx.virtuals.remove(MIRROR)
    virtuals = ledfx.config.scenes["show"].virtuals
    assert list(virtuals) == ["matrix", "empty"]
    assert lights_shown(virtuals["matrix"].parts) == ONLY_BIRD
    # No such effect type is registered: which settings name a virtual is
    # not known, so they stay.
    assert virtuals["empty"].config == {"mask": "mirror"}
    saves.assert_called_once_with()


def test_effects_naming_the_virtual_go_back_to_their_defaults(
    ledfx: MagicMock, saves: MagicMock
) -> None:
    """The running effect keeps running, with its other settings; so does
    the stored one, and the history of the types it ran before."""
    ledfx.virtuals.set_effect(MATRIX, "radial", cfg({"source_virtual": "mirror"}))
    ledfx.virtuals.set_effect(MATRIX, "blender", cfg({}), parts=mirror_and_bird())
    effect = running_effect(ledfx, MATRIX)
    saves.reset_mock()

    ledfx.virtuals.remove(MIRROR)

    assert running_effect(ledfx, MATRIX) is effect
    parts = effect.to_store().parts
    assert lights_shown(parts) == ONLY_BIRD
    entry = entry_of(ledfx, MATRIX)
    assert entry.effect is not None
    assert entry.effect.parts == parts
    assert entry.effects["blender"].parts == parts
    assert entry.effects["radial"].config["source_virtual"] == ""
    saves.assert_called_once_with()


def test_an_effect_fading_out_goes_back_to_its_defaults_too(
    ledfx: MagicMock,
) -> None:
    """It is drawn until the fade ends."""
    ledfx.virtuals.set_effect(MATRIX, "blender", cfg({}), parts=mirror_and_bird())
    fading = running_effect(ledfx, MATRIX)
    ledfx.virtuals.set_effect(MATRIX, "rainbow", cfg({}))
    assert fading.is_active

    ledfx.virtuals.remove(MIRROR)

    assert lights_shown(fading.to_store().parts) == ONLY_BIRD


def test_an_effect_behind_a_temporary_one_comes_back_without_it(
    ledfx: MagicMock,
) -> None:
    ledfx.virtuals.set_effect(MATRIX, "blender", cfg({}), parts=mirror_and_bird())
    ledfx.virtuals.set_effect(MATRIX, "rainbow", cfg({}), fallback=60)

    ledfx.virtuals.remove(MIRROR)
    ledfx.virtuals.fire_fallback(MATRIX)

    assert lights_shown(running_effect(ledfx, MATRIX).to_store().parts) == ONLY_BIRD
    stored = entry_of(ledfx, MATRIX).effects["blender"]
    assert lights_shown(stored.parts) == ONLY_BIRD


def test_user_presets_keep_naming_the_virtual(ledfx: MagicMock) -> None:
    preset = Preset(name="Mine", config={}, parts=mirror_and_bird())
    ledfx.config.user_presets["blender"] = {"mine": preset}
    ledfx.virtuals.remove(MIRROR)
    assert ledfx.config.user_presets["blender"]["mine"].parts == mirror_and_bird()


def test_now_playing_forgets_the_virtual(ledfx: MagicMock, saves: MagicMock) -> None:
    target(
        ledfx,
        {
            "gradient": {"enabled": True, "virtual_ids": ["mirror", "matrix"]},
            "track_text": {"virtual_ids": ["mirror"], "preset": "reset"},
            "album_art": {"virtual_ids": ["matrix", "mirror"]},
        },
    )
    ledfx.virtuals.remove(MIRROR)
    now_playing = ledfx.config.now_playing
    assert now_playing.gradient.virtual_ids == ["matrix"]
    assert now_playing.gradient.enabled
    assert now_playing.track_text.virtual_ids == []
    assert now_playing.track_text.preset == "reset"
    assert now_playing.album_art.virtual_ids == ["matrix"]
    assert ledfx.now_playing.config == now_playing.model_dump()
    saves.assert_called_once_with()


def test_the_gradient_is_switched_off_with_its_last_target(ledfx: MagicMock) -> None:
    """No targets would mean every virtual."""
    target(ledfx, {"gradient": {"enabled": True, "virtual_ids": ["mirror"]}})
    ledfx.virtuals.remove(MIRROR)
    gradient = ledfx.config.now_playing.gradient
    assert (gradient.virtual_ids, gradient.enabled) == ([], False)
    assert not ledfx.now_playing.gradient_enabled


def test_a_gradient_for_every_virtual_stays_on(ledfx: MagicMock) -> None:
    target(ledfx, {"gradient": {"enabled": True, "virtual_ids": []}})
    ledfx.virtuals.remove(MIRROR)
    assert ledfx.config.now_playing.gradient.enabled


def test_removing_a_device_takes_references_to_its_virtuals(
    ledfx: MagicMock, saves: MagicMock
) -> None:
    """Every virtual that goes with the device, still in one save."""
    target(ledfx, {"gradient": {"enabled": True, "virtual_ids": ["mirror"]}})
    ledfx.config.scenes["show"] = Scene.model_validate(
        {"name": "Show", "virtuals": {"dj bird": {"action": "stop"}}}
    )
    ledfx.virtuals.set_effect(MATRIX, "blender", cfg({}), parts=mirror_and_bird())
    saves.reset_mock()

    ledfx.virtuals.remove_device(DeviceId("strip"))

    parts = entry_of(ledfx, MATRIX).effects["blender"].parts
    assert lights_shown(parts) == {"mask": "", "foreground": ""}
    assert ledfx.config.scenes["show"].virtuals == {}
    assert not ledfx.config.now_playing.gradient.enabled
    saves.assert_called_once_with()
