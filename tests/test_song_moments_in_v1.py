"""v1's exports have the moments of songs as the triggers of a Spotify integration."""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.api.config import ConfigEndpoint
from ledfx.configuration.fields import SceneId
from ledfx.configuration.models import LedFxConfig, Scene
from ledfx.integrations import IntegrationManager
from ledfx.integrations.spotify import Spotify
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from tests.test_utilities.fake_ledfx import fake_ledfx, give_real_store
from tests.test_utilities.v1_requests import call_v1

PARTY, CALM = "scn_party00000", "scn_ca1m000000"
Raw = dict[str, object]
OF_SPOTIFY: Raw = {
    "id": "mom_0000000001",
    "scene_id": PARTY,
    "title": "Song",
    "artist": "Band",
    "song_id": "abc",
    "duration_ms": None,
    "position_ms": 1000,
}
WITH_ITS_LENGTH: Raw = {
    **OF_SPOTIFY,
    "id": "mom_0000000002",
    "duration_ms": 200_000,
    "position_ms": 2000,
}
OF_ANOTHER_PLAYER: Raw = {
    **WITH_ITS_LENGTH,
    "id": "mom_0000000003",
    "scene_id": CALM,
    "song_id": None,
}
SECOND_ID = "mom_0000000005"
IN_CALM: Raw = {**OF_SPOTIFY, "id": SECOND_ID, "scene_id": CALM}
INTEGRATION: Raw = {"id": "int_1000000000", "type": "spotify", "active": True}
WITH_CALM: Raw = {**INTEGRATION, "id": "int_2000000000", "data": {CALM: {}}}


def core_with(folder: Path, moments: list[Raw], integrations: list[Raw]) -> MagicMock:
    core = fake_ledfx()
    give_real_store(core, folder)
    core.config_store.data = LedFxConfig.model_validate(
        {
            "scenes": {PARTY: {"name": "Party"}, CALM: {"name": "Calm"}},
            "integrations": integrations,
            "song_moments": moments,
        }
    )
    core.scenes = SceneManager(core)
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)
    return core


async def exported_by_v1(core: MagicMock) -> Raw:
    _status, config = await call_v1(ConfigEndpoint(core), "GET")
    return json.loads(json.dumps(config))


def without_ids(core: MagicMock) -> list[Raw]:
    return [moment.model_dump(exclude={"id"}) for moment in core.config.song_moments]


@pytest.mark.parametrize(
    ("moments", "integrations", "needs_its_own_key"),
    [
        ([], [INTEGRATION], False),
        ([OF_SPOTIFY], [INTEGRATION], False),
        ([OF_SPOTIFY, WITH_ITS_LENGTH], [INTEGRATION], True),
        ([OF_SPOTIFY, OF_ANOTHER_PLAYER], [INTEGRATION], True),
        ([OF_SPOTIFY], [], True),
        # Its name is "Song - Band - Guest", which could be another title.
        ([{**OF_SPOTIFY, "artist": "Band - Guest"}], [INTEGRATION], True),
        # One trigger for both.
        (
            [OF_SPOTIFY, {**OF_SPOTIFY, "id": SECOND_ID, "title": "2"}],
            [INTEGRATION],
            True,
        ),
        # The first starts, and is not the one of the first integration.
        ([IN_CALM, OF_SPOTIFY], [INTEGRATION, WITH_CALM], True),
        ([OF_SPOTIFY, IN_CALM], [INTEGRATION, WITH_CALM], False),
    ],
)
async def test_what_v1_exports_comes_back_whole(
    tmp_path: Path,
    moments: list[Raw],
    integrations: list[Raw],
    needs_its_own_key: bool,
) -> None:
    core = core_with(tmp_path, moments, integrations)
    before = without_ids(core)

    exported = await exported_by_v1(core)
    assert ("song_moments" in exported) == needs_its_own_key

    core.config.song_moments.clear()
    await core.settings.import_config(exported, take_access_settings=False)
    assert without_ids(core) == before
    assert core.config.migration_report is None


async def test_v2s_export_comes_back_with_the_same_ids(tmp_path: Path) -> None:
    core = core_with(
        tmp_path, [OF_SPOTIFY, WITH_ITS_LENGTH, OF_ANOTHER_PLAYER], [INTEGRATION]
    )
    before = list(core.config.song_moments)
    exported = core.settings.export(include_secrets=False)
    core.config.song_moments.clear()
    await core.settings.import_config(exported, take_access_settings=False)
    assert core.config.song_moments == before


async def test_v1_shows_the_triggers_as_ever(tmp_path: Path) -> None:
    core = core_with(tmp_path, [OF_SPOTIFY, OF_ANOTHER_PLAYER], [INTEGRATION])
    trigger = ["abc", "Song - Band", 1000]
    assert (await exported_by_v1(core))["integrations"] == [
        {**INTEGRATION, "data": {PARTY: {"abc-1000": trigger}}, "config": {}}
    ]
    spotify = core.integrations.get_of_type("int_1000000000", Spotify)
    assert spotify.data == {PARTY: {"name": "Party", "abc-1000": trigger}}


