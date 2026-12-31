"""References name live items: "virtuals", "scenes", "playlists" and
"devices" are enum sources whose validate hook refuses an id nothing has,
for API writes only (finding 9 of the ids plan: FromSource references
were never validated). Loading a stored config checks nothing."""

import asyncio
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from ledfx.configuration.fields import (
    RUNTIME_CONTEXT,
    EnumSource,
    get_enum_source,
    register_enum_source,
)
from ledfx.configuration.models import LedFxConfig, Playlist, Scene
from ledfx.core import LedFxCore
from ledfx.devices import DeviceManager
from ledfx.errors import UnknownId, field_error
from ledfx.log_queue import LogQueue
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.sentences import refused_with
from tests.test_utilities.virtuals_core import (
    install_virtuals,
    running_core,
    stop_virtuals,
)

SOURCE_NAMES = ("virtuals", "scenes", "playlists", "devices")


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """A core with the virtuals "dj bird", "mirror", "empty" and "matrix",
    a scene "chill" and a playlist "evening" that plays it."""
    for core in running_core(monkeypatch):
        core.config.scenes["chill"] = Scene(name="Chill")
        core.config.playlists["evening"] = Playlist(
            id="evening", name="Evening", items=[{"scene_id": "chill"}]
        )
        core.scenes = SceneManager(core)
        core.playlists = PlaylistManager(core)
        yield core


@pytest.fixture
def sources_put_back() -> Iterator[None]:
    """The sources registered before a test come back after it."""
    before: dict[str, EnumSource] = {}
    for name in SOURCE_NAMES:
        source = get_enum_source(name)
        assert source is not None, f"{name} has no source until a core starts"
        before[name] = source
    yield
    for name, source in before.items():
        register_enum_source(name, source)


@pytest.fixture
def registered(ledfx: MagicMock, sources_put_back: None) -> MagicMock:
    """The core's managers registered as the reference sources, as
    LedFxCore registers them."""
    register_enum_source("virtuals", ledfx.virtuals.enum_source())
    register_enum_source("scenes", ledfx.scenes.enum_source())
    register_enum_source("playlists", ledfx.playlists.enum_source())
    return ledfx


class ManagersAreUp(Exception):
    """Ends a core's start once it has its managers, before it loads
    devices and opens its port."""


@pytest.mark.usefixtures("sources_put_back")
def test_a_started_core_registers_its_managers_as_the_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    monkeypatch.setattr("ledfx.core.HttpServer", MagicMock())
    monkeypatch.setattr("ledfx.core.init_image_cache", MagicMock())
    monkeypatch.setattr(
        "ledfx.core.SilenceSceneController", MagicMock(side_effect=ManagersAreUp)
    )
    core = LedFxCore(str(tmp_path), offline_mode=True)
    try:
        with pytest.raises(ManagersAreUp):
            core.loop.run_until_complete(core.async_start())
        for name in SOURCE_NAMES:
            source = get_enum_source(name)
            assert source is not None
            assert check(source, "") == ""
            with pytest.raises(UnknownId):
                check(source, "ghost")
    finally:
        core.thread_executor.shutdown()
        core.loop.close()
        asyncio.set_event_loop(None)


def check(source: EnumSource, value: str) -> object:
    assert source.validate is not None
    return source.validate(value)


@pytest.mark.parametrize("value", ["mirror", ""])
def test_the_virtuals_source_takes_a_live_id_or_none(
    ledfx: MagicMock, value: str
) -> None:
    assert check(ledfx.virtuals.enum_source(), value) == value


def test_the_virtuals_source_refuses_an_id_nothing_has(ledfx: MagicMock) -> None:
    with refused_with(UnknownId, "light_id_unknown"):
        check(ledfx.virtuals.enum_source(), "ghost")


def test_the_scenes_source(ledfx: MagicMock) -> None:
    source = ledfx.scenes.enum_source()
    assert source.options() == ["chill"]
    assert check(source, "chill") == "chill"
    with refused_with(UnknownId, "scene_id_unknown"):
        check(source, "ghost")


def test_the_playlists_source(ledfx: MagicMock) -> None:
    source = ledfx.playlists.enum_source()
    assert source.options() == ["evening"]
    assert check(source, "evening") == "evening"
    with refused_with(UnknownId, "playlist_id_unknown"):
        check(source, "ghost")


async def test_the_devices_source() -> None:
    core = install_virtuals(fake_ledfx())
    core.loop = asyncio.get_running_loop()
    core.devices = DeviceManager(core, context_of_core(core))
    try:
        desk = await core.devices.add_new_device(
            "dummy", {"name": "Desk", "pixel_count": 10}
        )
        source = core.devices.enum_source()
        assert source.options() == [desk.id]
        assert check(source, desk.id) == desk.id
        with refused_with(UnknownId, "device_id_unknown"):
            check(source, "ghost")
    finally:
        stop_virtuals(core)


def field_and_key(refused: ValidationError) -> tuple[str | int, str]:
    [problem] = refused.errors()
    return problem["loc"][-1], field_error(problem).type


def test_a_write_naming_a_missing_scene_is_refused(registered: MagicMock) -> None:
    sent = {"id": "late", "name": "Late", "items": [{"scene_id": "ghost"}]}
    with pytest.raises(ValidationError) as refused:
        Playlist.model_validate(sent, context=RUNTIME_CONTEXT)
    assert field_and_key(refused.value) == ("scene_id", "scene_id_unknown")
    with pytest.raises(ValidationError) as refused:
        LedFxConfig.model_validate(
            {"startup_playlist_id": "ghost"}, context=RUNTIME_CONTEXT
        )
    assert field_and_key(refused.value) == (
        "startup_playlist_id",
        "playlist_id_unknown",
    )


def test_a_write_naming_live_items_or_none_passes(registered: MagicMock) -> None:
    sent = {"id": "late", "name": "Late", "items": [{"scene_id": "chill"}]}
    assert Playlist.model_validate(sent, context=RUNTIME_CONTEXT).items[0].scene_id == (
        "chill"
    )
    config = LedFxConfig.model_validate(
        {"startup_scene_id": "", "startup_playlist_id": "evening"},
        context=RUNTIME_CONTEXT,
    )
    assert config.startup_playlist_id == "evening"


def test_a_stored_config_loads_with_references_to_nothing(
    registered: MagicMock,
) -> None:
    """Load never checks a reference: a stale one stays as stored, as it
    did, and nothing is quarantined."""
    stored = {
        "startup_scene_id": "ghost",
        "silence_scene": {"scene_id": "ghost"},
        "playlists": {
            "late": {"id": "late", "name": "Late", "items": [{"scene_id": "ghost"}]}
        },
    }
    config = LedFxConfig.model_validate(stored)
    assert config.startup_scene_id == "ghost"
    assert config.silence_scene.scene_id == "ghost"
    assert config.playlists["late"].items[0].scene_id == "ghost"


def test_the_silence_scene_names_a_scene(registered: MagicMock) -> None:
    with pytest.raises(ValidationError) as refused:
        LedFxConfig.model_validate(
            {"silence_scene": {"scene_id": "ghost"}}, context=RUNTIME_CONTEXT
        )
    assert field_and_key(refused.value) == ("scene_id", "scene_id_unknown")
