"""/api/v2/now-playing over the real service."""

import io
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from PIL import Image
from pydantic import BaseModel

from ledfx.api.v2.models.now_playing import NowPlayingSettings, NowPlayingSettingsUpdate
from ledfx.assets import list_assets
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import NowPlayingConfig
from ledfx.core import LedFxCore
from ledfx.events import Event, Resource
from ledfx.nowplaying.models import (
    ArtworkReference,
    NowPlayingState,
    PlayerAction,
    TrackMetadata,
)
from ledfx.nowplaying.service import NowPlayingService
from ledfx.utils import open_image
from tests.api_v2.virtuals_client import IDS, Client, core_of, expect_problem
from tests.test_utilities.covers import show_cover
from tests.test_utilities.virtuals_core import enter_safe_mode, running_core

NOW_PLAYING = "/api/v2/now-playing"
PUNCHY = "linear-gradient(90deg, rgb(20, 0, 0) 0%, rgb(0, 0, 20) 100%)"
SAFE = "linear-gradient(90deg, rgb(10, 0, 0) 0%, rgb(0, 0, 10) 100%)"
DEFAULTS: dict[str, dict[str, object]] = {
    "gradient": {"enabled": False, "variant": "led_punchy", "virtual_ids": None},
    "track_text": {
        "enabled": False,
        "duration_s": 60,
        "virtual_ids": [],
        "preset_id": None,
    },
    "album_art": {"enabled": False, "duration_s": 10, "virtual_ids": []},
}


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[MagicMock]:
    for ledfx in running_core(monkeypatch, IDS):
        ledfx.config_dir = str(tmp_path)
        ledfx.now_playing = NowPlayingService(ledfx)
        yield ledfx


def settings_told(client: Client) -> int:
    """How often listeners were told that the settings changed."""
    events = [c.args[0] for c in core_of(client).events.fire_event.call_args_list]
    return sum(
        event.event_type == Event.RESOURCE_CHANGED
        and event.resource == Resource.NOW_PLAYING
        for event in events
    )


async def config_of(client: Client) -> dict[str, dict[str, object]]:
    return (await (await client.get(NOW_PLAYING)).json())["config"]


async def test_read_when_nothing_plays(v2_client: Client) -> None:
    resp = await v2_client.get(NOW_PLAYING)
    assert await resp.json() == {
        "source": None,
        "actions": [],
        "track": None,
        "artwork": None,
        "gradient": None,
        "updated_at": None,
        "local_players": False,
        "config": DEFAULTS,
    }


async def test_read_a_track_and_its_cover(v2_client: Client) -> None:
    core_of(v2_client).now_playing._state = NowPlayingState(
        active_source_id="sendspin",
        metadata=TrackMetadata(
            source_id="sendspin",
            title="Song",
            artist="Artist",
            artwork_url="https://music.example/a.png?token=secret",
        ),
        artwork=ArtworkReference(
            source_id="sendspin",
            url="https://music.example/a.png?token=secret",
            cache_key="/config/assets/now_playing/now_playing.png",
            asset_path="now_playing/now_playing.png",
            content_type="image/png",
            hash="0123456789abcdef",
            width=64,
            height=48,
            gradients={
                "led_safe": {"gradient": SAFE},
                "led_punchy": {"gradient": PUNCHY},
                "led_max": {},
                "metadata": {"gradient": "not a variant"},
            },
        ),
        current_gradient=PUNCHY,
        updated_at=1001.5,
    )
    resp = await v2_client.get(NOW_PLAYING)
    # Without the url: it can hold a token. Nor does it say where LedFx's folders
    # are.
    assert await resp.json() == {
        "source": "sendspin",
        "actions": [],
        "track": {
            "title": "Song",
            "artist": "Artist",
            "album": None,
            "track_id": None,
            "song_id": None,
            "url": None,
            "position_ms": None,
            "duration_ms": None,
            "is_playing": None,
        },
        "artwork": {
            "src": "now_playing/now_playing.png",
            "content_type": "image/png",
            "width": 64,
            "height": 48,
            "hash": "0123456789abcdef",
            "gradients": {"led_safe": SAFE, "led_punchy": PUNCHY, "led_max": None},
        },
        "gradient": PUNCHY,
        "updated_at": "1970-01-01T00:16:41.500000Z",
        "local_players": False,
        "config": DEFAULTS,
    }


