"""The IntegrationManager and its integrations say what changed."""

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from ledfx.devices.output_supervisor import OutputNotReady
from ledfx.errors import NotFound
from ledfx.integrations import IntegrationManager, Status
from ledfx.integrations.spotify import Spotify
from ledfx.trouble import TroubleCode
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.resource_changes import resource_changes
from tests.test_utilities.song_moments import with_song_moments

CHANGED = ("integration", "spotify", "changed")
REMOVED = ("integration", "spotify", "removed")


@pytest.fixture
async def ledfx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    """One Spotify integration, switched off. It connects at once."""

    async def connect(self: Spotify) -> None:
        self._show_connected(True)

    monkeypatch.setattr(Spotify, "connect", connect)
    ledfx = fake_ledfx(
        with_song_moments(
            {
                "scenes": {"party": {"name": "Party", "virtuals": {}}},
                "integrations": [
                    {
                        "id": "spotify",
                        "type": "spotify",
                        "config": {"name": "Spotify"},
                        "data": {"party": {"song1-0": ["song1", "Song One", 0]}},
                    }
                ],
            }
        )
    )
    ledfx.loop = asyncio.get_running_loop()
    ledfx.integrations = IntegrationManager(ledfx)
    ledfx.integrations.create_from_config(ledfx.config.integrations)
    yield ledfx
    await ledfx.integrations.close_all_connections()


def spotify(ledfx: MagicMock) -> Spotify:
    found = ledfx.integrations.get("spotify")
    assert isinstance(found, Spotify)
    return found


async def settled(ledfx: MagicMock) -> list[tuple[str, str | None, str]]:
    """What was fired once the tasks a change started have ended."""
    for _ in range(5):
        await asyncio.sleep(0)
    fired = resource_changes(ledfx)
    ledfx.events.fire_event.reset_mock()
    return fired


async def test_loading_the_stored_ones_changes_nothing(ledfx: MagicMock) -> None:
    assert await settled(ledfx) == []


async def test_a_new_one_changed(ledfx: MagicMock) -> None:
    added = ledfx.integrations.add("spotify", {"name": "My Spotify"})
    assert await settled(ledfx) == [("integration", added.id, "changed")]


async def test_one_switched_on_or_off_changed_and_tells_of_its_connection(
    ledfx: MagicMock,
) -> None:
    await ledfx.integrations.set_active("spotify", True)
    switched_on = resource_changes(ledfx)
    assert switched_on
    assert set(switched_on) == {CHANGED}
    while_connecting = len(switched_on)
    assert len(await settled(ledfx)) > while_connecting  # connected
    assert spotify(ledfx).status is Status.CONNECTED

    await ledfx.integrations.set_active("spotify", False)
    assert set(await settled(ledfx)) == {CHANGED}
    assert spotify(ledfx).status is Status.DISCONNECTED


async def test_one_that_starts_to_connect_changed(ledfx: MagicMock) -> None:
    await spotify(ledfx).activate()
    assert spotify(ledfx).status is Status.CONNECTING
    assert resource_changes(ledfx) == [CHANGED]


async def test_a_lost_and_a_regained_connection_changed_it(ledfx: MagicMock) -> None:
    await ledfx.integrations.set_active("spotify", True)
    await settled(ledfx)
    spotify(ledfx)._show_connected(False)
    assert await settled(ledfx) == [CHANGED]
    spotify(ledfx)._show_connected(True)
    assert await settled(ledfx) == [CHANGED]


async def test_an_address_that_is_not_found_changed_a_connecting_one(
    ledfx: MagicMock,
) -> None:
    qlc = ledfx.integrations.add("qlc", {"name": "QLC", "ip_address": "no-such-host"})
    not_found = AsyncMock(side_effect=OutputNotReady("it did not resolve"))
    with patch("ledfx.integrations.qlc.look_up", not_found):
        await ledfx.integrations.set_active(qlc.id, True)
        ledfx.events.fire_event.reset_mock()  # added, switched on, connecting
        assert await settled(ledfx) == [("integration", qlc.id, "changed")]
    assert qlc.status is Status.DISCONNECTED


async def test_a_new_reason_for_its_trouble_changed_it(ledfx: MagicMock) -> None:
    """Also while its status stays the same: it still tries to connect."""
    await ledfx.integrations.set_active("spotify", True)
    await settled(ledfx)
    spotify(ledfx)._show_connected(False)
    await settled(ledfx)
    for code, reason in (
        (TroubleCode.NO_ANSWER, "No answer from the broker"),
        (TroubleCode.WRONG_LOGIN, "The broker asks for a login"),
    ):
        spotify(ledfx)._failed(code, reason)
        assert await settled(ledfx) == [CHANGED]
        assert spotify(ledfx).status is Status.CONNECTING
    spotify(ledfx)._failed(TroubleCode.WRONG_LOGIN, "The broker asks for a login")
    assert await settled(ledfx) == []


async def test_the_same_status_again_says_nothing(ledfx: MagicMock) -> None:
    await spotify(ledfx).disconnect()
    assert await settled(ledfx) == []


async def test_a_new_config_changed_it(ledfx: MagicMock) -> None:
    await ledfx.integrations.update("spotify", {"name": "Renamed"})
    assert await settled(ledfx) == [CHANGED]


async def test_new_data_changed_it(ledfx: MagicMock) -> None:
    [moment] = ledfx.config.song_moments
    spotify(ledfx).delete_trigger("song1-0")
    ledfx.integrations.store_data("spotify")
    assert await settled(ledfx) == [("song_moment", moment.id, "removed"), CHANGED]


async def test_a_deleted_scene_changed_the_one_with_its_triggers(
    ledfx: MagicMock,
) -> None:
    ledfx.integrations.forget_scene("ghost")
    assert await settled(ledfx) == []
    ledfx.integrations.forget_scene("party")
    assert await settled(ledfx) == [CHANGED]


async def test_a_deleted_one_is_removed_and_says_nothing_as_it_stops(
    ledfx: MagicMock,
) -> None:
    await ledfx.integrations.set_active("spotify", True)
    await settled(ledfx)
    await ledfx.integrations.remove("spotify")
    assert await settled(ledfx) == [REMOVED]


async def test_one_deleted_while_it_is_switched_off_stays_removed(
    ledfx: MagicMock,
) -> None:
    """QLC+ is switched off once its websocket has closed."""
    qlc = ledfx.integrations.add("qlc", {"name": "QLC", "ip_address": "192.0.2.1"})
    with patch.object(qlc, "connect", AsyncMock()):
        await ledfx.integrations.set_active(qlc.id, True)
        await settled(ledfx)
    closed = asyncio.Event()
    with patch.object(qlc, "disconnect", closed.wait):
        switched_off = asyncio.create_task(ledfx.integrations.set_active(qlc.id, False))
        await asyncio.sleep(0)
        removed = asyncio.create_task(ledfx.integrations.remove(qlc.id))
        await asyncio.sleep(0)
        closed.set()
        with pytest.raises(NotFound):
            await switched_off
        await removed
    assert (await settled(ledfx))[-1] == ("integration", qlc.id, "removed")


async def test_a_refused_change_says_nothing(ledfx: MagicMock) -> None:
    with pytest.raises(NotFound):
        await ledfx.integrations.set_active("ghost", True)
    with pytest.raises(NotFound):
        await ledfx.integrations.remove("ghost")
    assert await settled(ledfx) == []
