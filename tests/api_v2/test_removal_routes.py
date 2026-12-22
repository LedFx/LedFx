"""GET …/removal of a virtual and of a scene says what the DELETE then does."""

from collections.abc import Iterator, Mapping
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel

from ledfx.configuration.models import (
    IntegrationEntry,
    NowPlayingConfig,
    Playlist,
    Scene,
    SilenceSceneConfig,
    Venue,
)
from ledfx.integrations import IntegrationManager
from ledfx.nowplaying.service import NowPlayingService
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from ledfx.venues import VenueManager
from tests.api_v2.virtuals_client import BIRD, Client, V, core_of, expect_problem
from tests.test_utilities.virtuals_core import (
    add_virtual,
    cfg,
    enter_safe_mode,
    running_core,
)

S = "/api/v2/scenes"
ON_BIRD = "dmx_b1rd000000"
ON_STAGE = "dmx_stage00000"
UNUSABLE = "dmx_br0ken0000"
RAINBOW: dict[str, object] = {"type": "rainbow", "config": {}}
SHOWS_BIRD: dict[str, object] = {
    "type": "radial",
    "config": {"source_virtual": "dj bird"},
}
NOTHING: dict[str, object] = {
    "device_ids": [],
    "shortened_virtual_ids": [],
    "changed_virtual_ids": [],
    "scene_ids": [],
    "venue_ids": [],
    "now_playing": [],
    "dmx_mappings": [],
}


def scene(name: str, virtuals: Mapping[str, object]) -> Scene:
    return Scene.model_validate({"name": name, "virtuals": virtuals})


def playlist(playlist_id: str, *scene_ids: str) -> Playlist:
    items = [{"scene_id": scene_id} for scene_id in scene_ids]
    return Playlist.model_validate(
        {"id": playlist_id, "name": playlist_id, "items": items}
    )


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch):
        config = core.config
        config.scenes = {
            "party": scene("Party", {"dj bird": RAINBOW, "matrix": RAINBOW}),
            "mirrored": scene("Mirrored", {"matrix": SHOWS_BIRD}),
            "calm": scene("Calm", {"matrix": RAINBOW}),
        }
        config.playlists = {
            "only-party": playlist("only-party", "party", "party"),
            "evening": playlist("evening", "calm", "party"),
            "quiet": playlist("quiet", "calm"),
            "every-scene": playlist("every-scene"),
        }
        config.venues = {
            "stage": Venue.model_validate(
                {"name": "Stage", "virtual_ids": ["dj bird"]}
            ),
            "bar": Venue.model_validate({"name": "Bar", "virtual_ids": ["matrix"]}),
        }
        config.now_playing = NowPlayingConfig.model_validate(
            {
                "gradient": {"virtual_ids": ["dj bird"]},
                "album_art": {"virtual_ids": ["matrix", "dj bird"]},
                "track_text": {"virtual_ids": ["matrix"]},
            }
        )
        party_filter = {"scene_id": "party"}
        config.integrations = [
            IntegrationEntry(
                id="music",
                type="spotify",
                config={"name": "Music"},
                data={
                    "party": {"song-1000": ["song", "Song", 1000]},
                    "calm": {"song-2000": ["song", "Song", 2000]},
                },
            ),
            IntegrationEntry(
                id="desk",
                type="qlc",
                config={"name": "Desk"},
                data=[
                    ["scene_activated", party_filter, True, {"1": 255}],
                    ["scene_activated", None, True, {"2": 255}],
                ],
            ),
            IntegrationEntry(
                id="lighting-desk",
                type="dmx_input",
                config={"name": "Lighting desk"},
                data={
                    "mappings": [
                        {"id": ON_BIRD, "type": "color", "virtual_id": "dj bird"},
                        {"id": ON_STAGE, "type": "color", "venue_id": "stage"},
                        {"id": UNUSABLE, "type": "color", "channels": "none"},
                    ]
                },
            ),
            IntegrationEntry(id="spare", type="spotify", config={"name": "Spare"}),
        ]
        core.scenes = SceneManager(core)
        core.playlists = PlaylistManager(core)
        core.venues = VenueManager(core)
        core.now_playing = NowPlayingService(core)
        core.integrations = IntegrationManager(core)
        core.integrations.create_from_config(config.integrations)
        yield core


async def removal_of(client: Client, path: str) -> dict[str, object]:
    before = core_of(client).config.model_dump()
    resp = await client.get(f"{path}/removal")
    assert resp.status == 200, await resp.text()
    assert core_of(client).config.model_dump() == before
    answer: dict[str, object] = await resp.json()
    return answer


async def delete(client: Client, path: str) -> None:
    resp = await client.delete(path)
    assert resp.status == 204, await resp.text()


def changed(before: Mapping[str, object], after: Mapping[str, BaseModel]) -> list[str]:
    """The keys whose value in after is not as in before, or that are gone."""
    now = {key: value.model_dump() for key, value in after.items()}
    return [key for key, value in before.items() if now.get(key) != value]


def dumped(models: Mapping[str, BaseModel]) -> dict[str, object]:
    return {key: model.model_dump() for key, model in models.items()}


# Virtuals


