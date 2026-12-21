"""Scene and playlist names are unique, ignoring case and surrounding
spaces, on create and on rename; stored duplicates load and stay editable
(finding 18 of the ids plan: renames never checked names)."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.models import Playlist, Scene
from ledfx.errors import Conflict, Invalid
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import running_core


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


@pytest.fixture
def scenes(ledfx: MagicMock) -> SceneManager:
    """Scenes "Chill" and "Party", and a stored duplicate " party"."""
    ledfx.scenes = SceneManager(ledfx)
    ledfx.config.scenes["chill"] = Scene(name="Chill")
    ledfx.config.scenes["party"] = Scene(name="Party")
    ledfx.config.scenes["party-1"] = Scene(name=" party")
    return ledfx.scenes


def scene_names(ledfx: MagicMock) -> dict[str, str]:
    return {scene_id: scene.name for scene_id, scene in ledfx.config.scenes.items()}


@pytest.mark.parametrize("name", ["Chill", "CHILL", " chill "])
def test_a_new_scene_may_not_take_a_name_in_use(
    ledfx: MagicMock, scenes: SceneManager, name: str
) -> None:
    before = scene_names(ledfx)
    with pytest.raises(Conflict, match='A scene called "Chill" already exists'):
        scenes.create(Scene(name=name))
    assert scene_names(ledfx) == before
    ledfx.config_store.request_save.assert_not_called()


def test_a_scene_needs_a_name(ledfx: MagicMock, scenes: SceneManager) -> None:
    before = scene_names(ledfx)
    with pytest.raises(Invalid, match="A scene needs a name"):
        scenes.create(Scene(name="  "))
    with pytest.raises(Invalid, match="A scene needs a name"):
        scenes.rename("chill", "")
    with pytest.raises(Invalid, match="A scene needs a name"):
        scenes.replace("chill", Scene(name=""))
    assert scene_names(ledfx) == before
    ledfx.config_store.request_save.assert_not_called()


def test_a_stored_scene_without_a_name_can_be_saved_and_renamed(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    ledfx.config.scenes["default"] = Scene(name="")
    scenes.replace("default", Scene(name="", scene_tags="loud"))
    assert ledfx.config.scenes["default"].scene_tags == "loud"
    scenes.rename("default", "Loud")
    assert ledfx.config.scenes["default"].name == "Loud"


def test_a_scene_rename_may_not_take_another_scenes_name(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    with pytest.raises(Conflict, match='"Chill" already exists'):
        scenes.rename("party", "chill")
    with pytest.raises(Conflict, match='"Chill" already exists'):
        scenes.replace("party", Scene(name="Chill"))
    assert ledfx.config.scenes["party"].name == "Party"
    ledfx.config_store.request_save.assert_not_called()


def test_a_scene_may_keep_its_name_or_change_its_case(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    scenes.replace("chill", Scene(name="Chill", scene_tags="calm"))
    scenes.rename("chill", "CHILL")
    assert ledfx.config.scenes["chill"].name == "CHILL"


def test_stored_duplicate_scene_names_stay_editable(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    """The bundled UI updates a scene by sending its id and its name back."""
    scenes.replace("party-1", Scene(name=" party", scene_tags="loud"))
    assert ledfx.config.scenes["party-1"].scene_tags == "loud"
    assert ledfx.config.scenes["party-1"].name == " party"


def test_a_stored_duplicate_scene_may_change_the_case_of_its_name(
    ledfx: MagicMock, scenes: SceneManager
) -> None:
    scenes.rename("party-1", "PARTY")
    assert ledfx.config.scenes["party-1"].name == "PARTY"
    scenes.replace("party-1", Scene(name="party"))
    assert ledfx.config.scenes["party-1"].name == "party"
    assert ledfx.config.scenes["party"].name == "Party"


@pytest.fixture
def playlists() -> PlaylistManager:
    """Playlists "Evening" and "Morning"."""
    core = fake_ledfx(
        {
            "playlists": {
                "evening": {"id": "evening", "name": "Evening", "items": []},
                "morning": {"id": "morning", "name": "Morning", "items": []},
            }
        }
    )
    return PlaylistManager(core)


def playlist_names(playlists: PlaylistManager) -> dict[str, str]:
    return {
        playlist_id: playlist["name"]
        for playlist_id, playlist in playlists.list_playlists().items()
    }


@pytest.mark.parametrize("given_id", [None, "late"])
async def test_a_new_playlist_may_not_take_a_name_in_use(
    playlists: PlaylistManager, given_id: str | None
) -> None:
    before = playlist_names(playlists)
    with pytest.raises(Conflict, match='A playlist called "Evening" already exists'):
        await playlists.create_or_replace(
            {"id": given_id, "name": " evening", "items": []}
        )
    assert playlist_names(playlists) == before


@pytest.mark.parametrize("given_id", [None, "late", "morning"])
@pytest.mark.parametrize("blank", ["", "  "])
async def test_a_playlist_needs_a_name(
    playlists: PlaylistManager, given_id: str | None, blank: str
) -> None:
    before = playlist_names(playlists)
    with pytest.raises(Invalid, match="A playlist needs a name"):
        await playlists.create_or_replace({"id": given_id, "name": blank, "items": []})
    assert playlist_names(playlists) == before


async def test_a_playlist_update_may_not_take_another_playlists_name(
    playlists: PlaylistManager,
) -> None:
    with pytest.raises(Conflict, match='"Evening" already exists'):
        await playlists.create_or_replace(
            {"id": "morning", "name": "EVENING", "items": []}
        )
    assert playlist_names(playlists)["morning"] == "Morning"


async def test_a_playlist_may_keep_its_name_or_change_its_case(
    playlists: PlaylistManager,
) -> None:
    """The bundled UI's edit sends the playlist's id and name back."""
    await playlists.create_or_replace(
        {"id": "evening", "name": "Evening", "items": [], "default_duration_ms": 9000}
    )
    await playlists.create_or_replace({"id": "evening", "name": "EVENING", "items": []})
    assert playlist_names(playlists)["evening"] == "EVENING"


async def test_stored_playlists_keep_duplicate_names() -> None:
    core = fake_ledfx(
        {
            "playlists": {
                "a": {"id": "a", "name": "Evening", "items": []},
                "b": {"id": "b", "name": "evening ", "items": []},
            }
        }
    )
    playlists = PlaylistManager(core)
    assert playlist_names(playlists) == {"a": "Evening", "b": "evening "}
    assert isinstance(core.config.playlists["b"], Playlist)
    await playlists.create_or_replace({"id": "b", "name": "EVENING", "items": []})
    assert playlist_names(playlists) == {"a": "Evening", "b": "EVENING"}
