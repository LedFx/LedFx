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
    SongMoment,
    Venue,
)
from ledfx.controls.controls import Controls
from ledfx.integrations import IntegrationManager
from ledfx.nowplaying.service import NowPlayingService
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from ledfx.venues import VenueManager
from tests.api_v2.virtuals_client import (
    BIRD,
    IDS,
    NO_VIRTUAL,
    Client,
    V,
    core_of,
    expect_problem,
)
from tests.test_utilities.virtuals_core import (
    add_virtual,
    cfg,
    enter_safe_mode,
    running_core,
)

S = "/api/v2/scenes"
PARTY = "scn_party00000"
MIRRORED = "scn_m1rr0red00"
CALM = "scn_ca1m000000"
NO_SCENE = "scn_n0svch0000"
CORNER = "vrt_c0rner0000"
BOTH = "vrt_b0th000000"
ONLY_PARTY = "pls_0n1yparty0"
EVENING = "pls_ev3n1ng000"
QUIET = "pls_qv1et00000"
EVERY_SCENE = "pls_every00000"
STAGE = "ven_stage00000"
BAR = "ven_bar0000000"
MUSIC = "int_mvs1c00000"
DESK = "int_desk000000"
LIGHTING_DESK = "int_11ghts0000"
SPARE = "int_spare00000"
ON_BIRD = "dmx_b1rd000000"
ON_STAGE = "dmx_stage00000"
UNUSABLE = "dmx_br0ken0000"
AT_PARTY = "mom_0000000001"
AT_CALM = "mom_0000000002"
BUTTON, FADER = "ctl_0000000001", "ctl_0000000002"
RAINBOW: dict[str, object] = {"type": "rainbow", "config": {}}
SHOWS_BIRD: dict[str, object] = {
    "type": "radial",
    "config": {"source_virtual": IDS.bird},
}
NOTHING: dict[str, object] = {
    "device_ids": [],
    "shortened_virtual_ids": [],
    "changed_virtual_ids": [],
    "scene_ids": [],
    "pad_set_ids": [],
    "now_playing": [],
    "dmx_mappings": [],
    "integration_ids": [],
    "control_mapping_ids": [],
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
    for core in running_core(monkeypatch, IDS):
        config = core.config
        config.scenes = {
            PARTY: scene("Party", {IDS.bird: RAINBOW, IDS.matrix: RAINBOW}),
            MIRRORED: scene("Mirrored", {IDS.matrix: SHOWS_BIRD}),
            CALM: scene("Calm", {IDS.matrix: RAINBOW}),
        }
        config.playlists = {
            ONLY_PARTY: playlist(ONLY_PARTY, PARTY, PARTY),
            EVENING: playlist(EVENING, CALM, PARTY),
            QUIET: playlist(QUIET, CALM),
            EVERY_SCENE: playlist(EVERY_SCENE),
        }
        config.venues = {
            STAGE: Venue.model_validate({"name": "Stage", "virtual_ids": [IDS.bird]}),
            BAR: Venue.model_validate({"name": "Bar", "virtual_ids": [IDS.matrix]}),
        }
        config.now_playing = NowPlayingConfig.model_validate(
            {
                "gradient": {"virtual_ids": [IDS.bird]},
                "album_art": {"virtual_ids": [IDS.matrix, IDS.bird]},
                "track_text": {"virtual_ids": [IDS.matrix]},
            }
        )
        config.song_moments = [
            SongMoment(id=AT_PARTY, scene_id=PARTY, title="Song", position_ms=1000),
            SongMoment(id=AT_CALM, scene_id=CALM, title="Song", position_ms=2000),
        ]
        party_filter = {"scene_id": PARTY}
        config.integrations = [
            IntegrationEntry(
                id=MUSIC,
                type="spotify",
                config={"name": "Music"},
            ),
            IntegrationEntry(
                id=DESK,
                type="qlc",
                config={"name": "Desk"},
                data=[
                    ["scene_activated", party_filter, True, {"1": 255}],
                    ["scene_activated", None, True, {"2": 255}],
                ],
            ),
            IntegrationEntry(
                id=LIGHTING_DESK,
                type="dmx_input",
                config={"name": "Lighting desk"},
                data={
                    "mappings": [
                        {"id": ON_BIRD, "type": "color", "virtual_id": IDS.bird},
                        {"id": ON_STAGE, "type": "color", "venue_id": STAGE},
                        {"id": UNUSABLE, "type": "color", "channels": "none"},
                    ]
                },
            ),
            IntegrationEntry(id=SPARE, type="spotify", config={"name": "Spare"}),
        ]
        core.scenes = SceneManager(core)
        core.playlists = PlaylistManager(core)
        core.venues = VenueManager(core)
        core.now_playing = NowPlayingService(core)
        config.control_mappings = [
            {
                "id": BUTTON,
                "control": {"type": "osc", "message": "/party"},
                "action": {"type": "start_scene", "scene_id": PARTY},
            },
            {
                "id": FADER,
                "control": {"type": "osc", "message": "/fader"},
                "action": {"type": "brightness", "virtual_id": IDS.bird},
            },
        ]
        core.controls = Controls(core)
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
    core.virtuals.set_effect(IDS.matrix, "radial", cfg({"source_virtual": IDS.bird}))
    scenes, venues = dumped(core.config.scenes), dumped(core.config.venues)

    assert await removal_of(v2_client, BIRD) == {
        **NOTHING,
        "virtual_ids": [IDS.bird],
        "changed_virtual_ids": [IDS.matrix],
        "scene_ids": [PARTY, MIRRORED],
        "pad_set_ids": [STAGE],
        "now_playing": ["gradient", "album_art"],
        "dmx_mappings": [{"integration_id": LIGHTING_DESK, "entry_ids": [ON_BIRD]}],
        "control_mapping_ids": [FADER],
    }

    await delete(v2_client, BIRD)
    assert changed(scenes, core.config.scenes) == [PARTY, MIRRORED]
    assert changed(venues, core.config.venues) == [STAGE]
    matrix = core.virtuals.get(IDS.matrix).active_effect
    assert (matrix.type, matrix.config.source_virtual) == ("radial", "")
    now_playing = core.config.now_playing
    assert (now_playing.gradient.virtual_ids, now_playing.gradient.enabled) == (
        [],
        False,
    )
    assert now_playing.album_art.virtual_ids == [IDS.matrix]
    assert now_playing.track_text.virtual_ids == [IDS.matrix]
    mappings = core.integrations.get(LIGHTING_DESK).stored_mappings()
    assert [mapping.id for mapping in mappings] == [ON_BIRD, ON_STAGE, UNUSABLE]


async def test_removing_a_virtual_that_a_temporary_effect_hides(
    v2_client: Client,
) -> None:
    """The effect that comes back afterwards names it. It isn't stored either."""
    core = core_of(v2_client)
    shows_bird = cfg({"source_virtual": IDS.bird})
    core.virtuals.set_effect(IDS.matrix, "radial", shows_bird, store=False)
    core.virtuals.set_effect(IDS.matrix, "rainbow", cfg({}), fallback=60, store=False)

    removal = await removal_of(v2_client, BIRD)

    assert removal["changed_virtual_ids"] == [IDS.matrix]


async def test_settings_only_remembered_are_not_a_change(v2_client: Client) -> None:
    core = core_of(v2_client)
    core.virtuals.set_effect(IDS.matrix, "radial", cfg({"source_virtual": IDS.bird}))
    core.virtuals.set_effect(IDS.matrix, "rainbow", cfg({}))

    assert (await removal_of(v2_client, BIRD))["changed_virtual_ids"] == []


async def test_removing_a_virtual_that_nothing_names(v2_client: Client) -> None:
    empty = await removal_of(v2_client, f"{V}/{IDS.empty}")

    assert empty == {**NOTHING, "virtual_ids": [IDS.empty]}


async def test_removing_a_devices_own_virtual(v2_client: Client) -> None:
    """It takes the device with it, and the virtuals it leaves without pixels."""
    core = core_of(v2_client)
    # It goes too, so what its effect names doesn't matter.
    shows_matrix = {"type": "radial", "config": {"source_virtual": IDS.matrix}}
    corner: list[list[object]] = [[IDS.matrix_device, 0, 9, False]]
    add_virtual(core, CORNER, "Corner", corner, effect=shows_matrix)
    both: list[list[object]] = [
        [IDS.matrix_device, 10, 19, False],
        [IDS.strip, 0, 9, False],
    ]
    add_virtual(core, BOTH, "Both", both)

    removal = await removal_of(v2_client, f"{V}/{IDS.matrix}")

    assert removal == {
        **NOTHING,
        "device_ids": [IDS.matrix_device],
        "virtual_ids": [IDS.matrix, CORNER],
        "shortened_virtual_ids": [BOTH],
        "scene_ids": [PARTY, MIRRORED, CALM],
        "pad_set_ids": [BAR],
        "now_playing": ["track_text", "album_art"],
    }
    await delete(v2_client, f"{V}/{IDS.matrix}")
    assert core.virtuals.ids() == [IDS.bird, IDS.mirror, IDS.empty, BOTH]
    assert core.devices.ids() == [IDS.strip]


# Scenes


async def test_removing_a_scene(v2_client: Client) -> None:
    core = core_of(v2_client)
    config = core.config
    config.startup_scene_id = PARTY
    config.startup_playlist_id = ONLY_PARTY
    config.silence_scene = SilenceSceneConfig(enabled=True, scene_id=PARTY)
    playlists = dumped(config.playlists)
    listeners = await (
        await v2_client.get(f"/api/v2/integrations/{DESK}/listeners")
    ).json()
    to_party, to_every_scene = (listener["id"] for listener in listeners)

    assert await removal_of(v2_client, f"{S}/{PARTY}") == {
        "playlist_ids": [ONLY_PARTY],
        "shortened_playlist_ids": [EVENING],
        "integrations": [
            {"integration_id": DESK, "entry_ids": [to_party]},
        ],
        "song_moment_ids": [AT_PARTY],
        "control_mapping_ids": [BUTTON],
        "startup_scene": True,
        "startup_playlist": True,
        "silence_scene": True,
    }

    await delete(v2_client, f"{S}/{PARTY}")
    assert changed(playlists, config.playlists) == [ONLY_PARTY, EVENING]
    assert ONLY_PARTY not in config.playlists
    assert (config.startup_scene_id, config.startup_playlist_id) == ("", "")
    assert (config.silence_scene.enabled, config.silence_scene.scene_id) == (
        False,
        None,
    )
    left = await (await v2_client.get(f"/api/v2/integrations/{DESK}/listeners")).json()
    assert [listener["id"] for listener in left] == [to_every_scene]
    moments = await (await v2_client.get("/api/v2/song-moments")).json()
    assert [moment["id"] for moment in moments] == [AT_CALM]


async def test_removing_a_scene_that_nothing_uses(v2_client: Client) -> None:
    assert await removal_of(v2_client, f"{S}/{MIRRORED}") == {
        "playlist_ids": [],
        "shortened_playlist_ids": [],
        "integrations": [],
        "song_moment_ids": [],
        "control_mapping_ids": [],
        "startup_scene": False,
        "startup_playlist": False,
        "silence_scene": False,
    }


@pytest.mark.parametrize("path", [f"{V}/{NO_VIRTUAL}", f"{S}/{NO_SCENE}"])
async def test_an_unknown_one_is_a_404(v2_client: Client, path: str) -> None:
    await expect_problem(await v2_client.get(f"{path}/removal"), 404, "not-found")


async def test_safe_mode_still_answers(v2_client: Client) -> None:
    enter_safe_mode(core_of(v2_client))

    assert (await v2_client.get(f"{BIRD}/removal")).status == 200
    assert (await v2_client.get(f"{S}/{PARTY}/removal")).status == 200