async def test_removing_a_virtual(v2_client: Client) -> None:
    core = core_of(v2_client)
    core.virtuals.set_effect("matrix", "radial", cfg({"source_virtual": "dj bird"}))
    scenes, venues = dumped(core.config.scenes), dumped(core.config.venues)

    assert await removal_of(v2_client, BIRD) == {
        **NOTHING,
        "virtual_ids": ["dj bird"],
        "changed_virtual_ids": ["matrix"],
        "scene_ids": ["party", "mirrored"],
        "venue_ids": ["stage"],
        "now_playing": ["gradient", "album_art"],
        "dmx_mappings": [{"integration_id": "lighting-desk", "entry_ids": [ON_BIRD]}],
    }

    await delete(v2_client, BIRD)
    assert changed(scenes, core.config.scenes) == ["party", "mirrored"]
    assert changed(venues, core.config.venues) == ["stage"]
    matrix = core.virtuals.get("matrix").active_effect
    assert (matrix.type, matrix.config.source_virtual) == ("radial", "")
    now_playing = core.config.now_playing
    assert (now_playing.gradient.virtual_ids, now_playing.gradient.enabled) == (
        [],
        False,
    )
    assert now_playing.album_art.virtual_ids == ["matrix"]
    assert now_playing.track_text.virtual_ids == ["matrix"]
    mappings = core.integrations.get("lighting-desk").stored_mappings()
    assert [mapping.id for mapping in mappings] == [ON_BIRD, ON_STAGE, UNUSABLE]


async def test_removing_a_virtual_that_a_temporary_effect_hides(
    v2_client: Client,
) -> None:
    """The effect that comes back afterwards names it. It isn't stored either."""
    core = core_of(v2_client)
    shows_bird = cfg({"source_virtual": "dj bird"})
    core.virtuals.set_effect("matrix", "radial", shows_bird, store=False)
    core.virtuals.set_effect("matrix", "rainbow", cfg({}), fallback=60, store=False)

    removal = await removal_of(v2_client, BIRD)

    assert removal["changed_virtual_ids"] == ["matrix"]


async def test_settings_only_remembered_are_not_a_change(v2_client: Client) -> None:
    core = core_of(v2_client)
    core.virtuals.set_effect("matrix", "radial", cfg({"source_virtual": "dj bird"}))
    core.virtuals.set_effect("matrix", "rainbow", cfg({}))

    assert (await removal_of(v2_client, BIRD))["changed_virtual_ids"] == []


async def test_removing_a_virtual_that_nothing_names(v2_client: Client) -> None:
    empty = await removal_of(v2_client, f"{V}/empty")

    assert empty == {**NOTHING, "virtual_ids": ["empty"]}


async def test_removing_a_devices_own_virtual(v2_client: Client) -> None:
    """It takes the device with it, and the virtuals it leaves without pixels."""
    core = core_of(v2_client)
    # It goes too, so what its effect names doesn't matter.
    shows_matrix = {"type": "radial", "config": {"source_virtual": "matrix"}}
    corner: list[list[object]] = [["matrix", 0, 9, False]]
    add_virtual(core, "corner", "Corner", corner, effect=shows_matrix)
    both: list[list[object]] = [["matrix", 10, 19, False], ["strip", 0, 9, False]]
    add_virtual(core, "both", "Both", both)

    removal = await removal_of(v2_client, f"{V}/matrix")

    assert removal == {
        **NOTHING,
        "device_ids": ["matrix"],
        "virtual_ids": ["matrix", "corner"],
        "shortened_virtual_ids": ["both"],
        "scene_ids": ["party", "mirrored", "calm"],
        "venue_ids": ["bar"],
        "now_playing": ["track_text", "album_art"],
    }
    await delete(v2_client, f"{V}/matrix")
    assert core.virtuals.ids() == ["dj bird", "mirror", "empty", "both"]
    assert core.devices.ids() == ["strip"]


# Scenes


async def test_removing_a_scene(v2_client: Client) -> None:
    core = core_of(v2_client)
    config = core.config
    config.startup_scene_id = "party"
    config.startup_playlist_id = "only-party"
    config.silence_scene = SilenceSceneConfig(enabled=True, scene_id="party")
    playlists = dumped(config.playlists)
    listeners = await (
        await v2_client.get("/api/v2/integrations/desk/listeners")
    ).json()
    to_party, to_every_scene = (listener["id"] for listener in listeners)

    assert await removal_of(v2_client, f"{S}/party") == {
        "playlist_ids": ["only-party"],
        "shortened_playlist_ids": ["evening"],
        "integrations": [
            {"integration_id": "music", "entry_ids": ["song-1000"]},
            {"integration_id": "desk", "entry_ids": [to_party]},
        ],
        "startup_scene": True,
        "startup_playlist": True,
        "silence_scene": True,
    }

    await delete(v2_client, f"{S}/party")
    assert changed(playlists, config.playlists) == ["only-party", "evening"]
    assert "only-party" not in config.playlists
    assert (config.startup_scene_id, config.startup_playlist_id) == ("", "")
    assert (config.silence_scene.enabled, config.silence_scene.scene_id) == (
        False,
        None,
    )
    left = await (await v2_client.get("/api/v2/integrations/desk/listeners")).json()
    assert [listener["id"] for listener in left] == [to_every_scene]
    triggers = await v2_client.get("/api/v2/integrations/music/triggers")
    assert [trigger["id"] for trigger in await triggers.json()] == ["song-2000"]


async def test_removing_a_scene_that_nothing_uses(v2_client: Client) -> None:
    assert await removal_of(v2_client, f"{S}/mirrored") == {
        "playlist_ids": [],
        "shortened_playlist_ids": [],
        "integrations": [],
        "startup_scene": False,
        "startup_playlist": False,
        "silence_scene": False,
    }


@pytest.mark.parametrize("path", [f"{V}/ghost", f"{S}/ghost"])
async def test_an_unknown_one_is_a_404(v2_client: Client, path: str) -> None:
    await expect_problem(await v2_client.get(f"{path}/removal"), 404, "not-found")


async def test_safe_mode_still_answers(v2_client: Client) -> None:
    enter_safe_mode(core_of(v2_client))

    assert (await v2_client.get(f"{BIRD}/removal")).status == 200
    assert (await v2_client.get(f"{S}/party/removal")).status == 200
