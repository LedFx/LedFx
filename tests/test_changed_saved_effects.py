"""A saved effect that changes: what lights, scenes and presets have stored for it
goes along, and nothing refuses to start."""

import asyncio
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import Scene, SceneVirtual
from ledfx.effect_builder.description import Description, read_description
from ledfx.events import Resource, ResourceChangedEvent
from ledfx.playlists import PlaylistManager
from ledfx.saved_effects import Holder, SavedEffects
from ledfx.scenes import SceneManager
from ledfx.virtuals import Virtual
from tests.test_utilities.virtuals_core import cfg, reload_virtual, running_core

Json = dict[str, object]
STRIP = VirtualId("dj bird")
MATRIX = VirtualId("matrix")
LIGHT = Holder("virtual", "dj bird")


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for ledfx in running_core(monkeypatch):
        ledfx.scenes = SceneManager(ledfx)
        for virtual in ledfx.virtuals.values():
            cuts = virtual.config.model_copy(update={"transition_time": 0})
            virtual.replace_config(cuts)
        yield ledfx


@pytest.fixture
def strip(core: MagicMock) -> Virtual:
    return core.virtuals.get_or_raise(STRIP)


def _bars(*dials: Json, **params: object) -> Description:
    """Bars that stand still. Each dial has the name of its setting."""
    node: Json = {"id": "a", "type": "bars", "params": {"speed": 0, **params}}
    return read_description(
        {
            "version": 1,
            "nodes": [node],
            "output": "a",
            "dials": [{"id": dial["param"], "node": "a", **dial} for dial in dials],
        }
    )


COUNT: Json = {"param": "count"}
FILL: Json = {"param": "fill"}
# The dial called count now turns something with the range 0 to 1.
COUNT_IS_SOFTNESS: Json = {"id": "count", "param": "softness"}


def _save(core: MagicMock, description: Description) -> str:
    return core.saved_effects.create("Mine", description).id


def _scene(core: MagicMock, effect_id: str, config: Json, name: str = "Party") -> str:
    entry = SceneVirtual(type=effect_id, config=config, action="activate")
    return core.scenes.create(Scene(name=name, virtuals={STRIP: entry}))


def _scene_config(core: MagicMock, scene_id: str) -> object:
    return core.scenes.get_or_raise(scene_id).virtuals[STRIP].config


def _dials(settings: object) -> Json:
    """Without the settings that every effect has."""
    assert isinstance(settings, dict)
    return {name: settings[name] for name in ("count", "fill") if name in settings}


def _running(virtual: Virtual) -> Json:
    assert virtual.active_effect is not None
    return _dials(virtual.active_effect.stored_config.as_dict())


def _stored(virtual: Virtual) -> Json:
    assert virtual.entry is not None
    assert virtual.entry.effect is not None
    return _dials(virtual.entry.effect.config)


# ---- lights ----------------------------------------------------------------


def test_a_light_goes_on_without_a_dial_that_is_gone(
    core: MagicMock, strip: Virtual
) -> None:
    effect_id = _save(core, _bars(COUNT, FILL))
    core.virtuals.set_effect(STRIP, effect_id, cfg({"count": 7, "fill": 0.3}))
    effect = strip.active_effect
    change = core.saved_effects.update(effect_id, description=_bars(FILL))
    assert change.adjusted == [LIGHT]
    assert strip.active_effect is effect
    assert _running(strip) == _stored(strip) == {"fill": 0.3}


def test_a_value_outside_the_new_range_goes_to_its_end(
    core: MagicMock, strip: Virtual
) -> None:
    effect_id = _save(core, _bars(COUNT))
    core.virtuals.set_effect(STRIP, effect_id, cfg({"count": 7}))
    change = core.saved_effects.update(effect_id, description=_bars(COUNT_IS_SOFTNESS))
    assert change.adjusted == [LIGHT]
    assert _running(strip) == _stored(strip) == {"count": 1}


