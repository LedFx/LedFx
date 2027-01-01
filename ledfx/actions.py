"""What a button or a fader outside LedFx can do with the lights, such as one of a
lighting desk, and nothing else: no deleting, no restart, no other setting.

An integration keeps an Action for each button or fader that somebody set up, and
asks here when it is used. The managers do the work, and say why they can't."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Literal, Self, assert_never

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from ledfx.configuration.fields import PlaylistId, SceneId, VirtualId
from ledfx.configuration.models import VENUE_GRID_MAX, replace_model
from ledfx.errors import ensure_writable
from ledfx.playlists import nothing_plays
from ledfx.virtuals import VirtualChanges

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.venues import VenueManager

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


ButtonAction = (
    StartScene | StartPlaylist | NextScene | StopPlaylist | LightsOff | PressPad
)
Action = ButtonAction | Brightness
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


def set_brightness(ledfx: "LedFxCore", action: Brightness, share: float) -> None:
    """share is from 0 to 1. Raises SafeMode, and NotFound for a light that is gone.
    Saves nothing when it is that already: some programs send a fader all the time."""
    ensure_writable(ledfx)
    if action.virtual_id is None:
        if ledfx.config.global_brightness != share:
            ledfx.settings.update({"global_brightness": share})
        return
    virtual = ledfx.virtuals.get_or_raise(action.virtual_id)
    if virtual.config.max_brightness == share:
        return
    config = replace_model(virtual.config, max_brightness=share)
    ledfx.virtuals.patch(action.virtual_id, VirtualChanges(config=config))
