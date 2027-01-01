"""The IntegrationManager reads each integration's public active flag,
and owns the integrations' config."""

import asyncio
import copy
import json
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock

import pytest

import ledfx.integrations as integrations_module
from ledfx.api import RestEndpoint
from ledfx.api.integration_qlc import QLCEndpoint
from ledfx.api.integration_spotify import QLCEndpoint as SpotifyEndpoint
from ledfx.api.integrations import IntegrationsEndpoint
from ledfx.configuration.models import IntegrationEntry
from ledfx.errors import Conflict, NotFound, SafeMode
from ledfx.events import Event, Events, LedFxShutdownEvent
from ledfx.ids import IdKind, id_from_number, ids_from, is_id
from ledfx.integrations import Integration, IntegrationManager
from ledfx.integrations.qlc import QLC, WEBSOCKET_CLOSE_TIMEOUT
from ledfx.integrations.spotify import Spotify
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.listed_ids import ListedIdSource
from tests.test_utilities.song_moments import stored_triggers, with_song_moments
from tests.test_utilities.stored_listeners import without_ids
from tests.test_utilities.virtuals_core import enter_safe_mode
from tests.v1_golden.harness import Step, build_app, replay


def integration(active: bool) -> MagicMock:
    """Only what the Integration class declares: its instance state (_active)
    is missing, so the manager must read the public property."""
    stand_in = MagicMock(spec=Integration)
    stand_in.active = active
    return stand_in


@pytest.fixture
def running() -> MagicMock:
    return integration(active=True)


@pytest.fixture
def stopped() -> MagicMock:
    return integration(active=False)


