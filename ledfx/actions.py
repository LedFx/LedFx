"""What a button or a fader outside LedFx can do with the lights, such as one of a
lighting desk, and nothing else: no deleting, no restart, no other setting.

ledfx.controls keeps an Action for each button or fader that somebody set up, and asks
here when it is used. The managers do the work, and say why they can't."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import (
    TYPE_CHECKING,
    Annotated,
    Literal,
    NamedTuple,
    Self,
    assert_never,
)

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from ledfx.configuration.field_kinds import value_at
from ledfx.configuration.fields import PlaylistId, SceneId, VirtualId
from ledfx.configuration.models import VENUE_GRID_MAX, replace_model
from ledfx.configuration.plugin import PluginConfig
from ledfx.effects import Effect
from ledfx.errors import LedFxError, NotFound, ensure_writable
from ledfx.messages import Message, Told
from ledfx.playlists import nothing_plays
from ledfx.virtuals import Virtual, VirtualChanges, runs_nothing

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.venues import VenueManager

_LOGGER = logging.getLogger(__name__)

_ID = Field(min_length=1, max_length=128)
# switch: each press switches it on or off. follow: it is on while the button is.
WhenPressed = Literal["switch", "follow"]


class _Action(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StartScene(_Action):
    type: Literal["start_scene"]
    scene_id: SceneId = _ID


class StartPlaylist(_Action):
    type: Literal["start_playlist"]
    playlist_id: PlaylistId = _ID


class NextScene(_Action):
    """Of the playlist that plays."""

    type: Literal["next_scene"]


class StopPlaylist(_Action):
    type: Literal["stop_playlist"]


class LightsOff(_Action):
    """All of them. What runs on them goes on."""

    type: Literal["lights_off"]
    when_pressed: WhenPressed = "switch"


class PressPad(_Action):
    type: Literal["press_pad"]
    pad_set_id: str = _ID
    pad_index: int = Field(ge=0, lt=VENUE_GRID_MAX**2)
    when_pressed: WhenPressed = "switch"


class Brightness(_Action):
    """Of one light, or of all."""

    type: Literal["brightness"]
    virtual_id: Annotated[VirtualId, _ID] | None = None


class EffectSlider(_Action):
    """A number of the effect that a light runs, whichever that is, or of the effects of
    all lights. Those without such a slider stay as they are."""

    type: Literal["effect_slider"]
    virtual_id: Annotated[VirtualId, _ID] | None = None
    setting: str = Field(
        min_length=1,
        max_length=128,
        description="Its name in the config of the effects: speed",
    )
    effect_type: str | None = Field(
        None,
        min_length=1,
        max_length=128,
        description="Move it only while the light runs this effect. Null for every "
        "effect that has such a slider",
    )
    # Shares: one effect has a speed from 0.1 to 10, and another from 0 to 255.
    from_share: float = Field(
        0.0,
        ge=0,
        le=1,
        description="Where on the slider the fader is at its bottom: 0 is the "
        "slider's lowest value, and 1 its highest. It can be more than to_share",
    )
    to_share: float = Field(
        1.0, ge=0, le=1, description="Where on the slider the fader is at its top"
    )


ButtonAction = (
    StartScene | StartPlaylist | NextScene | StopPlaylist | LightsOff | PressPad
)
FaderAction = Brightness | EffectSlider
Action = ButtonAction | FaderAction
ACTION: TypeAdapter[Action] = TypeAdapter(
    Annotated[Action, Field(discriminator="type")]
)


@dataclass(frozen=True)
class PadPress:
    """One press of a color pad. It is on until somebody presses a pad of the set
    again, be it the same one, or lets go."""

    _venues: "VenueManager"
    _venue_id: str
    _press: int

    @classmethod
    def make(
        cls,
        venues: "VenueManager",
        venue_id: str,
        pad_index: int,
        *,
        by_dmx: bool = False,
    ) -> Self:
        """Raises what VenueManager.activate_override raises."""
        press = venues.activate_override(venue_id, pad_index, by_dmx=by_dmx)
        return cls(venues, venue_id, press)

    def is_on(self) -> bool:
        return self._venues.press_that_is_on(self._venue_id) == self._press

    def let_go(self) -> None:
        """Take the pad's color off the lights, unless somebody else pressed since."""
        if self.is_on():
            self._venues.clear_override(self._venue_id)


