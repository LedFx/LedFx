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
    EffectSlider,
    FaderAction,
    FaderMove,
    LightsOff,
    NextScene,
    Outcome,
    PadPress,
    PressPad,
    Result,
    StartPlaylist,
    StartScene,
    StopPlaylist,
    _going_first,
    move_faders,
)
from ledfx.configuration.fields import VirtualId
from ledfx.effects import Effect
from ledfx.errors import Conflict, Invalid, NotFound, SafeMode
from tests.test_utilities.controlled_core import PAD_SET, controlled_core
from tests.test_utilities.sentences import key_of, refused_with
from tests.test_utilities.virtuals_core import cfg, enter_safe_mode, saves_and_removals

BIRD = VirtualId("dj bird")
MIRROR = VirtualId("mirror")


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from controlled_core(monkeypatch)


def move(ledfx: MagicMock, share: float, *actions: FaderAction) -> list[Result]:
    """What one fader does, at share of its way."""
    (came,) = move_faders(ledfx, [FaderMove(share, actions)])
    return [came[action] for action in actions]


def slider(
    setting: str, virtual_id: VirtualId | None = BIRD, **more: object
) -> EffectSlider:
    return EffectSlider.model_validate(
        {
            "type": "effect_slider",
            "virtual_id": virtual_id,
            "setting": setting,
            **more,
        }
    )


def why_not(results: list[Result], outcome: Outcome = Outcome.FAILED) -> str | None:
    (result,) = results
    assert result.outcome == outcome
    return key_of(result.why)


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
        {"type": "press_pad", "pad_set_id": PAD_SET, "pad_index": index, **more}
    )


async def test_each_press_switches_a_pad(ledfx: MagicMock) -> None:
    first, second = Button(ledfx, pad(0)), Button(ledfx, pad(1))

    await first.press()
    first.let_go()
    assert ledfx.venues.active_pad(PAD_SET) == 0
    await second.press()
    assert ledfx.venues.active_pad(PAD_SET) == 1
    await first.press()
    assert ledfx.venues.active_pad(PAD_SET) == 0
    await first.press()
    assert ledfx.venues.active_pad(PAD_SET) is None


async def test_a_pad_follows_a_button(ledfx: MagicMock) -> None:
    button = Button(ledfx, pad(0, when_pressed="follow"))

    button.let_go()
    await button.press()
    assert ledfx.venues.active_pad(PAD_SET) == 0
    button.let_go()
    assert ledfx.venues.active_pad(PAD_SET) is None


@pytest.mark.parametrize("pressed_since", [0, 1])
async def test_a_button_lets_go_only_of_its_own_press(
    ledfx: MagicMock, pressed_since: int
) -> None:
    button = Button(ledfx, pad(0, when_pressed="follow"))
    await button.press()

    ledfx.venues.activate_override(PAD_SET, pressed_since)  # by hand, on the page
    button.let_go()

    assert ledfx.venues.active_pad(PAD_SET) == pressed_since


def test_a_press_ends_with_its_set_of_pads(ledfx: MagicMock) -> None:
    press = PadPress.make(ledfx.venues, PAD_SET, 0)
    assert press.is_on()

    ledfx.venues.delete(PAD_SET)

    assert not press.is_on()
    press.let_go()


@pytest.mark.parametrize("virtual_id", [None, BIRD])
def test_a_fader_sets_the_brightness(
    ledfx: MagicMock, virtual_id: VirtualId | None
) -> None:
    for share in (0.0, 1.0, 0.25):
        move(ledfx, share, Brightness(type="brightness", virtual_id=virtual_id))

    of_all = ledfx.config.global_brightness
    of_the_bird = ledfx.virtuals.get(BIRD).config.max_brightness
    assert (of_all, of_the_bird) == ((1.0, 0.25) if virtual_id else (0.25, 1.0))
    assert ledfx.virtuals.get(VirtualId("mirror")).config.max_brightness == 1.0


@pytest.mark.parametrize("virtual_id", [None, BIRD])
def test_a_fader_that_stays_where_it_is_writes_nothing(
    ledfx: MagicMock, virtual_id: VirtualId | None
) -> None:
    """Some programs send it again and again, and each change is written to a file."""
    fader = Brightness(type="brightness", virtual_id=virtual_id)
    saves = saves_and_removals(ledfx)
    move(ledfx, 0.3, fader)
    assert saves
    saves.clear()
    move(ledfx, 0.3, fader)
    assert saves == []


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
    gone = VirtualId("gone")
    for fader in (
        Brightness(type="brightness", virtual_id=gone),
        slider("speed", virtual_id=gone),
    ):
        assert why_not(move(ledfx, 0.5, fader)) == "light_not_found"


