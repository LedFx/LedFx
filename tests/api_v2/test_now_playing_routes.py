"""/api/v2/now-playing over the real service."""

import io
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image
from pydantic import BaseModel

from ledfx.api.v2.models.now_playing import NowPlayingSettings, NowPlayingSettingsUpdate
from ledfx.assets import list_assets
from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import NowPlayingConfig
from ledfx.events import Event, Resource
from ledfx.nowplaying.models import ArtworkReference, NowPlayingState, TrackMetadata
from ledfx.nowplaying.service import NowPlayingService
from ledfx.utils import open_image
from tests.api_v2.virtuals_client import IDS, Client, core_of, expect_problem
from tests.test_utilities.virtuals_core import enter_safe_mode, running_core

NOW_PLAYING = "/api/v2/now-playing"
PUNCHY = "linear-gradient(90deg, rgb(20, 0, 0) 0%, rgb(0, 0, 20) 100%)"
SAFE = "linear-gradient(90deg, rgb(10, 0, 0) 0%, rgb(0, 0, 10) 100%)"
DEFAULTS: dict[str, dict[str, object]] = {
    "gradient": {"enabled": False, "variant": "led_punchy", "virtual_ids": None},
    "track_text": {"enabled": False, "duration": 60, "virtual_ids": [], "preset_id": None},
    "album_art": {"enabled": False, "duration": 10, "virtual_ids": []},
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
        "track": None,
        "artwork": None,
        "gradient": None,
        "updated_at": None,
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
        "track": {"title": "Song", "artist": "Artist", "album": None, "track_id": None},
        "artwork": {
            "src": "now_playing/now_playing.png",
            "content_type": "image/png",
            "width": 64,
            "height": 48,
            "hash": "0123456789abcdef",
            "gradients": {"led_safe": SAFE, "led_punchy": PUNCHY, "led_max": None},
        },
        "gradient": PUNCHY,
        "updated_at": 1001.5,
        "config": DEFAULTS,
    }


async def test_a_cover_is_one_of_the_users_assets(
    v2_client: Client, tmp_path: Path
) -> None:
    """Its src is what the list of assets calls it, and an effect can show it."""
    picture = io.BytesIO()
    Image.new("RGB", (8, 6), "red").save(picture, "PNG")
    service = core_of(v2_client).now_playing
    service.set_metadata("sendspin", TrackMetadata(source_id="sendspin", title="Song"))
    assert service.set_artwork_bytes("sendspin", picture.getvalue(), "image/png")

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
        {"album_art": {"duration": 10}},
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
        ("track_text", {"duration": 61}, ["duration"]),
        ("track_text", {"duration": "7"}, ["duration"]),
        ("track_text", {"preset_id": "no-such-preset"}, ["preset_id"]),
        ("track_text", {"preset_id": ""}, ["preset_id"]),
        ("track_text", {"preset": "reset"}, ["preset"]),
        ("album_art", {"virtual_ids": ["ghost"]}, ["virtual_ids", 0]),
        ("album_art", {"duration": -1}, ["duration"]),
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


async def test_a_list_may_keep_a_virtual_that_is_gone(v2_client: Client) -> None:
    """v1 stores any id. It blocks no other change, and a client may send the
    list back; it can't be put in another list."""
    core_of(v2_client).now_playing.update_config(
        {"gradient": {"virtual_ids": ["ghost"]}, "track_text": {"preset": "gone"}}
    )
    for change in (
        {"album_art": {"duration": 5}},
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


async def test_deleting_a_virtual_tells_that_the_settings_changed(
    v2_client: Client,
) -> None:
    await v2_client.patch(
        NOW_PLAYING, json={"config": {"album_art": {"virtual_ids": [IDS.mirror]}}}
    )
    core_of(v2_client).virtuals.remove(VirtualIdStr(IDS.mirror))
    assert (await config_of(v2_client))["album_art"]["virtual_ids"] == []
    assert settings_told(v2_client) == 2


async def test_safe_mode_refuses_a_change(v2_client: Client) -> None:
    enter_safe_mode(core_of(v2_client))
    for change in ({"album_art": {"duration": 5}}, {"album_art": {"duration": 99}}):
        await expect_problem(
            await v2_client.patch(NOW_PLAYING, json={"config": change}),
            409,
            "safe-mode",
        )
    assert await config_of(v2_client) == DEFAULTS


def test_v2_has_every_stored_setting() -> None:
    def names(model: type[BaseModel]) -> dict[str, set[str]]:
        sections = {}
        for name, field in model.model_fields.items():
            section = field.annotation
            assert isinstance(section, type)
            assert issubclass(section, BaseModel)
            sections[name] = set(section.model_fields)
        return sections

    stored = names(NowPlayingConfig)
    stored["track_text"] = {*stored["track_text"], "preset_id"} - {"preset"}
    assert names(NowPlayingSettings) == stored
    assert names(NowPlayingSettingsUpdate) == stored