class Button:
    """A button, and what it does."""

    def __init__(self, ledfx: "LedFxCore", action: ButtonAction) -> None:
        self._ledfx = ledfx
        self.action = action
        self._pad: PadPress | None = None  # that it holds

    async def press(self) -> None:
        """Raises a LedFxError when it can't be done, such as for a scene that is
        gone."""
        ledfx = self._ledfx
        match self.action:
            case StartScene(scene_id=scene_id):
                # A light that refuses what the scene has for it is in the log.
                ledfx.scenes.start(scene_id)
            case StartPlaylist(playlist_id=playlist_id):
                await ledfx.playlists.start_or_raise(playlist_id)
            case NextScene():
                if not await ledfx.playlists.next():
                    raise nothing_plays()
            case StopPlaylist():
                await ledfx.playlists.stop()
            case LightsOff(when_pressed=when_pressed):
                follows = when_pressed == "follow"
                ledfx.devices.set_lights_off(follows or not ledfx.devices.lights_off)
            case PressPad() as pad:
                self._press_pad(pad)
            case _:
                assert_never(self.action)

    def _press_pad(self, pad: PressPad) -> None:
        venues = self._ledfx.venues
        is_on = venues.active_pad(pad.pad_set_id) == pad.pad_index
        if is_on and pad.when_pressed == "switch":
            venues.clear_override(pad.pad_set_id)
        else:
            self._pad = PadPress.make(venues, pad.pad_set_id, pad.pad_index)

    def let_go(self) -> None:
        """The button is up again. Only what follows it changes."""
        match self.action:
            case LightsOff(when_pressed="follow"):
                self._ledfx.devices.set_lights_off(False)
            case PressPad(when_pressed="follow") if self._pad is not None:
                self._pad.let_go()
                self._pad = None


class Outcome(StrEnum):
    """What came of a button or a fader, the last time that somebody used it."""

    NOT_SET_UP = "not_set_up"  # nobody has
    SWITCHED_OFF = "switched_off"  # what was set up is
    NOTHING = "nothing"  # nothing yet, as it was only let go, say
    NOT_NOW = "not_now"  # not with the effects that run now, or another one goes first
    DONE = "done"
    FAILED = "failed"


class Result(NamedTuple):
    outcome: Outcome
    why: Told | None = None  # it failed


DONE, NOT_NOW = Result(Outcome.DONE), Result(Outcome.NOT_NOW)


def failed(action: Action, error: Exception) -> Result:
    """What came of an action that raised error. Call it while that is handled."""
    if isinstance(error, LedFxError):
        return Result(Outcome.FAILED, error.told)
    _LOGGER.exception("A button or a fader failed: %s", action.type)
    told = Message("control_action_failed", "An error in LedFx. Its log says more.")
    return Result(Outcome.FAILED, told)


class Fader:
    """A fader, and all that it moves."""

    def __init__(self, ledfx: "LedFxCore", actions: Sequence[FaderAction]) -> None:
        self._ledfx = ledfx
        self._actions = actions

    def move(self, share: float) -> list[Result]:
        """What came of each action. share is from 0 to 1. Saves nothing when all is so
        already: some programs send a fader all the time."""
        sliders = [one for one in self._actions if isinstance(one, EffectSlider)]
        try:
            ensure_writable(self._ledfx)
            moved = _move_sliders(self._ledfx, sliders, share)
        except Exception as error:  # noqa: BLE001 - failed logs it
            return [failed(action, error) for action in self._actions]
        return [
            moved[action]
            if isinstance(action, EffectSlider)
            else _set_brightness(self._ledfx, action, share)
            for action in self._actions
        ]


def _set_brightness(ledfx: "LedFxCore", action: Brightness, share: float) -> Result:
    try:
        if action.virtual_id is None:
            if ledfx.config.global_brightness != share:
                ledfx.settings.update({"global_brightness": share})
            return DONE
        virtual = ledfx.virtuals.get_or_raise(action.virtual_id)
        if virtual.config.max_brightness != share:
            config = replace_model(virtual.config, max_brightness=share)
            ledfx.virtuals.patch(virtual.id, VirtualChanges(config=config))
    except Exception as error:  # noqa: BLE001 - failed logs it
        return failed(action, error)
    return DONE


