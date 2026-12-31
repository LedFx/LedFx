"""A gradient with no colors: there is nothing to draw. In a setting it counts
as not set, wherever it comes from. LedFx saves none under a name."""

import json
import logging
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.models import Scene, SceneVirtual
from ledfx.configuration.store import QUARANTINE_FILE_NAME, ConfigStore
from ledfx.effect_builder.description import read_description
from ledfx.effects import Effect
from ledfx.effects.digitalrain2d import DigitalRain2d
from ledfx.effects.real_strobe import Strobe
from ledfx.effects.scan import ScanAudioEffect
from ledfx.errors import Invalid
from ledfx.saved_effects import SavedEffects
from ledfx.scenes import SceneManager
from tests.test_utilities.virtuals_core import running_core

EMPTY = "linear-gradient(90deg,)"
RED_TO_BLUE = "linear-gradient(90deg, #ff0000 0%, #0000ff 100%)"
STRIP = VirtualId("dj bird")


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch):
        core.scenes = SceneManager(core)
        yield core


def default_gradient(effect_type: type[Effect]) -> object:
    return effect_type.config_model().model_fields["gradient"].get_default()


def running_on_the_strip(ledfx: MagicMock) -> Effect:
    effect = ledfx.virtuals.get_or_raise(STRIP).active_effect
    assert isinstance(effect, Effect)
    return effect


@pytest.mark.parametrize("effect_type", [ScanAudioEffect, Strobe, DigitalRain2d])
def test_a_setting_has_its_default(
    effect_type: type[Effect], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, "ledfx.configuration.fields")

    config = effect_type.config_model().model_validate(
        {"gradient": EMPTY, "brightness": 0.5}
    )

    settings = config.as_dict()
    assert settings["gradient"] == default_gradient(effect_type)
    assert settings["brightness"] == 0.5
    [record] = caplog.records
    assert "gradient" in record.getMessage()


def test_a_scene_with_one_starts(ledfx: MagicMock) -> None:
    """A Scan that draws its color needs no gradient."""
    settings: dict[str, object] = {"gradient": EMPTY, "speed": 12}
    entry = SceneVirtual(type="scan", config=settings)
    scene_id = ledfx.scenes.create(Scene(name="Party", virtuals={STRIP: entry}))

    assert ledfx.scenes.start(scene_id) == {}

    effect = running_on_the_strip(ledfx)
    assert isinstance(effect, ScanAudioEffect)
    assert effect.config.speed == 12
    assert effect.config.gradient == default_gradient(ScanAudioEffect)
    assert ledfx.scenes.get_or_raise(scene_id).virtuals[STRIP].config == settings
    assert ledfx.scenes.is_active(scene_id)


def test_a_preset_with_one_starts(ledfx: MagicMock) -> None:
    preset_id = ledfx.presets.create("scan", "Mine", {"gradient": EMPTY, "speed": 12})

    ledfx.presets.apply(STRIP, "scan", preset_id)

    shown = ledfx.presets.matching_running_effect(STRIP)
    assert shown is not None
    assert shown.id == preset_id


def test_a_built_effect_with_one_can_be_used(ledfx: MagicMock) -> None:
    """In the node, whose default counts, and then in the dial that shows it."""
    ledfx.saved_effects = SavedEffects(ledfx)
    built = read_description(
        {
            "version": 1,
            "nodes": [{"id": "a", "type": "noise", "params": {"gradient": EMPTY}}],
            "output": "a",
            "dials": [{"id": "sparks", "node": "a", "param": "gradient"}],
        }
    )
    without = read_description(
        {
            "version": 1,
            "nodes": [{"id": "a", "type": "noise"}],
            "output": "a",
            "dials": [],
        }
    )
    assert built.nodes[0].params == without.nodes[0].params

    effect_type = ledfx.effects.get_class(ledfx.saved_effects.create("Mine", built).id)
    model = effect_type.config_model()
    default = model.model_validate({}).as_dict()["sparks"]
    assert default != EMPTY
    assert model.model_validate({"sparks": EMPTY}).as_dict()["sparks"] == default
    red_to_blue = model.model_validate({"sparks": RED_TO_BLUE})
    assert red_to_blue.as_dict()["sparks"] == RED_TO_BLUE


def test_none_is_saved_under_a_name(ledfx: MagicMock) -> None:
    with pytest.raises(Invalid) as refused:
        ledfx.palette.gradients.create("Nothing", EMPTY)
    assert refused.value.loc == ("body", "value")
    with pytest.raises(Invalid) as refused:
        ledfx.palette.gradients.save_by_name("Nothing", EMPTY)
    assert refused.value.loc == ("body", "value")


def test_a_saved_one_is_left_out_as_ledfx_starts(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    saved = {"name": "Nothing", "value": EMPTY}
    stored = {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "global_brightness": 0.5,
        "user_gradients": {
            "grd_abcdefghjk": saved,
            "grd_abcdefghjm": {"name": "Mine", "value": RED_TO_BLUE},
        },
    }
    (tmp_path / "config.json").write_text(json.dumps(stored), encoding="utf-8")

    store = ConfigStore.load(str(tmp_path))

    assert store.error is None  # no safe mode
    assert store.data.global_brightness == 0.5
    assert [*store.data.user_gradients] == ["grd_abcdefghjm"]
    assert "user_gradients.grd_abcdefghjk" in caplog.text
    record = json.loads((tmp_path / QUARANTINE_FILE_NAME).read_text(encoding="utf-8"))
    assert record["value"] == saved
