"""Integration names are unique, ignoring case and surrounding spaces, on
create and on rename (finding 18 of the ids plan: renames never checked
names); stored duplicates load and stay editable."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx.errors import Invalid, NotFound
from ledfx.integrations import IntegrationManager
from ledfx.integrations.qlc import QLC
from ledfx.names import NameInUse
from tests.test_integrations_manager import CONFIG
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.sentences import refused_with


@pytest.fixture
async def core() -> AsyncIterator[MagicMock]:
    """Integrations "Spotify" and "QLC+", both switched off."""
    core = fake_ledfx(CONFIG)
    core.loop = asyncio.get_running_loop()
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)
    yield core
    await core.integrations.close_all_connections()


def stored_names(core: MagicMock) -> dict[str, object]:
    return {entry.id: entry.config["name"] for entry in core.config.integrations}


@pytest.mark.parametrize("name", ["qlc+", " QLC+ "])
async def test_a_new_integration_may_not_take_a_name_in_use(
    core: MagicMock, name: str
) -> None:
    before = stored_names(core)
    with pytest.raises(NameInUse) as refused:
        core.integrations.add("spotify", {"name": name})
    assert refused.value.holder_name == "QLC+"
    assert stored_names(core) == before
    assert core.integrations.get("qlc-1") is None
    core.config_store.request_save.assert_not_called()


async def test_an_integration_needs_a_name(core: MagicMock) -> None:
    before = stored_names(core)
    with refused_with(Invalid, "integration_name_missing"):
        core.integrations.add("spotify", {"name": " "})
    with refused_with(Invalid, "integration_name_missing"):
        await core.integrations.update("spotify", {"name": ""})
    assert stored_names(core) == before
    core.config_store.request_save.assert_not_called()


async def test_an_update_may_not_take_another_integrations_name(
    core: MagicMock,
) -> None:
    with pytest.raises(NameInUse) as refused:
        await core.integrations.update("spotify", {"name": "qlc+"})
    assert refused.value.holder_name == "QLC+"
    assert stored_names(core)["spotify"] == "Spotify"
    assert core.integrations.get("spotify") is not None


async def test_an_integration_may_keep_its_name_or_change_its_case(
    core: MagicMock,
) -> None:
    await core.integrations.update("spotify", {"name": "Spotify"})
    await core.integrations.update("spotify", {"name": "SPOTIFY"})
    assert stored_names(core)["spotify"] == "SPOTIFY"


@dataclass
class SlowStop:
    """Control over the first disconnect of an integration."""

    started: asyncio.Event
    finish: asyncio.Event


@pytest.fixture
async def slow_stop(core: MagicMock, monkeypatch: pytest.MonkeyPatch) -> SlowStop:
    """QLC+ runs, and its first disconnect waits for finish, as for a
    websocket to close; a later one finds nothing left to close. update
    waits for it, and anything can happen meanwhile."""
    slow_stop = SlowStop(started=asyncio.Event(), finish=asyncio.Event())

    async def disconnect() -> None:
        if not slow_stop.started.is_set():
            slow_stop.started.set()
            await slow_stop.finish.wait()

    qlc = core.integrations.get("qlc")
    monkeypatch.setattr(QLC, "connect", AsyncMock())
    monkeypatch.setattr(qlc, "disconnect", disconnect)
    await core.integrations.set_active("qlc", True)
    return slow_stop


async def test_a_name_taken_while_the_old_one_stops_is_refused(
    core: MagicMock, slow_stop: SlowStop
) -> None:
    """The old one, still stored as active, starts again."""
    qlc = core.integrations.get("qlc")
    update = asyncio.create_task(core.integrations.update("qlc", {"name": "Desk"}))
    await slow_stop.started.wait()
    core.integrations.add("spotify", {"name": "desk"})
    slow_stop.finish.set()

    with pytest.raises(NameInUse) as refused:
        await update
    assert refused.value.holder_name == "desk"
    assert list(stored_names(core).values()) == ["Spotify", "QLC+", "desk"]
    assert core.integrations.get("qlc") is qlc
    assert qlc.active


async def test_an_integration_removed_while_it_stops_is_not_started_again(
    core: MagicMock, slow_stop: SlowStop
) -> None:
    """Not even when the name it was to get is taken as well."""
    qlc = core.integrations.get("qlc")
    update = asyncio.create_task(core.integrations.update("qlc", {"name": "Desk"}))
    await slow_stop.started.wait()
    await core.integrations.remove("qlc")
    core.integrations.add("spotify", {"name": "desk"})
    slow_stop.finish.set()

    with pytest.raises(NotFound):
        await update
    assert not qlc.active


async def test_an_integration_removed_while_it_stops_stays_removed(
    core: MagicMock, slow_stop: SlowStop
) -> None:
    update = asyncio.create_task(core.integrations.update("qlc", {"name": "Desk"}))
    await slow_stop.started.wait()
    await core.integrations.remove("qlc")
    slow_stop.finish.set()

    with pytest.raises(NotFound):
        await update
    assert core.integrations.get("qlc") is None
    assert stored_names(core) == {"spotify": "Spotify"}


async def test_an_integration_switched_off_while_it_stops_stays_off(
    core: MagicMock, slow_stop: SlowStop
) -> None:
    update = asyncio.create_task(core.integrations.update("qlc", {"name": "Desk"}))
    await slow_stop.started.wait()
    await core.integrations.set_active("qlc", False)
    slow_stop.finish.set()

    updated = await update
    assert not updated.active
    assert stored_names(core)["qlc"] == "Desk"


async def test_an_integration_updated_again_while_it_stops_keeps_running(
    core: MagicMock, slow_stop: SlowStop
) -> None:
    """The second update wins, and starts it: it is stored as active."""
    first = asyncio.create_task(core.integrations.update("qlc", {"name": "Desk"}))
    await slow_stop.started.wait()
    second = await core.integrations.update("qlc", {"name": "Shelf"})
    slow_stop.finish.set()

    with pytest.raises(NotFound):
        await first
    assert core.integrations.get("qlc") is second
    assert second.active
    assert stored_names(core)["qlc"] == "Shelf"


async def test_stored_duplicate_names_load_and_stay_editable() -> None:
    config: dict[str, object] = {
        "integrations": [
            {"id": "spotify", "type": "spotify", "config": {"name": "Spotify"}},
            {"id": "spotify-1", "type": "spotify", "config": {"name": "spotify "}},
        ]
    }
    core = fake_ledfx(config)
    core.loop = asyncio.get_running_loop()
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)

    await core.integrations.update(
        "spotify-1", {"name": "spotify ", "description": "Mine"}
    )

    assert stored_names(core) == {"spotify": "Spotify", "spotify-1": "spotify "}
    await core.integrations.update("spotify-1", {"name": "SPOTIFY"})
    assert stored_names(core) == {"spotify": "Spotify", "spotify-1": "SPOTIFY"}
    core.config_store.quarantine.assert_not_called()
    await core.integrations.close_all_connections()
