"""Pictures and a font that LedFx had until 3.0.0rc1: settings and requests can still
name them, and get what has replaced them."""

import json
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
from PIL import Image

from ledfx.api.virtual_effects import EffectsEndpoint
from ledfx.assets import BUILTIN_ASSETS_DIRECTORY, find_asset, thumbnail_key
from ledfx.configuration.store import ConfigStore
from ledfx.effects.gifplayer import FramesOfMatrixSize
from ledfx.effects.keybeat2d import OWN_BEAT_FRAMES, beat_frames_now
from ledfx.effects.utils.image_asset import load_image
from ledfx.effects.utils.words import FONT_MAPPINGS
from ledfx.presets import ledfx_presets
from ledfx.scenes import SceneManager
from ledfx.utils import builtin_src
from tests.api_v2.conftest import ServeCore
from tests.api_v2.test_import_of_hubs import import_by_v1, import_by_v2
from tests.api_v2.virtuals_client import BIRD, IDS, Client, core_of
from tests.test_utilities.fake_ledfx import fake_ledfx, give_real_store
from tests.test_utilities.v1_requests import call_v1
from tests.test_utilities.virtuals_core import running_core

Json = dict[str, object]
OLD_PICTURES = [
    "TVTestPattern.png",
    "blade.webp",
    "bruces1.gif",
    "bumble.gif",
    "caddy.gif",
    "cat-space.gif",
    "catfixed.gif",
    "dancing.gif",
    "moonman.gif",
    "phoebe.gif",
    "pixelart/akemi_resized.gif",
    "pixelart/chicken.gif",
    "pixelart/dj_bird.gif",
    "pixelart/fireworks.gif",
    "pixelart/moon_rainbow.gif",
    "saturday.webp",
    "skull.gif",
    "snoopy.gif",
    "sponge.gif",
    "zilla1.gif",
]
PICTURE_SETTINGS = {
    "gifplayer": "image_location",
    "imagespin": "image_source",
    "keybeat2d": "image_location",
}


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch, IDS):
        core.scenes = SceneManager(core)
        yield core


def shows_something(location: str, config_dir: str) -> bool:
    """Whether an effect gets a picture from there, and not the one that it has for a
    picture that is gone."""
    loaded = load_image(location, "", config_dir, FramesOfMatrixSize(16, 16, 0))
    return all(np.asarray(frame).max() > 60 for frame in loaded.frames)


@pytest.mark.parametrize("name", OLD_PICTURES)
def test_an_old_picture_shows_another(tmp_path: Path, name: str) -> None:
    for location in (
        f"builtin://{name}",
        f"./ledfx_assets/gifs/{name}",
        # As the presets of LedFx 2.0 had it
        f"/usr/lib/python3/site-packages/ledfx_assets/gifs/{name}",
        "C:\\LedFx\\data\\ledfx_assets\\gifs\\" + name.replace("/", "\\"),
    ):
        assert shows_something(location, str(tmp_path)), location
        # The page asks for its small picture by the same path.
        shown = find_asset(str(tmp_path), location)
        assert Path(shown).samefile(find_asset("", f"builtin://{name}"))
        assert thumbnail_key(location) == thumbnail_key(f"builtin://{name}")


@pytest.mark.parametrize("name", OLD_PICTURES)
def test_no_file_of_an_old_picture_is_left(name: str) -> None:
    file = Path(find_asset("", f"builtin://{name}"))
    assert file.is_file()
    assert not (file.parent / name).exists()
    # LedFx may have a small picture of the old one in its cache.
    assert name not in thumbnail_key(f"builtin://{name}")


@pytest.mark.parametrize("name", OLD_PICTURES)
def test_ones_own_picture_with_that_name_stays(tmp_path: Path, name: str) -> None:
    mine = tmp_path / "assets" / name
    mine.parent.mkdir(parents=True)
    picture_format = "PNG" if name.endswith(".png") else None
    Image.new("RGB", (4, 4), "red").save(mine, picture_format, lossless=True)
    assert Path(find_asset(str(tmp_path), name)).samefile(mine)
    loaded = load_image(name, "", str(tmp_path))
    assert loaded.image.size == (4, 4)


