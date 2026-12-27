"""GET /api/v2/assets/usage over real effects, scenes, presets and playlists."""

import os
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from ledfx.configuration.fields import PlaylistId, VirtualId
from ledfx.configuration.models import Playlist, Preset, Scene
from ledfx.effect_builder.description import read_description
from ledfx.scenes import SceneManager
from tests.api_v2.test_images_routes import png
from tests.api_v2.virtuals_client import Client, core_of, expect_problem
from tests.test_utilities.virtuals_core import cfg, running_core

USAGE = "/api/v2/assets/usage"
LED = "icons/led.png"
NOTHING: dict[str, list[object]] = {
    "virtual_ids": [],
    "scene_ids": [],
    "presets": [],
    "effect_ids": [],
    "playlist_ids": [],
}


@pytest.fixture
def v2_ledfx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    (tmp_path / "assets" / "icons").mkdir(parents=True)
    for path in (LED, "other.png"):
        (tmp_path / "assets" / path).write_bytes(png())
    (tmp_path / "assets" / "notes.txt").write_text("no picture")
    for core in running_core(monkeypatch):
        core.config_dir = str(tmp_path)
        core.scenes = SceneManager(core)
        yield core


async def usage_of(client: Client, path: str) -> dict[str, list[object]]:
    response = await client.get(USAGE, params={"path": path})
    assert response.status == 200, await response.text()
    return await response.json()


def scene(name: str, image: str = "Wallpaper", shows: str | None = None) -> Scene:
    effect = {"type": "imagespin", "config": {"image_source": shows}}
    return Scene.model_validate(
        {
            "name": name,
            "scene_image": image,
            "virtuals": {} if shows is None else {"dj bird": effect},
        }
    )


async def test_what_uses_a_picture(v2_client: Client) -> None:
    core = core_of(v2_client)
    core.virtuals.set_effect(
        VirtualId("mirror"), "gifplayer", cfg({"image_location": LED})
    )
    core.config.scenes.update(
        {
            "shows": scene("Shows it", shows=LED),
            "looks": scene("Has it as its image", image=LED),
            "v1": scene("Has it as v1 writes it", image=f"image: {LED}"),
            "ledfx_2": scene("From the page of LedFx 2", image=f"image:file:///{LED}"),
            "neither": scene("Neither", shows="other.png"),
        }
    )
    core.config.user_presets.update(
        {
            "keybeat2d": {"beat": Preset(name="Beat", config={"image_location": LED})},
            "gifplayer": {"built_in": Preset(name="Skull", config={})},
        }
    )
    for playlist_id, image in (("ply_0000000001", LED), ("ply_0000000002", None)):
        core.config.playlists[playlist_id] = Playlist(
            id=PlaylistId(playlist_id), name=playlist_id, items=[], image=image
        )

    assert await usage_of(v2_client, LED) == {
        "virtual_ids": ["mirror"],
        "scene_ids": ["shows", "looks", "v1", "ledfx_2"],
        "presets": [{"effect_id": "keybeat2d", "preset_id": "beat", "name": "Beat"}],
        "effect_ids": [],
        "playlist_ids": ["ply_0000000001"],
    }
    assert await usage_of(v2_client, "other.png") == {
        **NOTHING,
        "scene_ids": ["neither"],
    }