def test_a_value_of_another_kind_starts_at_the_dials_default(
    core: MagicMock, strip: Virtual
) -> None:
    effect_id = _save(core, _bars(COUNT))
    core.virtuals.set_effect(STRIP, effect_id, cfg({"count": 7}))
    colors: Json = {"id": "count", "param": "gradient"}
    core.saved_effects.update(
        effect_id, description=_bars(colors, gradient="grd_0000000004")
    )
    assert _running(strip) == {"count": "grd_0000000004"}


def test_a_dial_with_another_label_keeps_its_value(
    core: MagicMock, strip: Virtual
) -> None:
    effect_id = _save(core, _bars(COUNT))
    core.virtuals.set_effect(STRIP, effect_id, cfg({"count": 7}))
    renamed: Json = {**COUNT, "label": "How many"}
    change = core.saved_effects.update(effect_id, description=_bars(renamed))
    assert change.adjusted == []
    assert _running(strip) == {"count": 7}


def test_a_dial_that_was_never_turned_takes_the_new_default(
    core: MagicMock, strip: Virtual
) -> None:
    effect_id = _save(core, _bars(COUNT, FILL, count=3, fill=0.2))
    core.virtuals.set_effect(STRIP, effect_id, cfg({"fill": 0.9}))
    change = core.saved_effects.update(
        effect_id, description=_bars(COUNT, FILL, count=5, fill=0.4)
    )
    assert change.adjusted == []
    assert _running(strip) == _stored(strip) == {"count": 5, "fill": 0.9}


def test_an_old_default_outside_the_new_range_is_no_loss(
    core: MagicMock, strip: Virtual
) -> None:
    effect_id = _save(core, _bars(COUNT, count=3))
    core.virtuals.set_effect(STRIP, effect_id, cfg({}))
    change = core.saved_effects.update(
        effect_id, description=_bars(COUNT_IS_SOFTNESS, softness=0.5)
    )
    assert change.adjusted == []
    assert _running(strip) == {"count": 0.5}