def start(ledfx: MagicMock, virtual_id: VirtualId, effect: str) -> Effect:
    ledfx.virtuals.set_effect(virtual_id, effect, cfg({}))
    return running(ledfx, virtual_id)


def running(ledfx: MagicMock, virtual_id: VirtualId) -> Effect:
    effect = ledfx.virtuals.get_or_raise(virtual_id).running_effect
    assert effect is not None
    return effect


def setting_of(ledfx: MagicMock, virtual_id: VirtualId, setting: str) -> object:
    return getattr(running(ledfx, virtual_id).config, setting)


@pytest.mark.parametrize(
    ("effect", "setting", "share", "value"),
    [
        ("rainbow", "speed", 0.0, 0.1),
        ("rainbow", "speed", 0.5, 10.05),
        ("rainbow", "speed", 1.0, 20.0),
        ("scan", "count", 0.0, 1),
        ("scan", "count", 0.5, 6),  # a whole number
        ("scan", "count", 1.0, 10),
    ],
)
def test_a_fader_moves_a_slider_of_the_effect(
    ledfx: MagicMock, effect: str, setting: str, share: float, value: float
) -> None:
    started = start(ledfx, BIRD, effect)
    move(ledfx, share, slider(setting))

    moved = setting_of(ledfx, BIRD, setting)
    assert moved == pytest.approx(value)
    assert type(moved) is type(value)
    assert running(ledfx, BIRD) is started  # it goes on, and isn't a new one
    stored = ledfx.virtuals.get_or_raise(BIRD).entry.effect.config[setting]
    assert stored == moved


@pytest.mark.parametrize(
    ("from_share", "to_share", "share", "value"),
    [(0.2, 0.4, 0.0, 20), (0.2, 0.4, 1.0, 40), (1.0, 0.0, 0.25, 75)],
)
def test_a_fader_for_a_part_of_a_slider(
    ledfx: MagicMock, from_share: float, to_share: float, share: float, value: float
) -> None:
    start(ledfx, BIRD, "scan")
    fader = slider("speed", from_share=from_share, to_share=to_share)
    move(ledfx, share, fader)
    assert setting_of(ledfx, BIRD, "speed") == pytest.approx(value)


def test_a_fader_stays_with_the_setting_when_the_effect_changes(
    ledfx: MagicMock,
) -> None:
    fader = slider("speed")
    start(ledfx, BIRD, "rainbow")
    move(ledfx, 1.0, fader)
    start(ledfx, BIRD, "scan")
    assert setting_of(ledfx, BIRD, "speed") != 100  # not before it moves again
    move(ledfx, 1.0, fader)
    assert setting_of(ledfx, BIRD, "speed") == 100


@pytest.mark.parametrize(
    ("effect", "setting"),
    [
        ("rainbow", "count"),  # of other effects
        ("rainbow", "mirror"),  # a switch
        ("bar", "mode"),  # a list
        ("single_color", "color"),
        ("gradient", "gradient_roll_bass"),  # which that effect hides
    ],
)
def test_an_effect_without_such_a_slider(
    ledfx: MagicMock, effect: str, setting: str
) -> None:
    before = start(ledfx, BIRD, effect).config
    for_all = slider(setting, virtual_id=None)
    for fader, why in (
        (slider(setting), "effect_without_setting"),
        (for_all, "no_effect_with_setting"),
    ):
        assert why_not(move(ledfx, 0.5, fader), Outcome.NOT_NOW) == why
    assert running(ledfx, BIRD).config == before


def test_a_fader_for_a_light_that_runs_nothing(ledfx: MagicMock) -> None:
    came = move(ledfx, 0.5, slider("speed"))
    assert why_not(came, Outcome.NOT_NOW) == "light_without_effect"


def test_a_fader_for_the_effects_of_all_lights(ledfx: MagicMock) -> None:
    start(ledfx, BIRD, "rainbow")
    start(ledfx, MIRROR, "scan")
    move(ledfx, 1.0, slider("speed", virtual_id=None))
    assert setting_of(ledfx, BIRD, "speed") == 20
    assert setting_of(ledfx, MIRROR, "speed") == 100
    move(ledfx, 1.0, slider("count", virtual_id=None))  # only one has it
    assert setting_of(ledfx, MIRROR, "count") == 10


