"""What a button or a fader outside LedFx does with the lights."""

import asyncio
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from ledfx.actions import (
    ACTION,
    Action,
    Brightness,
    Button,
    ButtonAction,
    LightsOff,
    NextScene,
    PadPress,
    PressPad,
    StartPlaylist,
    StartScene,
    StopPlaylist,
    set_brightness,
)
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import Playlist, Scene
from ledfx.errors import Conflict, Invalid, NotFound, SafeMode
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from ledfx.venues import VenueManager
from tests.test_utilities.sentences import refused_with
from tests.test_utilities.virtuals_core import (
    add_venue,
    enter_safe_mode,
    running_core,
)

BIRD = VirtualId("dj bird")
SET = "stage"


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """A core with the real managers, two scenes, a playlist of them and a set of
    four pads on one light."""
    for core in running_core(monkeypatch):
        for name, color in (("red", "#ff0000"), ("blue", "#0000ff")):
            core.config.scenes[name] = Scene.model_validate(
                {
                    "name": name,
                    "virtuals": {
                        BIRD: {"type": "single_color", "config": {"color": color}}
                    },
                }
            )
        items = [{"scene_id": name, "duration_ms": 60_000} for name in ("red", "blue")]
        core.config.playlists["show"] = Playlist.model_validate(
            {"id": "show", "name": "Show", "items": items}
        )
        add_venue(core, SET, "Stage", 2, 2)
        core.scenes = SceneManager(core)
        core.playlists = PlaylistManager(core)
        core.venues = VenueManager(core)
        core.venues.add_virtual(SET, BIRD)
        yield core


def color_of_the_bird(ledfx: MagicMock) -> object:
    return ledfx.virtuals.get(BIRD).active_effect.config.color


def scene_that_plays(ledfx: MagicMock) -> str | None:
    player = ledfx.playlists.player()
    return None if player is None else player.scene_ids[player.position]


async def test_a_button_starts_a_scene(ledfx: MagicMock) -> None:
    button = Button(ledfx, StartScene(type="start_scene", scene_id="blue"))

    await button.press()
    button.let_go()

    assert color_of_the_bird(ledfx) == "#0000ff"


async def test_buttons_play_a_playlist(ledfx: MagicMock) -> None:
    start = Button(ledfx, StartPlaylist(type="start_playlist", playlist_id="show"))
    forward = Button(ledfx, NextScene(type="next_scene"))
    stop = Button(ledfx, StopPlaylist(type="stop_playlist"))

    await start.press()
    await asyncio.sleep(0)
    assert scene_that_plays(ledfx) == "red"
    await forward.press()
    await asyncio.sleep(0)
    assert scene_that_plays(ledfx) == "blue"
    await stop.press()
    assert scene_that_plays(ledfx) is None
    await stop.press()  # nothing plays, and that is what it is for

    with refused_with(Conflict, "no_playlist_playing"):
        await forward.press()


async def test_each_press_switches_the_lights(ledfx: MagicMock) -> None:
    button = Button(ledfx, LightsOff(type="lights_off"))

    for off in (True, False, True):
        await button.press()
        button.let_go()
        assert ledfx.devices.lights_off is off

    ledfx.devices.set_lights_off(False)  # on the page
    await button.press()
    assert ledfx.devices.lights_off


async def test_the_lights_follow_a_button(ledfx: MagicMock) -> None:
    button = Button(ledfx, LightsOff(type="lights_off", when_pressed="follow"))

    await button.press()
    await button.press()
    assert ledfx.devices.lights_off
    button.let_go()
    assert not ledfx.devices.lights_off

    # A program that sends 1 and 0 from two cues may send the 0 to a LedFx that has
    # started since.
    ledfx.devices.set_lights_off(True)
    Button(ledfx, button.action).let_go()
    assert not ledfx.devices.lights_off


def pad(index: int, **more: object) -> PressPad:
    return PressPad.model_validate(
        {"type": "press_pad", "pad_set_id": SET, "pad_index": index, **more}
    )


async def test_each_press_switches_a_pad(ledfx: MagicMock) -> None:
    first, second = Button(ledfx, pad(0)), Button(ledfx, pad(1))

    await first.press()
    first.let_go()
    assert ledfx.venues.active_pad(SET) == 0
    await second.press()
    assert ledfx.venues.active_pad(SET) == 1
    await first.press()
    assert ledfx.venues.active_pad(SET) == 0
    await first.press()
    assert ledfx.venues.active_pad(SET) is None