def test_ones_own_file_in_a_folder_of_that_name_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.utils._config_dir", str(tmp_path))
    relative = "photos/ledfx_assets/gifs/skull.gif"
    mine = tmp_path / "assets" / relative
    mine.parent.mkdir(parents=True)
    Image.new("RGB", (4, 4), "red").save(mine)
    for location in (relative, str(mine)):
        assert load_image(location, "", str(tmp_path)).image.size == (4, 4)


def test_ones_own_file_stays_however_windows_spells_its_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("ledfx.utils._config_dir", r"C:\Users\me\.ledfx")
    mine = "C:/Users/me/.ledfx/assets/ledfx_assets/gifs/skull.gif"
    assert builtin_src(mine) == mine
    assert builtin_src(mine.replace("/", "\\")) == mine.replace("/", "\\")


def test_an_old_picture_is_replaced_where_ledfx_is_beside_its_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """As installer/install.sh installs it."""
    monkeypatch.setattr("ledfx.utils._config_dir", "/home/me/.ledfx")
    packages = "/home/me/.ledfx/lib/python3.11/site-packages"
    old = f"{packages}/ledfx_assets/gifs/skull.gif"
    assert builtin_src(old) == "builtin://skull.gif"


def test_an_uploaded_picture_in_a_folder_of_that_name_is_still_found(
    tmp_path: Path,
) -> None:
    src = "ledfx_assets/gifs/skull.gif"
    mine = tmp_path / "assets" / src
    mine.parent.mkdir(parents=True)
    Image.new("RGB", (4, 4), "red").save(mine)
    assert Path(find_asset(str(tmp_path), src)).samefile(mine)
    assert thumbnail_key(src) == f"asset://{src}"


def test_beats_of_an_old_preset_fit_the_new_animation() -> None:
    cat = "builtin://catfixed.gif"
    of_the_preset = "2 7 12 18 23 29 33 38 42 47 51 57 61"
    assert beat_frames_now(cat, of_the_preset) == OWN_BEAT_FRAMES
    assert beat_frames_now(cat, "0 4") == "0 4"  # somebody's own numbers
    assert beat_frames_now(cat, "") == ""
    assert beat_frames_now("catfixed.gif", of_the_preset) == of_the_preset


@pytest.mark.parametrize("effect_type", PICTURE_SETTINGS)
def test_ledfx_own_presets_have_pictures_that_are_there(effect_type: str) -> None:
    for preset_id, preset in ledfx_presets[effect_type].items():
        src = preset["config"][PICTURE_SETTINGS[effect_type]]
        assert isinstance(src, str)
        file = Path(BUILTIN_ASSETS_DIRECTORY, src.removeprefix("builtin://"))
        assert file.is_file(), preset_id


@pytest.mark.parametrize("effect_type", PICTURE_SETTINGS)
async def test_both_apis_take_an_old_picture(
    v2_client: Client, effect_type: str
) -> None:
    setting = PICTURE_SETTINGS[effect_type]
    old = {setting: "builtin://skull.gif"}
    resp = await v2_client.put(
        f"{BIRD}/effect", json={"type": effect_type, "config": old}
    )
    assert resp.status == 200, await resp.text()
    status, answer = await call_v1(
        EffectsEndpoint(core_of(v2_client)),
        "POST",
        {"type": effect_type, "config": old},
        virtual_id=IDS.bird,
    )
    assert (status, answer["status"]) == (200, "success")
    # As it was given, so that an older LedFx finds its picture again
    assert answer["effect"]["config"][setting] == "builtin://skull.gif"


async def test_the_list_says_which_pictures_one_replaces(v2_client: Client) -> None:
    listed = await (await v2_client.get("/api/v2/assets?source=builtin")).json()
    replaced = [src for asset in listed for src in asset["replaces"]]
    assert sorted(replaced) == [f"builtin://{name}" for name in OLD_PICTURES]
    for src in replaced:
        content = await v2_client.get(f"/api/v2/images/content?src={src}")
        thumbnail = await v2_client.get(f"/api/v2/images/thumbnail?src={src}")
        assert (content.status, thumbnail.status) == (200, 200)