def test_a_fader_moves_the_effect_of_a_light_that_is_off(ledfx: MagicMock) -> None:
    start(ledfx, BIRD, "rainbow")
    ledfx.virtuals.set_active(BIRD, False)
    move(ledfx, 1.0, slider("speed"))
    assert setting_of(ledfx, BIRD, "speed") == 20
    assert not ledfx.virtuals.get_or_raise(BIRD).active


def test_a_slider_that_stays_where_it_is_writes_nothing(ledfx: MagicMock) -> None:
    start(ledfx, BIRD, "rainbow")
    saves = saves_and_removals(ledfx)
    move(ledfx, 0.3, slider("speed"))
    assert saves
    saves.clear()
    move(ledfx, 0.3, slider("speed"))
    assert saves == []


# ---- a fader that does several things ----


def outcomes(results: list[Result]) -> list[Outcome]:
    return [result.outcome for result in results]


def test_one_fader_moves_several_sliders(ledfx: MagicMock) -> None:
    start(ledfx, BIRD, "scan")
    start(ledfx, MIRROR, "rainbow")
    results = move(
        ledfx,
        1.0,
        slider("speed"),
        slider("count", from_share=1.0, to_share=0.0),
        slider("speed", virtual_id=MIRROR),
        Brightness(type="brightness", virtual_id=MIRROR),
    )
    assert outcomes(results) == [Outcome.DONE] * 4
    assert setting_of(ledfx, BIRD, "speed") == 100
    assert setting_of(ledfx, BIRD, "count") == 1
    assert setting_of(ledfx, MIRROR, "speed") == 20


def test_a_fader_moves_another_setting_with_each_effect(ledfx: MagicMock) -> None:
    with_rainbow = slider("frequency", effect_type="rainbow")
    with_scan = slider("speed", effect_type="scan")
    start(ledfx, BIRD, "scan")
    results = move(ledfx, 1.0, with_rainbow, with_scan)
    assert outcomes(results) == [Outcome.NOT_NOW, Outcome.DONE]
    start(ledfx, BIRD, "rainbow")
    results = move(ledfx, 1.0, with_rainbow, with_scan)
    assert outcomes(results) == [Outcome.DONE, Outcome.NOT_NOW]
    ledfx.virtuals.clear_effect(BIRD)
    results = move(ledfx, 1.0, with_rainbow, with_scan)
    assert outcomes(results) == [Outcome.NOT_NOW, Outcome.NOT_NOW]


@pytest.mark.parametrize(
    ("first", "second"),
    [
        # One effect goes before every effect.
        (slider("speed", effect_type="scan"), slider("count")),
        # For the same setting, this light goes before all lights.
        (slider("speed"), slider("speed", virtual_id=None, to_share=0.5)),
        # This light also goes before all lights with this effect.
        (slider("speed"), slider("count", virtual_id=None, effect_type="scan")),
    ],
)
def test_what_goes_first(
    ledfx: MagicMock, first: EffectSlider, second: EffectSlider
) -> None:
    start(ledfx, BIRD, "scan")
    before = setting_of(ledfx, BIRD, "count")
    for faders in ((first, second), (second, first)):
        results = move(ledfx, 1.0, *faders)
        came = dict(zip(faders, outcomes(results), strict=True))
        assert came == {first: Outcome.DONE, second: Outcome.NOT_NOW}
    assert setting_of(ledfx, BIRD, "speed") == 100
    assert setting_of(ledfx, BIRD, "count") == before


def test_what_is_held_back_still_goes_before_all_lights(ledfx: MagicMock) -> None:
    start(ledfx, BIRD, "scan")
    before = setting_of(ledfx, BIRD, "speed")
    faders = (
        slider("speed"),
        slider("count", effect_type="scan"),
        slider("speed", virtual_id=None, effect_type="scan"),
    )
    results = outcomes(move(ledfx, 1.0, *faders))
    assert results == [Outcome.NOT_NOW, Outcome.DONE, Outcome.NOT_NOW]
    assert setting_of(ledfx, BIRD, "speed") == before


def test_one_for_the_effect_stands_in_for_one_for_every_effect(
    ledfx: MagicMock,
) -> None:
    start(ledfx, BIRD, "scan")
    faders = (
        slider("speed", virtual_id=None, effect_type="scan", to_share=0.5),
        slider("speed", virtual_id=None),
        slider("count"),
    )
    results = outcomes(move(ledfx, 1.0, *faders))
    assert results == [Outcome.DONE, Outcome.NOT_NOW, Outcome.DONE]
    assert setting_of(ledfx, BIRD, "speed") == 50