async def test_two_integrations_show_the_scenes_that_each_had(tmp_path: Path) -> None:
    """One that somebody adds in v1 begins without a trigger."""
    third: Raw = {**INTEGRATION, "id": "int_3000000000"}
    core = core_with(tmp_path, [OF_SPOTIFY, IN_CALM], [INTEGRATION, WITH_CALM, third])
    shown = [
        core.integrations.get_of_type(integration_id, Spotify).triggers.keys()
        for integration_id in ("int_1000000000", "int_2000000000", "int_3000000000")
    ]
    assert shown == [{PARTY}, {CALM}, set()]


async def test_a_moment_that_v1_moves_keeps_its_id_and_its_length(
    tmp_path: Path,
) -> None:
    core = core_with(tmp_path, [WITH_ITS_LENGTH], [INTEGRATION])
    spotify = core.integrations.get_of_type("int_1000000000", Spotify)
    spotify.move_trigger(CALM, "abc", "Song - Band", 2000)
    [moment] = core.config.song_moments
    assert moment.model_dump() == {**WITH_ITS_LENGTH, "scene_id": CALM}


async def test_a_trigger_of_two_scenes_is_moved_and_removed_whole(
    tmp_path: Path,
) -> None:
    """An older LedFx could store one moment for two scenes."""
    other = {**OF_SPOTIFY, "id": "mom_0000000004", "scene_id": CALM}
    core = core_with(tmp_path, [OF_SPOTIFY, other], [INTEGRATION])
    spotify = core.integrations.get_of_type("int_1000000000", Spotify)
    spotify.move_trigger(CALM, "abc", "Song - Band", 1000)
    assert [moment.scene_id for moment in core.config.song_moments] == [CALM]
    core.config.song_moments = [*core.config.song_moments, *core.config.song_moments]
    spotify.remove_trigger("abc-1000")
    assert core.config.song_moments == []


async def test_a_scene_that_is_deleted_takes_its_moments(tmp_path: Path) -> None:
    """Also with no Spotify integration."""
    core = core_with(tmp_path, [OF_SPOTIFY, OF_ANOTHER_PLAYER], [])
    core.playlists = PlaylistManager(core)
    await core.scenes.destroy(CALM)
    assert [moment.scene_id for moment in core.config.song_moments] == [PARTY]


@pytest.mark.parametrize("change", ["remove", "move"])
async def test_a_trigger_of_another_integration_stays(
    tmp_path: Path, change: str
) -> None:
    """In v1 each has its own, also at the same moment."""
    with_party: Raw = {**INTEGRATION, "data": {PARTY: {}}}
    core = core_with(tmp_path, [OF_SPOTIFY, IN_CALM], [with_party, WITH_CALM])
    first = core.integrations.get_of_type("int_1000000000", Spotify)
    second = core.integrations.get_of_type("int_2000000000", Spotify)
    trigger = {"abc-1000": ["abc", "Song - Band", 1000]}
    if change == "remove":
        first.remove_trigger("abc-1000")
        assert first.triggers == {PARTY: {}}
        assert second.triggers == {CALM: trigger}
    else:
        second.move_trigger(PARTY, "abc", "Song - Band", 1000)
        assert first.triggers[PARTY] == trigger
        assert second.triggers == {CALM: {}, PARTY: trigger}
        assert [moment.id for moment in core.config.song_moments] == [SECOND_ID]


async def test_a_moved_trigger_still_starts_before_the_other_integrations(
    tmp_path: Path,
) -> None:
    """Of two scenes at one moment, the first in the list starts."""
    other = "scn_0ther00000"
    with_party: Raw = {**INTEGRATION, "data": {PARTY: {}}}
    core = core_with(tmp_path, [OF_SPOTIFY, IN_CALM], [with_party, WITH_CALM])
    core.config.scenes[SceneId(other)] = Scene(name="Other")
    first = core.integrations.get_of_type("int_1000000000", Spotify)
    first.move_trigger(other, "abc", "Song - Band", 1000)
    assert [moment.scene_id for moment in core.config.song_moments] == [other, CALM]


async def test_v1_exports_what_it_cannot_read(tmp_path: Path) -> None:
    data: Raw = {CALM: ["unreadable"], PARTY: {"odd": ["abc", "Song", "five"]}}
    core = core_with(tmp_path, [], [{**INTEGRATION, "data": data}])
    [integration] = json.loads(json.dumps((await exported_by_v1(core))["integrations"]))
    assert integration["data"] == data


async def test_an_import_with_a_damaged_moment_takes_the_rest(tmp_path: Path) -> None:
    core = core_with(tmp_path, [], [])
    data = {PARTY: {"abc-1000": ["abc", "Song - Band", 1000]}}
    raw = {
        "schema_version": 15,
        "scenes": {PARTY: {"name": "Party"}},
        "integrations": [{**INTEGRATION, "data": data}],
        "song_moments": [{**OF_SPOTIFY, "scene_id": [PARTY]}, 5],
    }
    await core.settings.import_config(raw, take_access_settings=False)
    assert [moment.scene_id for moment in core.config.song_moments] == [PARTY]