@pytest.fixture
def integrations(
    running: MagicMock, stopped: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> IntegrationManager:
    manager = IntegrationManager(fake_ledfx())
    monkeypatch.setattr(manager, "values", lambda: [running, stopped])
    return manager


async def test_activate_integrations_starts_only_the_active_ones(
    integrations: IntegrationManager, running: MagicMock, stopped: MagicMock
) -> None:
    await integrations.activate_integrations()

    running.activate.assert_awaited_once()
    stopped.activate.assert_not_awaited()


async def test_close_all_connections_stops_only_the_active_ones(
    integrations: IntegrationManager, running: MagicMock, stopped: MagicMock
) -> None:
    await integrations.close_all_connections()

    running.deactivate_and_wait.assert_awaited_once()
    stopped.deactivate_and_wait.assert_not_awaited()


async def never_ends() -> None:
    await asyncio.Event().wait()


async def test_a_connection_slow_to_close_holds_up_no_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LedFx's stop cancels what is still closing: one that waited its turn
    would stay connected after a restart."""
    slow, other = integration(active=True), integration(active=True)
    slow.deactivate_and_wait.side_effect = never_ends
    manager = IntegrationManager(fake_ledfx())
    monkeypatch.setattr(manager, "values", lambda: [slow, other])

    closing = asyncio.create_task(manager.close_all_connections())
    for _ in range(3):
        await asyncio.sleep(0)
    closing.cancel()

    other.deactivate_and_wait.assert_awaited_once()


async def test_a_connection_that_never_closes_is_given_up(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(integrations_module, "CLOSE_TIMEOUT", 0.01)
    slow = integration(active=True)
    slow.log_name = "desk"
    slow.deactivate_and_wait.side_effect = never_ends
    manager = IntegrationManager(fake_ledfx())
    monkeypatch.setattr(manager, "values", lambda: [slow])

    await asyncio.wait_for(manager.close_all_connections(), 1)

    assert "desk did not close its connection" in caplog.text


async def test_a_failing_close_stops_no_other(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    failing, other = integration(active=True), integration(active=True)
    failing.log_name = "desk"
    failing.deactivate_and_wait.side_effect = OSError("no route")
    manager = IntegrationManager(fake_ledfx())
    monkeypatch.setattr(manager, "values", lambda: [failing, other])

    await manager.close_all_connections()

    other.deactivate_and_wait.assert_awaited_once()
    assert "desk failed to close its connection" in caplog.text


# The v1 writes go through the IntegrationManager's commands: each is
# refused in safe mode, and saves the config when made.

CONFIG: dict[str, object] = {
    "scenes": {"party": {"name": "Party", "virtuals": {}}},
    "integrations": [
        {
            "id": "spotify",
            "type": "spotify",
            "config": {"name": "Spotify"},
            "data": {"party": {"song1-0": ["song1", "Song One", 0]}},
        },
        {
            "id": "qlc",
            "type": "qlc",
            "config": {"name": "QLC+"},
            "data": [["effect_set", {"effect_name": "Rainbow"}, True, {"1": 255}]],
        },
    ],
}


@pytest.fixture
async def core() -> AsyncIterator[MagicMock]:
    """A fake core whose real IntegrationManager holds a Spotify and a QLC+
    integration, both switched off. Spotify is the one switched on: it
    only looks for a Soloist on this computer."""
    core = fake_ledfx(with_song_moments(CONFIG))
    core.loop = asyncio.get_running_loop()
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)
    yield core
    await core.integrations.close_all_connections()


def stored(core: MagicMock, integration_id: str) -> IntegrationEntry:
    return next(
        entry for entry in core.config.integrations if entry.id == integration_id
    )


def integration_named(core: MagicMock, integration_id: str) -> Integration:
    integration = core.integrations.get(integration_id)
    assert integration is not None
    return integration


async def test_set_active_switches_an_integration_on_and_stores_it(
    core: MagicMock,
) -> None:
    await core.integrations.set_active("spotify", True)

    assert integration_named(core, "spotify").active
    assert stored(core, "spotify").active
    core.config_store.request_save.assert_called_once()


async def test_add_stores_a_new_integration_switched_off(core: MagicMock) -> None:
    added = core.integrations.add("spotify", {"name": "My Spotify"})

    assert is_id(IdKind.INTEGRATION, added.id)
    assert not added.active
    assert stored(core, added.id).config == {
        "name": "My Spotify",
        "description": "Activate scenes with Spotify",
        "port": 9090,
    }
    core.config_store.request_save.assert_called_once()


async def test_a_new_one_never_gets_the_id_of_one_that_did_not_load(
    core: MagicMock,
) -> None:
    """Deleting it would then delete the other one too."""
    gone_id = id_from_number(IdKind.INTEGRATION, 1)
    gone = IntegrationEntry(id=gone_id, type="gone", config={"name": "Old"})
    core.config.integrations.append(gone)
    with ids_from(ListedIdSource(iter([1, 2]))):
        added = core.integrations.add("qlc", {"name": "Desk"})
    assert added.id == id_from_number(IdKind.INTEGRATION, 2)
    assert core.integrations.not_loaded() == [gone]
    await core.integrations.remove(added.id)
    assert gone in core.config.integrations


async def test_update_keeps_the_stored_data_and_restarts_a_running_one(
    core: MagicMock,
) -> None:
    await core.integrations.set_active("spotify", True)

    updated = await core.integrations.update("spotify", {"name": "Renamed"})

    assert updated is integration_named(core, "spotify")
    assert updated.active
    assert updated.data == {
        "party": {"name": "Party", "song1-0": ["song1", "Song One", 0]}
    }
    assert stored(core, "spotify").config == {"name": "Renamed"}


@pytest.fixture
def events(core: MagicMock) -> Events:
    """The real event bus for core, with its integrations loaded again on it."""
    core.events = Events(core)
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)
    return core.events


@pytest.mark.parametrize("change", ["switched on", "updated", "added"])
async def test_nothing_connects_once_ledfx_stops(
    core: MagicMock, events: Events, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """LedFx still answers requests early in a stop. What they switch on is
    stored for the next start; a connection opened now would outlive an in-place
    restart."""
    connect = AsyncMock()
    monkeypatch.setattr(Spotify, "connect", connect)
    integration_id = "spotify"
    if change == "updated":
        await core.integrations.set_active("spotify", True)
        await asyncio.sleep(0)
        connect.reset_mock()
    events.fire_event(LedFxShutdownEvent())
    if change == "added":
        integration_id = core.integrations.add("spotify", {"name": "New"}).id
    if change == "updated":
        await core.integrations.update("spotify", {"name": "Renamed"})
    else:
        await core.integrations.set_active(integration_id, True)
    for _ in range(3):
        await asyncio.sleep(0)
    connect.assert_not_awaited()
    assert stored(core, integration_id).active


async def test_a_replaced_or_deleted_qlc_listens_to_no_event(
    core: MagicMock, events: Events
) -> None:
    await core.integrations.update("qlc", {"name": "QLC+", "port": 9998})
    assert len(events._listeners[Event.EFFECT_SET]) == 1

    await core.integrations.remove("qlc")
    assert not events.has_listeners(Event.EFFECT_SET)


def test_a_stop_waits_as_long_as_qlc_may_take_to_close() -> None:
    assert integrations_module.CLOSE_TIMEOUT > WEBSOCKET_CLOSE_TIMEOUT


async def test_remove_deletes_the_integration_and_its_entry(core: MagicMock) -> None:
    await core.integrations.remove("qlc")

    assert core.integrations.get("qlc") is None
    assert [entry.id for entry in core.config.integrations] == ["spotify"]
    core.config_store.request_save.assert_called_once()


async def test_store_data_keeps_a_copy_of_the_integrations_data(
    core: MagicMock,
) -> None:
    spotify = integration_named(core, "spotify")
    assert isinstance(spotify, Spotify)
    core.integrations.store_data("spotify")

    assert stored(core, "spotify").data == {"party": {}}
    # v1 takes any JSON. This one is no moment of a song, so it stays there.
    spotify.add_trigger("party", "song2", "Song Two", "five")
    assert stored(core, "spotify").data == {"party": {}}
    core.config_store.request_save.assert_called_once()


async def test_get_of_type_finds_only_that_type(core: MagicMock) -> None:
    assert core.integrations.get_of_type("spotify", Spotify).id == "spotify"
    with pytest.raises(NotFound, match="QLC integration 'spotify' not found"):
        core.integrations.get_of_type("spotify", QLC)
    with pytest.raises(NotFound, match="'ghost'"):
        core.integrations.get_of_type("ghost", QLC)


async def test_each_trigger_command_is_stored(core: MagicMock) -> None:
    spotify = core.integrations.get_of_type("spotify", Spotify)
    save = core.config_store.request_save

    spotify.create_trigger("party", "song2", "Song Two", 5)
    assert stored_triggers(core) == {
        "party": {
            "song1-0": ["song1", "Song One", 0],
            "song2-5": ["song2", "Song Two", 5],
        }
    }
    core.scenes.names_by_id.return_value = {"party": "Party night"}
    with pytest.raises(Conflict, match="already belongs to scene party") as taken:
        spotify.create_trigger("chill", "song2", "Song Two", 5)
    assert taken.value.message is not None
    assert taken.value.message.key == "spotify_trigger_taken"
    assert taken.value.message.values == {"scene": "Party night"}
    spotify.move_trigger("chill", "song2", "Song 2", 5)
    spotify.remove_trigger("song1-0")
    assert stored_triggers(core) == {
        "party": {},
        "chill": {"song2-5": ["song2", "Song 2", 5]},
    }
    save.assert_called()
    save.reset_mock()

    with pytest.raises(NotFound, match="Trigger 'song1-0'"):
        spotify.remove_trigger("song1-0")
    with pytest.raises(NotFound, match="Trigger 'song9-0'"):
        spotify.move_trigger("party", "song9", "Song Nine", 0)
    core.scenes.get.return_value = None
    with pytest.raises(NotFound, match="Scene 'ghost'"):
        spotify.create_trigger("ghost", "song9", "Song Nine", 0)
    save.assert_not_called()


async def test_each_event_command_is_stored(core: MagicMock) -> None:
    qlc = core.integrations.get_of_type("qlc", QLC)
    rainbow = {"effect_name": "Rainbow"}

    qlc.save_event("effect_set", rainbow, active=False, payload={"1": 255})
    qlc.save_event("effect_cleared", {}, active=True, payload={"1": 0})
    assert without_ids(stored(core, "qlc").data) == [
        ["effect_set", rainbow, False, {"1": 255}],
        ["effect_cleared", {}, True, {"1": 0}],
    ]
    qlc.remove_event("effect_set", rainbow)
    assert without_ids(stored(core, "qlc").data) == [
        ["effect_cleared", {}, True, {"1": 0}]
    ]
    assert qlc.find_event("effect_set", rainbow) is None
    assert core.config_store.request_save.call_count == 3


async def test_safe_mode_refuses_every_trigger_and_event_command(
    core: MagicMock,
) -> None:
    spotify = core.integrations.get_of_type("spotify", Spotify)
    qlc = core.integrations.get_of_type("qlc", QLC)
    rainbow = {"effect_name": "Rainbow"}
    before = copy.deepcopy((stored_triggers(core), qlc.stored_data))
    enter_safe_mode(core)

    with pytest.raises(SafeMode):
        spotify.create_trigger("party", "song2", "Song Two", 5)
    with pytest.raises(SafeMode):
        spotify.move_trigger("party", "song1", "Renamed", 0)
    with pytest.raises(SafeMode):
        spotify.remove_trigger("song1-0")
    with pytest.raises(SafeMode):
        qlc.save_event("effect_set", rainbow, active=False, payload={})
    with pytest.raises(SafeMode):
        qlc.remove_event("effect_set", rainbow)

    assert (stored_triggers(core), qlc.stored_data) == before


async def test_the_commands_raise_not_found_for_a_missing_integration(
    core: MagicMock,
) -> None:
    with pytest.raises(NotFound):
        await core.integrations.set_active("ghost", True)
    with pytest.raises(NotFound):
        await core.integrations.update("ghost", {})
    with pytest.raises(NotFound):
        await core.integrations.remove("ghost")
    with pytest.raises(NotFound):
        core.integrations.store_data("ghost")
    core.config_store.request_save.assert_not_called()


async def test_safe_mode_refuses_every_command_and_changes_nothing(
    core: MagicMock,
) -> None:
    before = core.config.model_copy(deep=True).integrations
    enter_safe_mode(core)

    with pytest.raises(SafeMode):
        await core.integrations.set_active("spotify", True)
    with pytest.raises(SafeMode):
        core.integrations.add("spotify", {"name": "New"})
    with pytest.raises(SafeMode):
        await core.integrations.update("qlc", {"name": "Desk"})
    with pytest.raises(SafeMode):
        await core.integrations.remove("qlc")
    with pytest.raises(SafeMode):
        core.integrations.store_data("qlc")

    assert core.config.integrations == before
    assert [integration.id for integration in core.integrations.values()] == [
        "spotify",
        "qlc",
    ]
    assert not integration_named(core, "spotify").active
    core.config_store.request_save.assert_not_called()


ENDPOINTS: tuple[type[RestEndpoint], ...] = (
    IntegrationsEndpoint,
    QLCEndpoint,
    SpotifyEndpoint,
)
RAINBOW_SET = {"event_type": "effect_set", "event_filter": {"effect_name": "Rainbow"}}
SONG_TWO = {
    "scene_id": "party",
    "song_id": "song2",
    "song_name": "Song Two",
    "song_position": 0,
}

# Each v1 request that changes an integration or what it stores.
V1_INTEGRATION_WRITES: dict[str, Step] = {
    "switch on": ("PUT", "/api/integrations", {"id": "spotify"}),
    "create": ("POST", "/api/integrations", {"type": "spotify", "config": {}}),
    "update": (
        "POST",
        "/api/integrations",
        {"id": "qlc", "type": "qlc", "config": {"name": "Desk"}},
    ),
    "delete": ("DELETE", "/api/integrations", {"id": "qlc"}),
    "qlc listener off": ("PUT", "/api/integrations/qlc/qlc", RAINBOW_SET),
    "qlc listener added": (
        "POST",
        "/api/integrations/qlc/qlc",
        {**RAINBOW_SET, "qlc_payload": {"2": 0}},
    ),
    "qlc listener deleted": ("DELETE", "/api/integrations/qlc/qlc", RAINBOW_SET),
    "spotify trigger added": ("POST", "/api/integrations/spotify/spotify", SONG_TWO),
    "spotify trigger moved": (
        "PUT",
        "/api/integrations/spotify/spotify",
        {**SONG_TWO, "song_id": "song1", "song_name": "Song 1"},
    ),
    "spotify trigger deleted": (
        "DELETE",
        "/api/integrations/spotify/spotify",
        {"trigger_id": "song1-0"},
    ),
}


@pytest.mark.parametrize(
    "step", list(V1_INTEGRATION_WRITES.values()), ids=list(V1_INTEGRATION_WRITES)
)
async def test_v1_integration_writes_are_refused_in_safe_mode(
    core: MagicMock, step: Step
) -> None:
    """A change that could never be saved is refused, not made to the
    running integration only."""
    before = core.config.model_copy(deep=True).integrations
    running_data = {
        integration.id: copy.deepcopy(integration.stored_data)
        for integration in core.integrations.values()
    }
    enter_safe_mode(core)

    records = await replay(build_app(core, ENDPOINTS), [step])

    assert records == [
        {
            "request": list(step),
            "status": 200,
            "body": '{"status": "failed", "payload": {"type": "error", "reason": '
            '"Config changes are disabled in safe mode: config.json is not '
            'valid JSON"}}',
        }
    ]
    assert core.config.integrations == before
    assert {
        integration.id: integration.stored_data
        for integration in core.integrations.values()
    } == running_data
    assert not integration_named(core, "spotify").active
    core.config_store.request_save.assert_not_called()


@pytest.mark.parametrize("kind", ["mqtt", "mqtt_hass"])
async def test_v1_refuses_a_new_wildcard_in_the_topic_and_keeps_a_stored_one(
    core: MagicMock, kind: str
) -> None:
    old = IntegrationEntry(
        id="int_st0red0000", type=kind, config={"name": "Old", "topic": "home/#"}
    )
    core.config.integrations.append(old)
    core.integrations.create_from_config([old])
    endpoints = build_app(core, ENDPOINTS)

    async def answer(id: str | None, topic: str) -> dict[str, object]:
        config = {"name": "New name" if id else "New", "topic": topic}
        body = {"id": id, "type": kind, "config": config}
        [record] = await replay(endpoints, [("POST", "/api/integrations", body)])
        assert isinstance(record, dict)
        assert record["status"] == 200
        return json.loads(record["body"])

    count = len(core.config.integrations)
    for id, topic in ((None, "home/#"), (old.id, "home/+")):
        refused = await answer(id, topic)
        assert refused["status"] == "failed"
        # The sentence is about what is wrong, and names the two wildcards.
        assert "+" in str(refused["payload"]) and "#" in str(refused["payload"])
    assert len(core.config.integrations) == count
    assert old.config["name"] == "Old"

    assert (await answer(old.id, "home/#"))["status"] == "success"
    assert (old.config["name"], old.config["topic"]) == ("New name", "home/#")


@pytest.mark.parametrize("kind", ["mqtt", "mqtt_hass"])
async def test_a_v1_client_that_does_not_know_tls_leaves_it_on(
    core: MagicMock, kind: str
) -> None:
    tls: dict[str, object] = {"tls": True, "ca_certificate": "/home/me/authority.pem"}
    settings: dict[str, object] = {"name": "Broker", "topic": "lights"}
    added = core.integrations.add(kind, {**settings, "username": "me", **tls})
    endpoints = build_app(core, ENDPOINTS)

    async def save(config: dict[str, object]) -> dict[str, object]:
        body = {"id": added.id, "type": kind, "config": config}
        await replay(endpoints, [("POST", "/api/integrations", body)])
        return stored(core, added.id).config

    saved = await save({**settings, "port": 8883})
    assert (saved["port"], saved["tls"], saved["ca_certificate"]) == (
        8883,
        True,
        "/home/me/authority.pem",
    )
    # Every other setting goes back to its default.
    assert saved.get("username", "") == ""
    saved = await save({**settings, "tls": False, "ca_certificate": ""})
    assert (saved["tls"], saved["ca_certificate"]) == (False, "")