async def test_the_position_is_as_of_the_answer(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 1000.0
    monkeypatch.setattr("ledfx.nowplaying.models.monotonic", lambda: now)

    async def timing() -> tuple[object, object, object]:
        track = (await (await v2_client.get(NOW_PLAYING)).json())["track"]
        return track["position_ms"], track["duration_ms"], track["is_playing"]

    def report(position: float, *, playing: bool) -> None:
        song = TrackMetadata(
            source_id="mpris",
            title="Song",
            position=position,
            duration=210.4567,
            playing=playing,
        )
        core_of(v2_client).now_playing.set_metadata("mpris", song)

    report(10.0, playing=True)
    now += 2
    assert await timing() == (12000, 210457, True)
    now += 300
    assert await timing() == (210457, 210457, True)
    report(30.25, playing=False)
    now += 2
    assert await timing() == (30250, 210457, False)


@pytest.mark.parametrize(
    ("track_id", "song_id"),
    [
        ("spotify:track:2JRo0gjbX4GrCqBYdRohoo", "2JRo0gjbX4GrCqBYdRohoo"),
        ("/com/spotify/track/2JRo0gjbX4GrCqBYdRohoo", "2JRo0gjbX4GrCqBYdRohoo"),
        ("/org/mpris/track/1", None),
    ],
)
async def test_a_song_of_spotify_has_its_id_and_a_link(
    v2_client: Client, track_id: str, song_id: str | None
) -> None:
    song = TrackMetadata(source_id="mpris", title="Song", track_id=track_id)
    core_of(v2_client).now_playing.set_metadata("mpris:1.42", song)
    body = await (await v2_client.get(NOW_PLAYING)).json()
    track = body["track"]
    assert body["source"] == "mpris"  # the same for all players
    assert (track["track_id"], track["song_id"]) == (track_id, song_id)
    link = f"https://open.spotify.com/track/{song_id}" if song_id else None
    assert track["url"] == link


async def test_a_player_takes_the_actions_that_are_listed(v2_client: Client) -> None:
    pressed: list[PlayerAction] = []

    async def press(action: PlayerAction) -> None:
        pressed.append(action)

    everything: list[PlayerAction] = ["play", "pause", "next", "previous"]
    song = TrackMetadata("spotify", title="Song")
    song.controls = {action: partial(press, action) for action in reversed(everything)}
    core_of(v2_client).now_playing.set_metadata("spotify", song)
    shown = await (await v2_client.get(NOW_PLAYING)).json()
    assert shown["actions"] == everything
    for action in everything:
        assert (await v2_client.post(f"{NOW_PLAYING}/{action}")).status == 204
    assert pressed == everything


async def test_an_action_that_is_not_listed_is_a_409(v2_client: Client) -> None:
    pause = AsyncMock()
    song = TrackMetadata("spotify", title="Song", controls={"pause": pause})
    core_of(v2_client).now_playing.set_metadata("spotify", song)
    refused = await v2_client.post(f"{NOW_PLAYING}/previous")
    problem = await expect_problem(refused, 409, "conflict")
    assert problem["detail"] == "The player can't do that at the moment."
    pause.assert_not_awaited()


@pytest.mark.parametrize("action", ["play", "pause", "next", "previous"])
async def test_an_action_when_nothing_plays_is_a_409(
    v2_client: Client, action: str
) -> None:
    refused = await v2_client.post(f"{NOW_PLAYING}/{action}")
    problem = await expect_problem(refused, 409, "conflict")
    assert problem["detail"] == "Nothing plays now."


async def test_clients_hear_of_other_actions(v2_client: Client) -> None:
    service = core_of(v2_client).now_playing
    service.set_metadata("spotify", TrackMetadata("spotify", title="Song"))
    before = settings_told(v2_client)
    takes_next = TrackMetadata("spotify", title="Song", controls={"next": AsyncMock()})
    service.set_metadata("spotify", takes_next)
    service.set_metadata("spotify", takes_next)
    assert settings_told(v2_client) == before + 1


async def test_a_cover_is_one_of_the_users_assets(
    v2_client: Client, tmp_path: Path
) -> None:
    """Its src is what the list of assets calls it, and an effect can show it."""
    picture = io.BytesIO()
    Image.new("RGB", (8, 6), "red").save(picture, "PNG")
    service = core_of(v2_client).now_playing
    service.set_metadata("sendspin", TrackMetadata(source_id="sendspin", title="Song"))
    assert show_cover(service, "sendspin", picture.getvalue(), "image/png")

    resp = await v2_client.get(NOW_PLAYING)
    assert str(tmp_path) not in await resp.text()
    src = (await resp.json())["artwork"]["src"]
    assert [asset["path"] for asset in list_assets(str(tmp_path))] == [src]
    shown = open_image(src, config_dir=str(tmp_path))
    assert shown is not None
    assert shown.size == (8, 6)


async def test_change_only_what_is_sent(v2_client: Client) -> None:
    resp = await v2_client.patch(
        NOW_PLAYING,
        json={
            "config": {
                "gradient": {"enabled": True, "virtual_ids": [IDS.bird]},
                "track_text": {"preset_id": "reset"},
            }
        },
    )
    assert resp.status == 200, await resp.text()
    expected = {
        "gradient": {
            **DEFAULTS["gradient"],
            "enabled": True,
            "virtual_ids": [IDS.bird],
        },
        "track_text": {**DEFAULTS["track_text"], "preset_id": "reset"},
        "album_art": DEFAULTS["album_art"],
    }
    assert (await resp.json())["config"] == expected
    core = core_of(v2_client)
    stored = core.config.now_playing
    assert (stored.gradient.enabled, stored.gradient.virtual_ids) == (True, [IDS.bird])
    assert stored.track_text.preset == "reset"
    core.config_store.request_save.assert_called_once()
    assert settings_told(v2_client) == 1


async def test_switch_the_players_of_this_computer(v2_client: Client) -> None:
    core = core_of(v2_client)
    for on in (True, False):
        resp = await v2_client.patch(NOW_PLAYING, json={"local_players": on})
        assert resp.status == 200, await resp.text()
        body = await resp.json()
        assert (body["local_players"], body["config"]) == (on, DEFAULTS)
        assert core.config.now_playing_enabled is on
        assert (await (await v2_client.get(NOW_PLAYING)).json())["local_players"] is on


@pytest.mark.parametrize(("source", "stays"), [("mpris", False), ("sendspin", True)])
async def test_the_answer_to_off_has_no_track_of_a_player(
    v2_client: Client, source: str, stays: bool
) -> None:
    """Though the listeners of the change only run after the answer."""
    core = core_of(v2_client)
    core.reconcile_now_playing_runtime = partial(
        LedFxCore.reconcile_now_playing_runtime, core
    )
    core.config.now_playing_enabled = True
    picture = io.BytesIO()
    Image.new("RGB", (8, 6), "red").save(picture, "PNG")
    core.now_playing.set_metadata(source, TrackMetadata(source_id=source, title="Song"))
    assert show_cover(core.now_playing, source, picture.getvalue(), "image/png")

    resp = await v2_client.patch(NOW_PLAYING, json={"local_players": False})
    body = await resp.json()
    assert body["local_players"] is False
    shown = [body[name] is not None for name in ("source", "track", "artwork")]
    assert shown == [stays] * 3


async def test_off_sent_again_deletes_a_cover_that_could_not_be_deleted(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Such as one that another program has open, on Windows."""
    core = core_of(v2_client)
    core.reconcile_now_playing_runtime = partial(
        LedFxCore.reconcile_now_playing_runtime, core
    )
    core.config.now_playing_enabled = True
    picture = io.BytesIO()
    Image.new("RGB", (8, 6), "red").save(picture, "PNG")
    core.now_playing.set_metadata("mpris", TrackMetadata(source_id="mpris", title="S"))
    assert show_cover(core.now_playing, "mpris", picture.getvalue(), "image/png")
    cover = tmp_path / "assets" / "now_playing" / "now_playing.png"

    with monkeypatch.context() as patched:
        patched.setattr(
            "ledfx.nowplaying.service.withdraw_asset", MagicMock(side_effect=OSError)
        )
        await v2_client.patch(NOW_PLAYING, json={"local_players": False})
        assert cover.exists()
    await v2_client.patch(NOW_PLAYING, json={"config": {"gradient": {}}})
    assert cover.exists()  # the switch was not sent
    await v2_client.patch(NOW_PLAYING, json={"local_players": False})
    assert not cover.exists()


async def test_the_switch_and_the_settings_change_together_or_not_at_all(
    v2_client: Client,
) -> None:
    core = core_of(v2_client)
    refused: list[dict[str, object]] = [
        {"local_players": True, "config": {"track_text": {"preset_id": "no-such"}}},
        {"local_players": True, "config": {"album_art": {"duration_s": 61}}},
        {"local_players": "yes", "config": {"album_art": {"duration_s": 5}}},
        {"local_players": None, "config": {"album_art": {"duration_s": 5}}},
    ]
    for body in refused:
        resp = await v2_client.patch(NOW_PLAYING, json=body)
        await expect_problem(resp, 422, "validation")
        assert core.config.now_playing_enabled is False
        assert await config_of(v2_client) == DEFAULTS
    core.config_store.request_save.assert_not_called()

    both = {"local_players": True, "config": {"album_art": {"duration_s": 5}}}
    assert (await v2_client.patch(NOW_PLAYING, json=both)).status == 200
    assert core.config.now_playing_enabled is True
    assert core.config.now_playing.album_art.duration == 5


async def test_other_changes_leave_the_players_alone(v2_client: Client) -> None:
    """The switch, sent as it is, is no change either."""
    fired = core_of(v2_client).events.fire_event
    changes: list[dict[str, object]] = [
        {"local_players": False},
        {"config": {"album_art": {"duration_s": 5}}},
    ]
    for change in changes:
        assert (await v2_client.patch(NOW_PLAYING, json=change)).status == 200
    event_types = [call.args[0].event_type for call in fired.call_args_list]
    assert Event.BASE_CONFIG_UPDATE not in event_types


async def test_null_is_every_virtual_for_the_gradient(v2_client: Client) -> None:
    """Stored as v1 has it: an empty list."""
    cases: list[tuple[list[str] | None, list[str]]] = [
        ([IDS.bird], [IDS.bird]),
        (None, []),
    ]
    for sent, kept in cases:
        resp = await v2_client.patch(
            NOW_PLAYING, json={"config": {"gradient": {"virtual_ids": sent}}}
        )
        assert (await resp.json())["config"]["gradient"]["virtual_ids"] == sent
        stored = core_of(v2_client).config.now_playing
        assert stored.gradient.virtual_ids == kept


async def test_null_is_no_preset_for_the_track_text(v2_client: Client) -> None:
    """Stored as v1 has it: an empty string."""
    cases: list[tuple[str | None, str]] = [("reset", "reset"), (None, "")]
    for sent, kept in cases:
        resp = await v2_client.patch(
            NOW_PLAYING, json={"config": {"track_text": {"preset_id": sent}}}
        )
        assert (await resp.json())["config"]["track_text"]["preset_id"] == sent
        assert core_of(v2_client).config.now_playing.track_text.preset == kept


async def test_a_change_to_the_same_value_tells_nobody(v2_client: Client) -> None:
    same: list[dict[str, dict[str, object]]] = [
        {},
        {"gradient": {}},
        {"album_art": {"duration_s": 10}},
    ]
    for config in same:
        resp = await v2_client.patch(NOW_PLAYING, json={"config": config})
        assert (await resp.json())["config"] == DEFAULTS
    assert settings_told(v2_client) == 0


@pytest.mark.parametrize(
    ("section", "change", "loc"),
    [
        ("gradient", {"variant": "loud"}, ["variant"]),
        ("gradient", {"enabled": "yes"}, ["enabled"]),
        ("gradient", {"virtual_ids": [IDS.bird, "ghost"]}, ["virtual_ids", 1]),
        # Not one virtual: that is enabled = false.
        ("gradient", {"virtual_ids": []}, ["virtual_ids"]),
        # LedFx shows neither on every virtual.
        ("track_text", {"virtual_ids": None}, ["virtual_ids"]),
        ("album_art", {"virtual_ids": None}, ["virtual_ids"]),
        ("track_text", {"virtual_ids": ["ghost"]}, ["virtual_ids", 0]),
        ("track_text", {"duration_s": 61}, ["duration_s"]),
        ("track_text", {"duration_s": "7"}, ["duration_s"]),
        ("track_text", {"preset_id": "no-such-preset"}, ["preset_id"]),
        ("track_text", {"preset_id": ""}, ["preset_id"]),
        ("track_text", {"preset": "reset"}, ["preset"]),
        ("album_art", {"virtual_ids": ["ghost"]}, ["virtual_ids", 0]),
        ("album_art", {"duration_s": -1}, ["duration_s"]),
        ("album_art", {"no_such_setting": 1}, ["no_such_setting"]),
    ],
)
async def test_a_bad_value_is_a_422_and_changes_nothing(
    v2_client: Client, section: str, change: dict[str, object], loc: list[str | int]
) -> None:
    other = "album_art" if section == "gradient" else "gradient"
    config = {other: {"enabled": not DEFAULTS[other]["enabled"]}, section: change}
    problem = await expect_problem(
        await v2_client.patch(NOW_PLAYING, json={"config": config}), 422, "validation"
    )
    assert [e["loc"] for e in problem["errors"]] == [["body", "config", section, *loc]]
    assert await config_of(v2_client) == DEFAULTS
    core_of(v2_client).config_store.request_save.assert_not_called()


async def test_patch_takes_what_the_forms_start_with(v2_client: Client) -> None:
    """GET /schemas has a form for each part of config."""
    forms = await (await v2_client.get("/api/v2/schemas/now_playing")).json()
    config = {
        form["type"]: {
            name: setting["default"]
            for name, setting in form["schema"]["properties"].items()
        }
        for form in forms
    }
    resp = await v2_client.patch(NOW_PLAYING, json={"config": config})
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["config"] == config == DEFAULTS


async def test_a_list_may_keep_a_virtual_that_is_gone(v2_client: Client) -> None:
    """v1 stores any id. It blocks no other change, and a client may send the
    list back; it can't be put in another list."""
    core_of(v2_client).now_playing.update_config(
        {"gradient": {"virtual_ids": ["ghost"]}, "track_text": {"preset": "gone"}}
    )
    for change in (
        {"album_art": {"duration_s": 5}},
        {"gradient": {"virtual_ids": ["ghost", IDS.mirror]}},
        {"track_text": {"preset_id": "gone"}},
    ):
        resp = await v2_client.patch(NOW_PLAYING, json={"config": change})
        assert resp.status == 200, await resp.text()
    assert (await config_of(v2_client))["gradient"]["virtual_ids"] == [
        "ghost",
        IDS.mirror,
    ]
    await expect_problem(
        await v2_client.patch(
            NOW_PLAYING, json={"config": {"album_art": {"virtual_ids": ["ghost"]}}}
        ),
        422,
        "validation",
    )


async def test_what_v1_stored_beyond_a_limit_blocks_no_other_change(
    v2_client: Client,
) -> None:
    too_long = "x" * 300
    core_of(v2_client).now_playing.update_config({"track_text": {"preset": too_long}})
    resp = await v2_client.patch(
        NOW_PLAYING, json={"config": {"track_text": {"duration_s": 5}}}
    )
    assert resp.status == 200, await resp.text()
    track_text = (await resp.json())["config"]["track_text"]
    assert (track_text["duration_s"], track_text["preset_id"]) == (5, too_long)
    await expect_problem(
        await v2_client.patch(
            NOW_PLAYING, json={"config": {"track_text": {"preset_id": too_long}}}
        ),
        422,
        "validation",
    )


async def test_deleting_a_virtual_tells_that_the_settings_changed(
    v2_client: Client,
) -> None:
    await v2_client.patch(
        NOW_PLAYING, json={"config": {"album_art": {"virtual_ids": [IDS.mirror]}}}
    )
    core_of(v2_client).virtuals.remove(VirtualId(IDS.mirror))
    assert (await config_of(v2_client))["album_art"]["virtual_ids"] == []
    assert settings_told(v2_client) == 2


async def test_safe_mode_refuses_a_change(v2_client: Client) -> None:
    enter_safe_mode(core_of(v2_client))
    changes: list[dict[str, object]] = [
        {"config": {"album_art": {"duration_s": 5}}},
        {"config": {"album_art": {"duration_s": 99}}},
        {"local_players": True},
    ]
    for change in changes:
        await expect_problem(
            await v2_client.patch(NOW_PLAYING, json=change), 409, "safe-mode"
        )
    assert await config_of(v2_client) == DEFAULTS
    assert core_of(v2_client).config.now_playing_enabled is False


def test_v2_has_every_stored_setting() -> None:
    def names(model: type[BaseModel]) -> dict[str, set[str]]:
        sections = {}
        for name, field in model.model_fields.items():
            section = field.annotation
            assert isinstance(section, type)
            assert issubclass(section, BaseModel)
            sections[name] = set(section.model_fields)
        return sections

    v2_names = {"duration": "duration_s", "preset": "preset_id"}
    stored = {
        section: {v2_names.get(name, name) for name in settings}
        for section, settings in names(NowPlayingConfig).items()
    }
    assert names(NowPlayingSettings) == stored
    assert names(NowPlayingSettingsUpdate) == stored