async def test_what_uses_a_picture_of_a_saved_effect(v2_client: Client) -> None:
    """With a dial for it, it is the lights and presets that choose one."""
    core = core_of(v2_client)
    nodes = [
        {"id": "a", "type": "picture", "params": {"image": f"./{LED}"}},
        {"id": "b", "type": "picture", "params": {"image": "builtin://skull.gif"}},
    ]
    dials = [{"id": "logo", "node": "b", "param": "image"}]
    definition = {"version": 1, "nodes": nodes, "output": "a", "dials": dials}
    effect_id = core.saved_effects.create("Logo", read_description(definition)).id
    core.virtuals.set_effect(VirtualId("mirror"), effect_id, cfg({"logo": LED}))
    core.virtuals.set_effect(VirtualId("dj bird"), effect_id, cfg({}))
    core.config.user_presets[effect_id] = {
        "other": Preset(name="Other", config={"logo": "other.png"})
    }
    assert await usage_of(v2_client, LED) == {
        **NOTHING,
        "virtual_ids": ["mirror"],
        "effect_ids": [effect_id],
    }
    assert await usage_of(v2_client, "other.png") == {
        **NOTHING,
        "presets": [{"effect_id": effect_id, "preset_id": "other", "name": "Other"}],
    }


@pytest.mark.parametrize("written", ["./icons/led.png", " icons//led.png ", "{folder}"])
async def test_however_the_path_is_written(
    v2_client: Client, tmp_path: Path, written: str
) -> None:
    """Old configs can have the whole path."""
    src = written.format(folder=tmp_path / "assets" / LED)
    core_of(v2_client).config.scenes["evening"] = scene("Evening", shows=src)
    for path in (LED, "./icons/led.png"):
        assert (await usage_of(v2_client, path))["scene_ids"] == ["evening"]


async def test_a_picture_that_is_shown_through_a_link(
    v2_client: Client, tmp_path: Path
) -> None:
    """Deleting one deletes the file, which both show."""
    link = tmp_path / "assets" / "link.png"
    try:
        link.symlink_to(tmp_path / "assets" / LED)
    except OSError:
        pytest.skip("this user can't make links")  # on Windows
    core_of(v2_client).config.scenes["evening"] = scene("Evening", shows="link.png")
    core_of(v2_client).config.scenes["party"] = scene("Party", shows=LED)
    for path in (LED, "link.png"):
        assert (await usage_of(v2_client, path))["scene_ids"] == ["evening", "party"]


@pytest.mark.parametrize("src", ["//nas/share/led.png", "../led.png", "/net/led.png"])
async def test_the_usage_looks_for_no_file_outside_the_assets(
    v2_client: Client, tmp_path: Path, src: str
) -> None:
    """On Windows that would call the computer in a network path."""
    core_of(v2_client).config.scenes["evening"] = scene("Evening", shows=src)
    with patch("os.path.realpath", wraps=os.path.realpath) as realpath:
        assert await usage_of(v2_client, LED) == NOTHING
    folder = str(tmp_path / "assets")
    assert all(call.args[0].startswith(folder) for call in realpath.call_args_list)


async def test_a_text_that_reads_as_the_path_is_no_use(v2_client: Client) -> None:
    core_of(v2_client).config.user_presets["texter2d"] = {
        "sign": Preset(name="Sign", config={"text": LED})
    }
    assert await usage_of(v2_client, LED) == NOTHING


async def test_an_effect_type_that_ledfx_does_not_know_is_no_use(
    v2_client: Client,
) -> None:
    """One of an extension that is gone, say: nothing tells which of its settings
    hold a picture."""
    core = core_of(v2_client)
    settings = {"image_source": LED}
    core.config.user_presets["gone"] = {"old": Preset(name="Old", config=settings)}
    core.config.scenes["old"] = Scene.model_validate(
        {
            "name": "Old",
            "virtuals": {"dj bird": {"type": "gone", "config": settings}},
        }
    )
    assert await usage_of(v2_client, LED) == NOTHING


@pytest.mark.parametrize(
    ("path", "status", "problem"),
    [
        ("gone.png", 404, "not-found"),
        ("notes.txt", 422, "validation"),
        ("../config.json", 422, "validation"),
    ],
)
async def test_the_usage_of_what_is_no_picture_of_the_users(
    v2_client: Client, path: str, status: int, problem: str
) -> None:
    response = await v2_client.get(USAGE, params={"path": path})
    await expect_problem(response, status, problem)