def test_what_goes_first_in_every_list() -> None:
    """Of all lists of what one fader can do on a light with three settings."""
    every = [
        slider(setting, virtual_id=virtual_id, effect_type=effect_type)
        for setting in ("speed", "count", "blur")
        for virtual_id in (BIRD, None)
        for effect_type in ("scan", None)
    ]
    for chosen in range(1, 2 ** len(every)):
        rows = [row for place, row in enumerate(every) if chosen >> place & 1]
        first = _going_first(rows)
        assert first, rows
        settings = [row.setting for row in first]
        assert len(settings) == len(set(settings)), rows
        for row in rows:
            better = [
                row.model_copy(update=narrower)
                for narrower in ({"effect_type": "scan"}, {"virtual_id": BIRD})
            ]
            if any(one in rows and one != row for one in better):
                assert row not in first, rows
        for_it_alone = every[0], every[4], every[8]
        assert all(row in first for row in rows if row in for_it_alone), rows


def test_what_goes_first_is_settled_for_each_light(ledfx: MagicMock) -> None:
    start(ledfx, BIRD, "scan")
    start(ledfx, MIRROR, "scan")
    for_all = slider("speed", virtual_id=None, to_share=0.5)
    results = move(ledfx, 1.0, slider("speed"), for_all)
    assert outcomes(results) == [Outcome.DONE, Outcome.DONE]
    assert setting_of(ledfx, BIRD, "speed") == 100
    assert setting_of(ledfx, MIRROR, "speed") == 50


def test_two_settings_of_all_lights_go_together(ledfx: MagicMock) -> None:
    start(ledfx, BIRD, "scan")
    both = [slider(setting, virtual_id=None) for setting in ("speed", "count")]
    assert outcomes(move(ledfx, 1.0, *both)) == [Outcome.DONE, Outcome.DONE]


def test_a_light_changes_once_for_all_faders(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    start(ledfx, BIRD, "scan")
    patch = MagicMock(wraps=ledfx.virtuals.patch_effect)
    monkeypatch.setattr(ledfx.virtuals, "patch_effect", patch)
    speed, count, gone = slider("speed"), slider("count"), slider("frequency")
    faders = [(speed, 0.0), (count, 1.0), (speed, 1.0), (gone, 1.0)]
    came = move_faders(ledfx, [FaderMove(share, [one]) for one, share in faders])
    assert [result.outcome for each in came for result in each.values()] == [
        *[Outcome.DONE] * 3,
        Outcome.NOT_NOW,
    ]
    patch.assert_called_once()
    assert setting_of(ledfx, BIRD, "speed") == 100  # the last one counts
    assert setting_of(ledfx, BIRD, "count") == 10


def test_what_fails_leaves_the_others_alone(ledfx: MagicMock) -> None:
    start(ledfx, BIRD, "scan")
    gone = Brightness(type="brightness", virtual_id=VirtualId("gone"))
    results = move(ledfx, 1.0, gone, slider("blur"), slider("speed"))
    assert outcomes(results) == [Outcome.FAILED, Outcome.DONE, Outcome.DONE]


async def test_safe_mode_allows_only_what_is_never_saved(ledfx: MagicMock) -> None:
    enter_safe_mode(ledfx)

    await Button(ledfx, LightsOff(type="lights_off")).press()
    assert ledfx.devices.lights_off
    await Button(ledfx, pad(0)).press()
    assert ledfx.venues.active_pad(PAD_SET) == 0

    refused: list[ButtonAction] = [
        StartScene(type="start_scene", scene_id="red"),
        StartPlaylist(type="start_playlist", playlist_id="show"),
    ]
    for action in refused:
        with pytest.raises(SafeMode):
            await Button(ledfx, action).press()
    for virtual_id in (None, BIRD):
        brightness = Brightness(type="brightness", virtual_id=virtual_id)
        for fader in (brightness, slider("speed", virtual_id=virtual_id)):
            assert why_not(move(ledfx, 0.5, fader)) == "safe_mode_saves_nothing"
    assert ledfx.config.global_brightness == 1.0


ALL: list[Action] = [
    StartScene(type="start_scene", scene_id="red"),
    StartPlaylist(type="start_playlist", playlist_id="show"),
    NextScene(type="next_scene"),
    StopPlaylist(type="stop_playlist"),
    LightsOff(type="lights_off"),
    pad(0),
    Brightness(type="brightness"),
    EffectSlider(type="effect_slider", setting="speed"),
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
        {"type": "press_pad", "pad_set_id": PAD_SET, "pad_index": -1},
        {"type": "effect_slider"},
        {"type": "effect_slider", "setting": "speed", "to_share": 1.1},
    ],
)
def test_nothing_else_is_an_action(stored: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ACTION.validate_python(stored)