@pytest.mark.parametrize("effect_type", ["texter2d", "number"])
async def test_both_apis_take_the_old_font(v2_client: Client, effect_type: str) -> None:
    core = core_of(v2_client)
    body: Json = {"type": effect_type, "config": {"font": "Stop"}}
    resp = await v2_client.put(f"{BIRD}/effect", json=body)
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["effect"]["config"]["font"] == "Roboto Black"
    _, answer = await call_v1(EffectsEndpoint(core), "POST", body, virtual_id=IDS.bird)
    assert answer["effect"]["config"]["font"] == "Roboto Black"
    preset = {"name": "Mine", "config": {"font": "Stop"}}
    presets = f"/api/v2/effects/{effect_type}/presets"
    resp = await v2_client.post(presets, json=preset)
    assert resp.status == 201, await resp.text()
    ref = {"type": effect_type, "preset_id": (await resp.json())["id"]}
    resp = await v2_client.post(f"{BIRD}/apply-preset", json=ref)
    assert (await resp.json())["effect"]["config"]["font"] == "Roboto Black"


async def test_an_effect_of_ones_own_takes_the_old_font_and_picture(
    v2_client: Client,
) -> None:
    text = {"id": "a", "type": "text", "params": {"text": "Hi", "font": "Stop"}}
    picture = {
        "id": "b",
        "type": "picture",
        "params": {"image": "builtin://skull.gif"},
    }
    font: list[Json] = [{"id": "font", "node": "a", "param": "font"}]
    none: list[Json] = []
    for node, dials in ((text, font), (picture, none)):
        definition = {
            "version": 1,
            "nodes": [node],
            "output": node["id"],
            "dials": dials,
        }
        body = {"name": str(node["type"]), "definition": definition}
        resp = await v2_client.post("/api/v2/effects", json=body)
        saved = await resp.json()
        assert resp.status == 201, saved
        assert (saved["available"], saved["missing_pictures"]) == (True, [])
        config = {"font": "Stop"} if dials else {}
        resp = await v2_client.put(
            f"{BIRD}/effect", json={"type": saved["id"], "config": config}
        )
        assert resp.status == 200, await resp.text()


def load_from_disk(folder: Path, old: Json) -> ConfigStore:
    (folder / "config.json").write_text(json.dumps(old), encoding="utf-8")
    return ConfigStore.load(str(folder))


@pytest.mark.parametrize("way", ["from disk", "import by v1", "import by v2"])
async def test_a_config_of_ledfx_2_keeps_its_pictures(
    tmp_path: Path, serve_core: ServeCore, way: str
) -> None:
    """The names stay in it: LedFx 3.0.0rc1 then finds the old pictures again."""
    pictures = {"image_location": "builtin://zilla1.gif", "beat_frames": "2 7 10 15 21"}
    text = {"font": "Stop", "text": "Hi"}
    segments: list[object] = []
    old: Json = {
        "configuration_version": "2.3.6",
        "virtuals": [
            {
                "id": "matrix",
                "config": {"name": "Matrix", "rows": 8},
                "segments": segments,
                "effect": {"type": "keybeat2d", "config": pictures},
                "effects": {
                    "keybeat2d": {"type": "keybeat2d", "config": pictures},
                    "texter2d": {"type": "texter2d", "config": text},
                },
            }
        ],
        "user_presets": {"texter2d": {"mine": {"name": "Mine", "config": text}}},
    }
    if way == "from disk":
        store = load_from_disk(tmp_path, old)
    else:
        core = fake_ledfx()
        give_real_store(core, tmp_path)
        import_file = import_by_v1 if way == "import by v1" else import_by_v2
        await import_file(core, old, serve_core)
        store = ConfigStore.load(core.config_store.config_dir)
    raw = json.loads(store.serialise())
    [virtual] = raw["virtuals"]
    kept = virtual["effects"]["keybeat2d"]["config"]
    assert kept["image_location"] == "builtin://zilla1.gif"
    assert shows_something(kept["image_location"], str(tmp_path))
    [preset] = raw["user_presets"]["texter2d"].values()
    assert preset["config"]["font"] in {"Stop", *FONT_MAPPINGS}