def _move_sliders(
    ledfx: "LedFxCore", sliders: Sequence[EffectSlider], share: float
) -> dict[EffectSlider, Result]:
    results: dict[EffectSlider, Result] = {}
    if not sliders:
        return results
    for virtual in list(ledfx.virtuals.values()):
        effect = virtual.running_effect
        if effect is None:
            continue
        values: dict[EffectSlider, float] = {}
        for slider in sliders:
            if (
                slider.virtual_id in (None, virtual.id)
                and slider.effect_type in (None, effect.type)
                and (value := _value_of(slider, type(effect), share)) is not None
            ):
                values[slider] = value
        going_first = _going_first(list(values))
        for slider, value in values.items():
            if slider not in going_first:
                results.setdefault(slider, NOT_NOW)
            elif results.get(slider) != DONE:
                results[slider] = _set_slider(ledfx, virtual, effect, slider, value)
            else:
                _set_slider(ledfx, virtual, effect, slider, value)
    for slider in sliders:
        if slider not in results:
            results[slider] = _why_nothing_moved(ledfx, slider)
    return results


def _going_first(sliders: Sequence[EffectSlider]) -> list[EffectSlider]:
    """Those of one fader that count on a light, where all of them would move
    something: those for its effect alone go before those for every effect. But what is
    for this light always goes before what is for all."""
    of_the_light = {one.setting for one in sliders if one.virtual_id is not None}
    for_effect = [slider for slider in sliders if slider.effect_type is not None]
    for_every = [slider for slider in sliders if slider.effect_type is None]
    if for_effect and (
        _any_for_the_light(for_effect) or not _any_for_the_light(for_every)
    ):
        sliders = for_effect
    else:
        sliders = for_every
    return [
        one
        for one in sliders
        if one.virtual_id is not None or one.setting not in of_the_light
    ]


def _any_for_the_light(sliders: Sequence[EffectSlider]) -> bool:
    return any(slider.virtual_id is not None for slider in sliders)


def has_slider(effect_class: type[Effect], setting: str) -> bool:
    """Whether the effect has a number with this name that people can slide."""
    info = effect_class.config_model().model_fields.get(setting)
    is_hidden = setting in (effect_class.HIDDEN_KEYS or ())
    return info is not None and not is_hidden and value_at(info, 0) is not None


def _value_of(
    slider: EffectSlider, effect_class: type[Effect], share: float
) -> float | None:
    """None when the effect has no such slider."""
    if not has_slider(effect_class, slider.setting):
        return None
    place = slider.from_share + (slider.to_share - slider.from_share) * share
    return value_at(effect_class.config_model().model_fields[slider.setting], place)


def _set_slider(
    ledfx: "LedFxCore",
    virtual: Virtual,
    effect: Effect,
    slider: EffectSlider,
    value: float,
) -> Result:
    if getattr(effect.stored_config, slider.setting) == value:
        return DONE
    change = PluginConfig.model_validate({slider.setting: value})
    try:
        ledfx.virtuals.patch_effect(virtual.id, change, type_id=effect.type)
    except Exception as error:  # noqa: BLE001 - failed logs it
        return failed(slider, error)
    return DONE


def _why_nothing_moved(ledfx: "LedFxCore", slider: EffectSlider) -> Result:
    """Of a slider that no effect has that runs now."""
    if slider.virtual_id is None:
        if slider.effect_type is not None:
            return NOT_NOW
        told = Message(
            "no_effect_with_setting",
            "None of the effects that are running has this setting.",
        )
        return Result(Outcome.FAILED, told)
    virtual = ledfx.virtuals.get(slider.virtual_id)
    if virtual is None:
        return Result(Outcome.FAILED, NotFound("Virtual", slider.virtual_id).told)
    effect = virtual.running_effect
    if slider.effect_type is not None and (
        effect is None or effect.type != slider.effect_type
    ):
        return NOT_NOW
    if effect is None:
        return Result(Outcome.FAILED, runs_nothing(virtual).told)
    told = Message(
        "effect_without_setting",
        'The effect on "{light}" doesn\'t have this setting.',
        light=virtual.name,
    )
    return Result(Outcome.FAILED, told)