def test_one_that_hangs_starts_anew_as_it_is_now(
    core: MagicMock, strip: Virtual, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a value that the old range did not have."""
    effect_id = _save(core, _bars(COUNT, count=3))
    core.virtuals.set_effect(STRIP, effect_id, cfg({}))
    before = strip.active_effect
    monkeypatch.setattr(strip, "try_to_change", MagicMock(return_value=False))
    core.saved_effects.update(
        effect_id, description=_bars(COUNT_IS_SOFTNESS, softness=0.5)
    )
    assert strip.active_effect is not before
    assert _running(strip) == {"count": 0.5}


def test_a_light_is_named_for_what_it_runs_without_storing_it(core: MagicMock) -> None:
    effect_id = _save(core, _bars(COUNT))
    core.virtuals.set_effect(STRIP, effect_id, cfg({"count": 7}), store=False)
    change = core.saved_effects.update(effect_id, description=_bars())
    assert change.adjusted == [LIGHT]


def test_a_light_is_named_for_what_it_has_stored_and_does_not_run(
    core: MagicMock, strip: Virtual
) -> None:
    effect_id = _save(core, _bars(COUNT))
    core.virtuals.set_effect(STRIP, effect_id, cfg({"count": 7}))
    core.virtuals.set_effect(STRIP, "rainbow", cfg({}), store=False)
    change = core.saved_effects.update(effect_id, description=_bars())
    assert change.adjusted == [LIGHT]
    assert _stored(strip) == {}


def test_other_effects_keep_their_settings(core: MagicMock, strip: Virtual) -> None:
    effect_id = _save(core, _bars(COUNT))
    fast = cfg({"speed": 9.0})
    core.virtuals.set_effect(STRIP, "rainbow", fast, store=False)
    core.virtuals.set_effect(STRIP, "single_color", cfg({}), fallback=60)
    scene_id = _scene(core, "rainbow", {"speed": 9.0})
    core.saved_effects.update(effect_id, description=_bars())
    assert _scene_config(core, scene_id) == {"speed": 9.0}
    core.virtuals.fire_fallback(STRIP)
    assert strip.active_effect is not None
    assert strip.active_effect.stored_config.as_dict()["speed"] == 9.0


def test_a_light_that_ran_it_before_forgets_the_dial_and_is_not_named(
    core: MagicMock, strip: Virtual
) -> None:
    effect_id = _save(core, _bars(COUNT))
    core.virtuals.set_effect(STRIP, effect_id, cfg({"count": 7}))
    core.virtuals.set_effect(STRIP, "rainbow", cfg({}))
    change = core.saved_effects.update(effect_id, description=_bars())
    assert change.adjusted == []
    assert strip.entry is not None
    assert "count" not in strip.entry.effects[effect_id].config


def test_one_that_comes_back_after_a_temporary_effect_does_so_as_it_is_now(
    core: MagicMock, strip: Virtual
) -> None:
    effect_id = _save(core, _bars(COUNT, FILL, fill=0.2))
    settings = cfg({"count": 7})
    core.virtuals.set_effect(STRIP, effect_id, settings, store=False)
    core.virtuals.set_effect(STRIP, "rainbow", cfg({}), fallback=60)
    change = core.saved_effects.update(effect_id, description=_bars(FILL, fill=0.4))
    assert change.adjusted == [LIGHT]
    core.virtuals.fire_fallback(STRIP)
    assert strip.active_effect is not None
    assert strip.active_effect.type == effect_id
    assert _running(strip) == {"fill": 0.4}


# ---- scenes, playlists and presets -----------------------------------------


def test_a_scene_still_starts_it(core: MagicMock, strip: Virtual) -> None:
    effect_id = _save(core, _bars(COUNT, FILL, fill=0.2))
    party = _scene(core, effect_id, {"count": 7, "fill": 0.2})
    calm = _scene(core, effect_id, {"fill": 0.1}, "Calm")
    change = core.saved_effects.update(effect_id, description=_bars(FILL, fill=0.4))
    assert change.adjusted == [Holder("scene", party)]
    assert _scene_config(core, party) == {"fill": 0.4}
    assert _scene_config(core, calm) == {"fill": 0.1}
    core.scenes.activate(party)
    assert _running(strip) == {"fill": 0.4}
    assert core.scenes.is_active(party)


async def test_a_playlist_still_plays_it(core: MagicMock, strip: Virtual) -> None:
    effect_id = _save(core, _bars(COUNT))
    party = _scene(core, effect_id, {"count": 7})
    playlists = PlaylistManager(core)
    night = await playlists.create_or_replace(
        {"name": "Night", "items": [{"scene_id": party}]}
    )
    core.saved_effects.update(effect_id, description=_bars(COUNT_IS_SOFTNESS))
    assert await playlists.start(night["id"])
    await asyncio.sleep(0.01)
    assert _running(strip) == {"count": 1}
    await playlists.stop()


def test_a_preset_keeps_what_fits(core: MagicMock, strip: Virtual) -> None:
    """Also a value that was the old default: a preset is there to keep it."""
    effect_id = _save(core, _bars(COUNT, FILL, fill=0.2))
    wide = core.presets.create(effect_id, "Wide", {"count": 7, "fill": 0.2})
    thin = core.presets.create(effect_id, "Thin", {"fill": 0.1})
    change = core.saved_effects.update(effect_id, description=_bars(FILL, fill=0.4))
    assert change.adjusted == [Holder("preset", wide)]
    presets = core.config.user_presets[effect_id]
    assert presets[wide].config == {"fill": 0.2}
    assert presets[thin].config == {"fill": 0.1}
    core.presets.apply(STRIP, effect_id, wide)
    assert _running(strip) == {"fill": 0.2}


def test_all_of_it_is_one_save_and_is_told(core: MagicMock) -> None:
    effect_id = _save(core, _bars(COUNT))
    core.virtuals.set_effect(STRIP, effect_id, cfg({"count": 7}))
    core.virtuals.set_effect(MATRIX, "rainbow", cfg({}))
    party = _scene(core, effect_id, {"count": 7})
    core.presets.create(effect_id, "Many", {"count": 7})
    told: set[tuple[str, str | None]] = set()

    def hear(event: object) -> None:
        if isinstance(event, ResourceChangedEvent):
            told.add((event.resource, event.id))

    core.events.fire_event.side_effect = hear
    core.config_store.request_save.reset_mock()
    core.saved_effects.update(effect_id, description=_bars())
    core.config_store.request_save.assert_called_once_with()
    assert told == {
        (Resource.EFFECT, effect_id),
        (Resource.SCHEMA, f"effect/{effect_id}"),
        (Resource.VIRTUAL, STRIP),
        (Resource.SCENE, party),
        (Resource.PRESET, effect_id),
    }


# ---- what is stored and no longer fits, as after an import -----------------


def test_after_a_restart_all_of_it_starts(core: MagicMock, strip: Virtual) -> None:
    """Even where nothing mended the settings when the effect changed."""
    effect_id = _save(core, _bars(COUNT, FILL))
    stale: Json = {"count": 7, "fill": 0.3}
    core.virtuals.set_effect(STRIP, effect_id, cfg(stale))
    party = _scene(core, effect_id, dict(stale))
    wide = core.presets.create(effect_id, "Wide", dict(stale))
    stored = core.config.effect_definitions[effect_id]
    changed = _bars({"id": "count", "param": "softness"})
    stored.definition = dict(changed.document)
    core.effects.remove_type(effect_id)
    core.saved_effects = SavedEffects(core)

    light = reload_virtual(core, STRIP)
    assert _running(light) == {"count": 1}
    core.virtuals.clear_effect(STRIP)
    core.scenes.activate(party)
    assert _running(light) == {"count": 1}
    core.virtuals.clear_effect(STRIP)
    core.presets.apply(STRIP, effect_id, wide)
    assert _running(light) == {"count": 1}


def test_what_no_longer_fits_is_shown_as_it_would_run(
    core: MagicMock, strip: Virtual
) -> None:
    """In a scene and in a preset that nothing has mended."""
    effect_id = _save(core, _bars(COUNT_IS_SOFTNESS))
    core.virtuals.set_effect(STRIP, effect_id, cfg({"count": 1}))
    party = _scene(core, effect_id, {"count": 1})
    wide = core.presets.create(effect_id, "Wide", {"count": 1})
    stale: Json = {"count": 7, "fill": 0.3}
    entry = core.scenes.get_or_raise(party).virtuals[STRIP]
    entry.config = dict(stale)
    core.config.user_presets[effect_id][wide].config = dict(stale)

    shown = core.scenes.settings_started_by(entry)
    assert (shown.config["count"], "fill" in shown.config) == (1, False)
    assert core.scenes.is_active(party)
    preset = core.presets.get_or_raise(effect_id, wide)
    assert (preset.config["count"], "fill" in preset.config) == (1, False)


def test_settings_that_the_effect_would_refuse_are_shown_as_stored(
    core: MagicMock,
) -> None:
    effect_id = _save(core, _bars(COUNT))
    stored: Json = {"count": 7, "brightness": 9}
    assert core.effects.fitting(effect_id, stored) == stored


def test_what_was_mended_is_there_after_a_restart(
    core: MagicMock, strip: Virtual
) -> None:
    effect_id = _save(core, _bars(COUNT, FILL))
    core.virtuals.set_effect(STRIP, effect_id, cfg({"count": 7, "fill": 0.3}))
    core.saved_effects.update(effect_id, description=_bars(FILL))
    core.effects.remove_type(effect_id)
    core.saved_effects = SavedEffects(core)
    assert _running(reload_virtual(core, STRIP)) == {"fill": 0.3}