async def test_a_pad_follows_a_button(ledfx: MagicMock) -> None:
    button = Button(ledfx, pad(0, when_pressed="follow"))

    button.let_go()
    await button.press()
    assert ledfx.venues.active_pad(SET) == 0
    button.let_go()
    assert ledfx.venues.active_pad(SET) is None


@pytest.mark.parametrize("pressed_since", [0, 1])
async def test_a_button_lets_go_only_of_its_own_press(
    ledfx: MagicMock, pressed_since: int
) -> None:
    button = Button(ledfx, pad(0, when_pressed="follow"))
    await button.press()

    ledfx.venues.activate_override(SET, pressed_since)  # by hand, on the page
    button.let_go()

    assert ledfx.venues.active_pad(SET) == pressed_since


def test_a_press_ends_with_its_set_of_pads(ledfx: MagicMock) -> None:
    press = PadPress.make(ledfx.venues, SET, 0)
    assert press.is_on()

    ledfx.venues.delete(SET)

    assert not press.is_on()
    press.let_go()


@pytest.mark.parametrize("virtual_id", [None, BIRD])
def test_a_fader_sets_the_brightness(
    ledfx: MagicMock, virtual_id: VirtualId | None
) -> None:
    for share in (0.0, 1.0, 0.25):
        set_brightness(
            ledfx, Brightness(type="brightness", virtual_id=virtual_id), share
        )

    of_all = ledfx.config.global_brightness
    of_the_bird = ledfx.virtuals.get(BIRD).config.max_brightness
    assert (of_all, of_the_bird) == ((1.0, 0.25) if virtual_id else (0.25, 1.0))
    assert ledfx.virtuals.get(VirtualId("mirror")).config.max_brightness == 1.0


@pytest.mark.parametrize(
    ("action", "error"),
    [
        (StartScene(type="start_scene", scene_id="gone"), NotFound),
        (StartPlaylist(type="start_playlist", playlist_id="gone"), NotFound),
        (pad(0, pad_set_id="gone"), NotFound),
        (pad(4), Invalid),
    ],
)
async def test_what_a_button_is_for_can_be_gone(
    ledfx: MagicMock, action: ButtonAction, error: type[Exception]
) -> None:
    button = Button(ledfx, action)
    with pytest.raises(error):
        await button.press()
    button.let_go()


def test_the_light_of_a_fader_can_be_gone(ledfx: MagicMock) -> None:
    gone = Brightness(type="brightness", virtual_id=VirtualId("gone"))
    with pytest.raises(NotFound):
        set_brightness(ledfx, gone, 0.5)


async def test_safe_mode_allows_only_what_is_never_saved(ledfx: MagicMock) -> None:
    enter_safe_mode(ledfx)

    await Button(ledfx, LightsOff(type="lights_off")).press()
    assert ledfx.devices.lights_off
    await Button(ledfx, pad(0)).press()
    assert ledfx.venues.active_pad(SET) == 0

    refused: list[ButtonAction] = [
        StartScene(type="start_scene", scene_id="red"),
        StartPlaylist(type="start_playlist", playlist_id="show"),
    ]
    for action in refused:
        with pytest.raises(SafeMode):
            await Button(ledfx, action).press()
    for virtual_id in (None, BIRD):
        with pytest.raises(SafeMode):
            set_brightness(
                ledfx, Brightness(type="brightness", virtual_id=virtual_id), 0.5
            )
    assert ledfx.config.global_brightness == 1.0


ALL: list[Action] = [
    StartScene(type="start_scene", scene_id="red"),
    StartPlaylist(type="start_playlist", playlist_id="show"),
    NextScene(type="next_scene"),
    StopPlaylist(type="stop_playlist"),
    LightsOff(type="lights_off"),
    pad(0),
    Brightness(type="brightness"),
]


@pytest.mark.parametrize("action", ALL, ids=lambda action: action.type)
def test_an_action_can_be_stored(action: Action) -> None:
    assert ACTION.validate_json(action.model_dump_json()) == action


@pytest.mark.parametrize(
    "stored",
    [
        {"type": "restart"},
        {"type": "start_scene"},
        {"type": "stop_playlist", "playlist_id": "show"},
        {"type": "press_pad", "pad_set_id": SET, "pad_index": -1},
    ],
)
def test_nothing_else_is_an_action(stored: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ACTION.validate_python(stored)
