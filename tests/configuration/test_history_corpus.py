import glob
import json
import os
import shutil
from pathlib import Path

import pytest

from ledfx.configuration.half_emoji import json_dump
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.migrations.blender_parts import give_blenders_parts
from ledfx.configuration.migrations.hubs import give_devices_hubs
from ledfx.configuration.migrations.new_ids import give_new_ids
from ledfx.configuration.migrations.palette import give_the_palette_ids
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.models import Scene
from ledfx.configuration.store import QUARANTINE_FILE_NAME, ConfigStore
from ledfx.consts import LEGACY_CONFIGURATION_VERSION
from ledfx.ids import IdKind, is_id

HERE = os.path.dirname(__file__)
CORPUS = sorted(
    glob.glob(os.path.join(HERE, "..", "configs", "*.json"))
    + [
        f
        for f in glob.glob(os.path.join(HERE, "legacy", "v*.json"))
        if not f.endswith(".golden.json")
    ]
)


@pytest.mark.parametrize("source", CORPUS, ids=os.path.basename)
def test_every_known_config_loads_without_quarantine_and_round_trips(
    tmp_path: Path, source: str
) -> None:
    shutil.copy(source, tmp_path / "config.json")
    store = ConfigStore.load(str(tmp_path))
    assert store.error is None
    assert not (tmp_path / QUARANTINE_FILE_NAME).exists()
    first = store.serialise()
    reloaded = ConfigStore.load(str(tmp_path))
    assert reloaded.serialise() == first
    assert json.loads(first)["configuration_version"] == "2.3.6"


@pytest.mark.parametrize("name", ["灯", "灯\ud83d"], ids=["whole", "half_an_emoji"])
@pytest.mark.parametrize("source", CORPUS, ids=os.path.basename)
def test_a_config_is_saved_as_json_would_write_it(
    tmp_path: Path, source: str, name: str
) -> None:
    """pydantic writes it. An update of pydantic must not change people's files."""
    shutil.copy(source, tmp_path / "config.json")
    store = ConfigStore.load(str(tmp_path))
    store.data.scenes["scn_0123456789"] = Scene(name=name)
    settings = {
        **json_dump(store.data),
        "schema_version": CURRENT_SCHEMA_VERSION,
        "configuration_version": LEGACY_CONFIGURATION_VERSION,
    }
    assert store.serialise() == json.dumps(settings, ensure_ascii=False, indent=4)


@pytest.mark.parametrize("source", CORPUS, ids=os.path.basename)
def test_every_known_config_gets_ids_that_resolve(tmp_path: Path, source: str) -> None:
    shutil.copy(source, tmp_path / "config.json")
    config = ConfigStore.load(str(tmp_path)).data
    devices = {device.id for device in config.devices}
    virtuals = {virtual.id for virtual in config.virtuals}
    assert all(is_id(IdKind.DEVICE, device_id) for device_id in devices)
    assert all(is_id(IdKind.VIRTUAL, virtual_id) for virtual_id in virtuals)
    assert all(is_id(IdKind.SCENE, scene_id) for scene_id in config.scenes)
    assert all(is_id(IdKind.PLAYLIST, playlist_id) for playlist_id in config.playlists)
    for integration in config.integrations:
        assert is_id(IdKind.INTEGRATION, integration.id)
    for presets in config.user_presets.values():
        assert all(is_id(IdKind.USER_PRESET, preset_id) for preset_id in presets)

    for virtual in config.virtuals:
        assert {segment[0] for segment in virtual.segments} <= devices | {"gap"}
        assert virtual.is_device is False or virtual.is_device in devices
    for scene in config.scenes.values():
        assert set(scene.virtuals) <= virtuals


EVERY_PLUGIN = os.path.join(HERE, "..", "configs", "v2_3_6_every_plugin.json")


def test_every_plugin_2_3_6_config_keeps_every_entry(tmp_path: Path) -> None:
    # Written by 2.3.6's own schemas: every device, effect and integration type.
    # The round trip is pinned by the corpus test above, and what the step to
    # the palette changes by test_migration_palette.py.
    with open(EVERY_PLUGIN, encoding="utf-8") as file:
        written = give_the_palette_ids(json.load(file), MigrationReport())
    raw = json.loads(json.dumps(written))
    shutil.copy(EVERY_PLUGIN, tmp_path / "config.json")
    store = ConfigStore.load(str(tmp_path))
    assert store.error is None and store.quarantined == 0
    # Every id changes, and the order stays. What names an id is checked in
    # test_migration_new_ids_is_complete.py; here, only Blender and the scenes do.
    with_ids = give_new_ids(raw, MigrationReport())
    with_hubs = give_devices_hubs(with_ids, MigrationReport())
    # The settings of the Blender name no lights here.
    with_parts = give_blenders_parts(with_hubs, MigrationReport())
    expected = json.loads(json.dumps(with_parts))
    saved = json.loads(store.serialise())
    assert saved["hubs"] == expected["hubs"]
    for section in ("devices", "virtuals", "integrations"):
        assert len(saved[section]) == len(raw[section]), section
        for before, after in zip(expected[section], saved[section], strict=True):
            assert before["id"] == after["id"]
            assert before["config"].items() <= after["config"].items(), before["id"]
    raw = expected
    for virtual in raw["virtuals"]:
        kept = next(v for v in saved["virtuals"] if v["id"] == virtual["id"])
        assert kept.get("active") == virtual.get("active"), virtual["id"]
        assert kept["effect"] == virtual["effect"], virtual["id"]
        assert kept["effects"] == virtual["effects"], virtual["id"]
    for section in (
        "scenes",
        "playlists",
        "user_presets",
        "user_colors",
        "user_gradients",
        "sendspin_servers",
        "now_playing",
        "image_cache",
        "audio",
        "wled_preferences",
    ):
        assert raw[section].items() <= saved[section].items(), section
