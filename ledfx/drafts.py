"""Effects that are being made: a client shows a draft on a light, and changes it
while it runs.

A draft lives in memory only. It ends when its client no longer renews it, so
none stays when its client is gone. Its light is shown the draft in place of its
own effect (VirtualManager.show_draft), so there is nothing to bring back.
"""

import asyncio
import logging
import time
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from enum import StrEnum
from functools import partial
from types import MappingProxyType
from typing import TYPE_CHECKING, NamedTuple, TypedDict
from weakref import WeakKeyDictionary

import numpy as np
from typing_extensions import Unpack, override

from ledfx.configuration.fields import VirtualId
from ledfx.drawing import Drawn, LeftOut
from ledfx.effect_builder.description import (
    COMMON_SETTINGS,
    Description,
    has_palette_id,
    palette_ids,
    with_palette_id_replaced,
)
from ledfx.effect_builder.effect import (
    SILENCE,
    BuiltEffect,
    Canvas,
    Failure,
    budget_of,
    grid_of,
)
from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.frame import Floats
from ledfx.effect_builder.made_up_audio import MadeUpAudio
from ledfx.effect_builder.made_up_sound import made_up_sound
from ledfx.effect_builder.pace import Pace
from ledfx.effect_builder.pictures import Pictures, without_missing
from ledfx.effect_builder.program import (
    Memory,
    NodeFailed,
    picture_srcs,
)
from ledfx.effect_builder.screen import LOWEST_FPS, SCREEN_FPS, Screen, Shape, shape_of
from ledfx.effect_builder.version import TooHeavy, Version, try_out, version_of
from ledfx.effects import Effect
from ledfx.errors import Conflict, Invalid, LedFxError, NotFound, ensure_writable
from ledfx.events import Resource, ResourceChangedEvent
from ledfx.ids import IdKind, new_id
from ledfx.loop_thread import assert_loop_thread, call_on_loop
from ledfx.messages import Message, Told
from ledfx.names import NAME_IN_BODY, ensure_named
from ledfx.preview import PreviewKind
from ledfx.saved_effects import SavedChange

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.events import ResourceChange

_LOGGER = logging.getLogger(__name__)

MAX_DRAFTS = 8
NO_SETTINGS: Mapping[str, object] = MappingProxyType({})
# How long the loop waits for a frame that is being drawn on the screen. A usual one
# takes a tenth of that.
LONGEST_WAIT_S = 0.05
# So many frames in a row on the screen that each keep the processor busy this long are
# too slow by themselves. One alone says nothing: when the system hands out memory, that
# counts as work of the frame.
TOO_LONG_S = 0.1
TOO_LONG_FRAMES = 3
_TOO_SLOW_AT_SIZE = Message(
    "effect_too_slow_at_size", "This effect takes too long to draw at this size"
)


class LightLost(StrEnum):
    """Why a draft no longer shows on its light, though nobody took it off."""

    EFFECT = "effect"  # somebody started, changed or stopped the light's effect
    OFF = "off"  # somebody turned the light off, before the draft or since
    OTHER_DRAFT = "other_draft"
    OTHER_LIGHT = "other_light"  # another light runs on these pixels
    GONE = "gone"  # the light was deleted, or has no pixels any more
    FAILED = "failed"  # the draft can't be drawn
    TOO_SLOW = "too_slow"  # it takes too long, even drawn with the least work


class DraftSound(StrEnum):
    """What a draft hears."""

    LIVE = "live"  # as every effect does
    TEST = "test"  # made_up_sound, for when no music plays


@dataclass(frozen=True)
class _Status:
    """What can change with a frame, and is told then."""

    revision: int
    failure: Failure | None
    pace: Pace
    is_dark: bool
    too_slow: bool
    slowest_node: str | None
    # Of what it is drawn on, or was last. None: it was never on anything.
    shape: Shape | None


@Effect.no_registration
class DraftEffect(BuiltEffect):
    """Runs a draft, and tells when something about it changes by itself."""

    NAME = "Draft"

    def __init__(
        self,
        ledfx: "LedFxCore",
        draft_id: str,
        version: Version,
        on_change: Callable[[], object],
        settings: Mapping[str, object] = NO_SETTINGS,
    ) -> None:
        self._draft_id = draft_id
        self._revisions = WeakKeyDictionary({version: 1})
        self._on_change = on_change  # on the drawing thread
        self._made_up_audio: MadeUpAudio | None = None  # while it hears that
        self._shape: Shape | None = None
        super().__init__(ledfx, settings, version)
        self._status = self._present_status()

    @property
    def status(self) -> _Status:
        """As the last frame or change left it. The drawing thread may be in the middle
        of a frame: nobody sees half of what that changes."""
        return self._status

    @property
    def sound(self) -> DraftSound:
        return DraftSound.LIVE if self._made_up_audio is None else DraftSound.TEST

    @sound.setter
    def sound(self, sound: DraftSound) -> None:
        """Loop only. With another sound it waits for the lock."""
        if sound is self.sound:
            return
        audio = MadeUpAudio(self._ledfx) if sound is DraftSound.TEST else None
        with self.lock:
            self._made_up_audio = audio
            self._whole_effects.listen_to(audio)

    def _present_status(self) -> _Status:
        """For a caller that holds self.lock."""
        return _Status(
            self._revisions[self.running],
            self.failure,
            self.pace,
            self.is_dark,
            self.too_slow,
            self.slowest_node,
            self._shape,
        )

    def show_revision(self, revision: int, version: Version, pace: Pace | None) -> None:
        with self.lock:
            self._revisions[version] = revision
            self.go_over_to(version, pace)
            self._status = self._present_status()

    def anew(self, revision: int, version: Version) -> "DraftEffect":
        """Another one for the same draft, from the beginning. It takes nothing that
        needs the lock."""
        settings = self.stored_config.as_dict()
        other = DraftEffect(
            self._ledfx, self._draft_id, version, self._on_change, settings
        )
        other.show_revision(revision, version, self.pace)
        other.take_pictures(self.pictures)
        other.sound = self.sound
        other._shape = self._shape
        other._status = other._present_status()
        return other

    @override
    def activate(self, channel: Canvas) -> None:
        super().activate(channel)
        with self.lock:
            self._shape = shape_of(channel)
            self._status = self._present_status()

    @override
    def go_on_from(self, other: BuiltEffect) -> None:
        super().go_on_from(other)
        with self.lock:
            self._status = self._present_status()

    @override
    def _present_signals(self) -> Signals:
        if self._made_up_audio is not None:
            return made_up_sound(self.now)
        return super()._present_signals()

    @override
    def render(self) -> None:
        if self._made_up_audio is not None and self.whole_effects:
            self._made_up_audio.play_until(self.now)
        super().render()
        if self._virtual is not None:
            self._shape = shape_of(self._virtual)
        status = self._present_status()
        if status != self._status:
            self._status = status
            self._on_change()

    @override
    def _put(self, frame: Floats, quarter_turns: int) -> None:
        """Previews get its own colors, before a light turns or dims them."""
        super()._put(frame, quarter_turns)
        sampler = self._ledfx.preview_sampler
        if sampler.wants_draft(self._draft_id):
            colors = np.clip(frame.reshape(-1, 3) * 255, 0, 255)
            sampler.submit(PreviewKind.DRAFT, self._draft_id, colors, len(frame))


class EffectOnLight(NamedTuple):
    """An effect that a light runs, or ran before."""

    virtual_id: VirtualId
    type: str


@dataclass(eq=False)
class Draft:
    """An effect that is being made. Only Drafts changes it, on the loop."""

    id: str
    name: str | None
    # The saved effect that it is to change.
    effect_id: str | None
    description: Description
    duration_s: float
    effect: DraftEffect
    revision: int = 1
    virtual_id: VirtualId | None = None
    light_lost: LightLost | None = None
    # The settings that every effect has, as the effect of one light has them: for the
    # draft there, and for the new effect that it is saved as there.
    as_on_light: tuple[VirtualId, Mapping[str, object]] | None = None
    # The shape that a request gave it, for when it is on no light.
    own_shape: Shape | None = None
    # Its frames while it is on a screen.
    frames: Drawn | None = None
    # Why it isn't drawn on a screen. The next change that is accepted tries again.
    screen_problem: Told | None = None
    end_timer: asyncio.TimerHandle | None = None
    # The number of the last request to change it, and for each thing about it, of the
    # request that set it: one whose definition took longer to check comes too late.
    changes_sent: int = field(default=0, repr=False)
    set_by: dict[str, int] = field(default_factory=dict, repr=False)
    # The request that has it is about to be taken, or refused. Others wait.
    turn: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    def may_set(self, thing: str, number: int) -> bool:
        """Whether no later request than number has set a thing."""
        return number >= self.set_by.get(thing, 0)

    def takes(self, thing: str, number: int) -> bool:
        """Let request number set a thing, unless a later one has set it."""
        if not self.may_set(thing, number):
            return False
        self.set_by[thing] = number
        return True

    def settings_on(self, virtual_id: VirtualId) -> Mapping[str, object]:
        """Those that every effect has. None of them: their defaults."""
        if self.as_on_light is None or self.as_on_light[0] != virtual_id:
            return NO_SETTINGS
        return self.as_on_light[1]

    @property
    def shape(self) -> Shape | None:
        """What it is drawn on, or would be if it could."""
        drawn = self.effect.status.shape
        is_drawn = self.virtual_id is not None or self.frames is not None
        return drawn if is_drawn else self.own_shape or drawn

    @property
    def is_drawn_as_it_is(self) -> bool:
        """Not if its last change failed, though the version before it may be drawn."""
        status = self.effect.status
        return not status.is_dark and status.revision == self.revision


class DraftChanges(TypedDict, total=False):
    """What a request changes about a draft. What isn't in it stays."""

    description: Description
    duration_s: float
    name: str | None
    sound: DraftSound
    # None: on no light.
    virtual_id: VirtualId | None
    # For when it is on no light. None: the one that it is drawn on now, until a light
    # gives it another.
    shape: Shape | None


@dataclass(frozen=True)
class _Trial:
    """What a change is to show, which has just been tried out."""

    description: Description
    version: Version
    # None when there was nothing to measure it on.
    pace: Pace | None
    # Those that were read for it.
    pictures: Pictures
    # Its light takes it, but it can't be drawn in the shape for afterwards.
    screen_problem: Told | None = None


@dataclass(frozen=True)
class _Outcome:
    """What a request makes of a draft, as far as its trial depends on it."""

    # Of the definition that the draft has already. None: the request brings a new one.
    revision: int | None
    virtual_id: VirtualId | None
    # To that light, from another or from none.
    moves: bool
    # The shape for the time without a light.
    on_screen: Shape | None
    is_new_shape: bool
    # It is on no light, and drawn in that shape already.
    is_shown_so: bool

    @property
    def is_new(self) -> bool:
        return self.revision is None

    @property
    def is_to_be_tried(self) -> bool:
        return self.is_new or self.moves or self.is_new_shape


@dataclass(frozen=True)
class _Tried:
    """How it went with an outcome. Neither: there was nothing to try."""

    outcome: _Outcome
    trial: _Trial | None = None
    refusal: LedFxError | None = None


@dataclass(eq=False)
class _Sent:
    """A definition that is being checked, which takes a while."""

    description: Description


class Drafts:
    """The effects that are being made. Runtime only, and loop only."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        self._drafts: dict[str, Draft] = {}
        self._being_checked: list[_Sent] = []
        # Those that a draft left behind while they drew a long frame.
        self._outlived: set[DraftEffect] = set()

    # ---- reading

    def all(self) -> list[Draft]:
        return list(self._drafts.values())

    def get_or_raise(self, draft_id: str) -> Draft:
        draft = self._drafts.get(draft_id)
        if draft is None:
            raise NotFound("Draft", draft_id)
        return draft

    def on_light(self, virtual_id: str) -> Draft | None:
        """The draft that a light shows."""
        drafts = self._drafts.values()
        return next((d for d in drafts if d.virtual_id == virtual_id), None)

    def sound_of(self, draft_id: str) -> DraftSound | None:
        """What a draft hears. None once it has ended."""
        assert_loop_thread(self._ledfx.loop)
        draft = self._drafts.get(draft_id)
        return None if draft is None else draft.effect.sound

    # ---- changing

    async def create(
        self,
        description: Description,
        *,
        duration_s: float,
        name: str | None = None,
        effect_id: str | None = None,
        virtual_id: VirtualId | None = None,
        shape: Shape | None = None,
        sound: DraftSound = DraftSound.LIVE,
        as_on_light: EffectOnLight | None = None,
    ) -> Draft:
        """Make a draft that ends duration_s seconds after its last change, and show
        it on a light. Where that runs the saved effect effect_id, the draft goes on
        from there. shape is for the time that it is on no light, and is tried out in
        any case. as_on_light: whenever it is on that light, the draft and the new
        effect that it is saved as have the brightness and the other settings that every
        effect has as that effect has them there now, or had them last.

        Raises NotFound for an unknown light or effect, Conflict when the light can't
        show a draft or there are too many, and Invalid for a blank name and when the
        draft can't be drawn there, or takes too long."""
        assert_loop_thread(self._ledfx.loop)
        if name is not None:
            ensure_named("effect", name, loc=NAME_IN_BODY)
        if effect_id is not None:
            self._ledfx.saved_effects.get_or_raise(effect_id)
        self._ensure_room()
        pace = None
        with self._checking(description) as sent:
            pictures = await self._ledfx.pictures.load(picture_srcs(description))
            version = version_of(sent.description, self._ledfx.palette)
            if virtual_id is not None:
                pace = await self._try_on_light(
                    virtual_id, version, pictures, _in_definition
                )
            if shape is not None:
                refusal = _in_definition_on_screen if virtual_id is None else _in_shape
                screen_pace = await self._try_on(
                    Screen(shape), version, pictures, refusal
                )
                pace = pace if virtual_id is not None else screen_pace
        description = sent.description
        version = self._with_present_colors(version, description)
        self._ensure_room()  # others can have come meanwhile
        draft_id = new_id(IdKind.DRAFT, self._drafts)
        look = partial(call_on_loop, self._ledfx.loop, self._look_at, draft_id)
        effect = DraftEffect(self._ledfx, draft_id, version, look)
        effect.show_revision(1, version, pace)
        effect.sound = sound
        draft = Draft(draft_id, name, effect_id, description, duration_s, effect)
        draft.own_shape = shape
        if virtual_id is not None:
            running = self._ledfx.virtuals.get_or_raise(virtual_id).running_effect
            if isinstance(running, BuiltEffect) and running.type == effect_id:
                effect.go_on_from(running)
        if as_on_light is not None:
            settings = self._settings_of(as_on_light)
            common = {k: v for k, v in settings.items() if k in COMMON_SETTINGS}
            draft.as_on_light = as_on_light.virtual_id, common
        effect.take_pictures(pictures)
        if virtual_id is not None:
            self._show(draft, virtual_id)
        self._show_on_screen(draft)
        self._drafts[draft_id] = draft
        self._renew(draft)
        self._changed(draft)
        return draft

    def _settings_of(self, one: EffectOnLight) -> Mapping[str, object]:
        """None if the light is gone, or has forgotten the effect, since somebody began
        to work on the draft."""
        light = self._ledfx.virtuals.get(one.virtual_id)
        if light is None:
            return NO_SETTINGS
        running = light.running_effect  # a temporary one isn't stored
        if running is not None and running.type == one.type:
            return running.stored_config.as_dict()
        stored = light.entry.effects.get(one.type) if light.entry else None
        return stored.config if stored else NO_SETTINGS

    async def change(self, draft_id: str, **changes: Unpack[DraftChanges]) -> Draft:
        """Change what is given of a draft, and renew it.

        A new definition is drawn from the next frame on: the draft's time goes on,
        and so does every node that is still there. It is tried out on the light that
        it is for, and a shape is tried out in any case. When anything is refused,
        nothing changes, and the draft isn't renewed. Of two requests that come
        together the later one counts, for each thing that both change.

        Raises as create does, and Conflict when a definition that isn't new can't be
        drawn on a new light."""
        assert_loop_thread(self._ledfx.loop)
        draft = self.get_or_raise(draft_id)
        name = changes.get("name")
        if name is not None:
            ensure_named("effect", name, loc=NAME_IN_BODY)
        draft.changes_sent += 1
        number = draft.changes_sent
        trial = await self._try_change(draft, changes, number)
        virtual_id = changes.get("virtual_id", draft.virtual_id)
        moves = virtual_id != draft.virtual_id and draft.may_set("light", number)
        if moves and virtual_id is not None:
            self._ledfx.virtuals.can_show_draft(virtual_id)
        # From here on nothing is refused.
        has_changed = moves
        if "virtual_id" in changes:
            draft.takes("light", number)
        with self._between_frames(draft):
            if moves:
                self._leave_light(draft)
                draft.light_lost = None
                if virtual_id is not None:
                    self._leave_screen(draft)
            if trial is not None:
                draft.effect.take_pictures(trial.pictures)
                if "description" in changes and draft.takes("definition", number):
                    has_changed = True
                    draft.revision += 1
                    draft.description = trial.description
                    draft.screen_problem = trial.screen_problem
                    self._draw(draft, trial)
                elif moves:
                    self._draw_if_it_failed(draft, trial)
            if "shape" in changes and draft.takes("shape", number):
                has_changed |= self._take_shape(draft, changes["shape"], trial)
            if moves and virtual_id is not None:
                self._show(draft, virtual_id)
            if moves or trial is not None:
                self._show_on_screen(draft)
        if "duration_s" in changes and draft.takes("duration", number):
            has_changed |= changes["duration_s"] != draft.duration_s
            draft.duration_s = changes["duration_s"]
        sound = changes.get("sound", draft.effect.sound)
        if "sound" in changes and draft.takes("sound", number):
            has_changed |= sound is not draft.effect.sound
            with self._between_frames(draft):
                draft.effect.sound = sound
        self._renew(draft)
        if "name" in changes and draft.takes("name", number) and name != draft.name:
            has_changed = True
            draft.name = name
            self._tell_light(draft)
        if has_changed:
            self._changed(draft)
        return draft

    def _take_shape(
        self, draft: Draft, shape: Shape | None, trial: _Trial | None
    ) -> bool:
        """Whether that changes what the draft is drawn on now."""
        before = draft.shape
        draft.own_shape = shape
        draft.screen_problem = None  # a shape that takes too long is refused
        if draft.virtual_id is None and trial is not None:
            self._leave_screen(draft)
            self._draw_if_it_failed(draft, trial)
        return draft.virtual_id is None and draft.shape != before

    def end(self, draft_id: str) -> None:
        """Its light shows its own effect again. Raises NotFound."""
        assert_loop_thread(self._ledfx.loop)
        draft = self.get_or_raise(draft_id)
        self._forget(draft)
        self._leave_light(draft)

    def save(
        self, draft_id: str, *, name: str | None = None, effect_id: str | None = None
    ) -> SavedChange:
        """Save a draft as a new effect with this name, or as effect_id, and end it.
        Its light runs the saved effect, which goes on where the draft is.

        Raises NotFound, Conflict for a name that is taken or a draft that can't be
        drawn, and what SavedEffects raises. The draft goes on then, also when its
        light refuses the effect, which is saved by then."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        draft = self.get_or_raise(draft_id)
        if not draft.is_drawn_as_it_is:
            raise Conflict(
                Message(
                    "tried_out_effect_not_drawable",
                    "This effect can't be drawn as it is. Change it first.",
                )
            )
        saved_effects = self._ledfx.saved_effects
        if effect_id is not None:
            change = saved_effects.update(
                effect_id, name=name, description=draft.description
            )
        elif name is not None:
            change = SavedChange(saved_effects.create(name, draft.description))
        else:
            raise Invalid(
                Message("effect_name_missing", "An effect needs a name"),
                loc=("body", "name"),
            )
        if effect_id is None and draft.as_on_light is not None:
            # Also if it isn't there now: somebody may run it there later.
            self._ledfx.virtuals.remember_settings(
                draft.as_on_light[0], change.entry.id, draft.as_on_light[1]
            )
        if draft.virtual_id is not None:
            # Not among the drafts meanwhile: nobody is to hear that it lost its light.
            del self._drafts[draft.id]
            try:
                self._ledfx.virtuals.set_effect(
                    draft.virtual_id,
                    change.entry.id,
                    None,
                    goes_on_from=draft.effect,
                )
            except Exception:
                draft.effect.goes_on_itself()
                self._show_on_screen(draft)  # if it has lost its light by then
                raise
            finally:
                self._drafts[draft.id] = draft
        self._forget(draft)
        return change

    def redraw_users_of(self, palette_id: str) -> None:
        """A color or gradient changed: the drafts with it draw its new value."""
        assert_loop_thread(self._ledfx.loop)
        for draft in self._drafts.values():
            if draft.effect.uses_palette_entry(palette_id):
                with self._between_frames(draft):
                    draft.effect.update_config({}, is_told=False)
            if palette_id in palette_ids(draft.description):
                version = version_of(draft.description, self._ledfx.palette)
                before = draft.effect.status
                with self._between_frames(draft):
                    draft.effect.show_revision(draft.revision, version, None)
                if draft.effect.status != before:  # it had failed
                    self._changed(draft)

    def replace_in_definitions(self, palette_id: str, value: str) -> None:
        """A color or gradient is about to be deleted: the drafts with it keep its
        value, also in a node that isn't drawn. A definition with an id that is gone
        would be refused."""
        assert_loop_thread(self._ledfx.loop)
        settings_of = self._ledfx.effects.settings_of_layer
        for sent in self._being_checked:
            if has_palette_id(sent.description, palette_id):
                sent.description = with_palette_id_replaced(
                    sent.description, palette_id, value, settings_of
                )
        for draft in self._drafts.values():
            self._replace_in_settings(draft, palette_id, value)
            if has_palette_id(draft.description, palette_id):
                draft.description = with_palette_id_replaced(
                    draft.description, palette_id, value, settings_of
                )
                self._changed(draft)

    def _replace_in_settings(self, draft: Draft, palette_id: str, value: str) -> None:
        if draft.as_on_light is None:
            return
        virtual_id, settings = draft.as_on_light
        kept = {name: value for name, now in settings.items() if now == palette_id}
        draft.as_on_light = virtual_id, {**settings, **kept}
        if draft.effect.uses_palette_entry(palette_id):
            with self._between_frames(draft):
                draft.effect.update_config(kept, is_told=False)

    @contextmanager
    def _checking(self, description: Description) -> Generator[_Sent, None, None]:
        """While this runs, a color that is deleted is replaced in description too."""
        sent = _Sent(description)
        self._being_checked.append(sent)
        try:
            yield sent
        finally:
            self._being_checked.remove(sent)

    def _with_present_colors(
        self, version: Version, description: Description
    ) -> Version:
        """version, or a new one of description if a color of the palette in it has
        changed, or was deleted, while it was checked."""
        present = version_of(description, self._ledfx.palette)
        return version if version.has_colors_of(present) else present

    def _draw(self, draft: Draft, trial: _Trial) -> None:
        """Draw what was tried out, as the draft's last revision."""
        version = self._with_present_colors(trial.version, trial.description)
        draft.effect.show_revision(draft.revision, version, trial.pace)
        if draft.virtual_id is not None:
            self._ledfx.virtuals.ask_for_light()

    def _draw_if_it_failed(self, draft: Draft, trial: _Trial) -> None:
        """What failed where it was, but has just passed the trial for somewhere else,
        is shown there at once."""
        if trial.description is draft.description and not draft.is_drawn_as_it_is:
            self._draw(draft, trial)

    # ---- its screen

    def draw_for_previews(self, draft_id: str) -> None:
        """Somebody watches a draft from now on. Raises NotFound."""
        assert_loop_thread(self._ledfx.loop)
        draft = self.get_or_raise(draft_id)
        if draft.frames is not None:
            self._ledfx.drawing.add(draft.frames)

    def _show_on_screen(self, draft: Draft) -> None:
        """Draw it for who watches while it is on no light, in the shape that it was
        given, else in that of its last light. Without either it isn't drawn, nor when
        it is known to take too long."""
        shape = draft.own_shape or draft.effect.status.shape
        if (
            shape is None
            or draft.virtual_id is not None
            or draft.frames is not None
            or draft.screen_problem is not None
        ):
            return
        screen = Screen(shape)
        draft.effect.activate(screen)
        frame = partial(self._draw_on_screen, draft.id, draft.effect, screen)
        draft.frames = Drawn(f"Draft {draft.id}", frame)
        self._ledfx.drawing.add(draft.frames)

    def _leave_screen(self, draft: Draft) -> None:
        if draft.frames is None:
            return
        if self._ledfx.drawing.remove(draft.frames, LONGEST_WAIT_S):
            draft.effect._deactivate()
        else:
            self._start_afresh(draft)
        draft.frames = None

    @contextmanager
    def _between_frames(self, draft: Draft) -> Generator[None, None, None]:
        """While this runs, no frame of draft is drawn on the screen. A frame holds the
        lock of the effect, and the loop would wait for it with each change."""
        if draft.frames is not None:
            is_free = self._ledfx.drawing.remove(draft.frames, LONGEST_WAIT_S)
            if not is_free:
                self._start_afresh(draft)
                draft.frames = None
                self._show_on_screen(draft)
        try:
            yield
        finally:
            if draft.frames is not None:
                self._ledfx.drawing.add(draft.frames)

    def _start_afresh(self, draft: Draft) -> None:
        """Give draft an effect of its own again, as nobody knows when the one that
        draws a long frame is free. That one is let go when its frame has ended."""
        old = draft.effect
        self._outlived.add(old)
        version = version_of(draft.description, self._ledfx.palette)
        draft.effect = old.anew(draft.revision, version)

    def _long_frame_ended(self, effect: DraftEffect) -> None:
        if effect in self._outlived:
            self._outlived.remove(effect)
            effect._deactivate()

    def _stop_on_screen(self, draft_id: str, effect: DraftEffect) -> None:
        """It takes too long there. Its state says so."""
        draft = self._drafts.get(draft_id)
        if draft is None or draft.effect is not effect or draft.frames is None:
            return
        self._leave_screen(draft)
        draft.screen_problem = _TOO_SLOW_AT_SIZE
        self._changed(draft)

    def _draw_on_screen(
        self, draft_id: str, effect: DraftEffect, screen: Screen
    ) -> float | None:
        """Drawn.draw, on the drawing thread: as often as a preview wants it, and no
        more once nobody watches."""
        fps = self._ledfx.preview_sampler.fps_wanted(PreviewKind.DRAFT, draft_id)
        if fps is None:
            return None
        # The effect has the more time for a frame, the fewer are drawn.
        screen.refresh_rate = min(max(fps, LOWEST_FPS), SCREEN_FPS)
        began, worked_before = time.perf_counter(), time.thread_time()
        effect._render()
        took = time.perf_counter() - began
        loop = self._ledfx.loop
        if took >= LONGEST_WAIT_S / 2:  # somebody may have given up on it
            call_on_loop(loop, self._long_frame_ended, effect)
        if not effect.left_out_a_frame:
            is_long = time.thread_time() - worked_before >= TOO_LONG_S
            screen.long_frames = screen.long_frames + 1 if is_long else 0
        if screen.long_frames >= TOO_LONG_FRAMES or effect.too_slow:
            call_on_loop(loop, self._stop_on_screen, draft_id, effect)
            return None
        due_in = max(0.001, 1 / screen.refresh_rate - took)
        return LeftOut(due_in) if effect.left_out_a_frame else due_in

    # ---- its light

    def _show(self, draft: Draft, virtual_id: VirtualId) -> None:
        """Show draft on a light, but not on one that is switched off: that stays
        dark until somebody turns it on and sends the draft there again."""
        if self._ledfx.virtuals.is_switched_off(virtual_id):
            draft.light_lost = LightLost.OFF
            return
        if draft.own_shape is None:
            draft.screen_problem = None  # it will have the shape of this light
        self._take_settings_of_light(draft, virtual_id)
        on_lost = partial(self._light_lost, draft)
        self._ledfx.virtuals.show_draft(virtual_id, draft.effect, on_lost)
        draft.virtual_id = virtual_id

    def _take_settings_of_light(self, draft: Draft, virtual_id: VirtualId) -> None:
        if draft.as_on_light is None:
            return
        defaults = type(draft.effect).config_model()().as_dict()
        draft.effect.update_config(
            {**defaults, **draft.settings_on(virtual_id)}, is_told=False
        )

    def _tell_light(self, draft: Draft) -> None:
        """Who reads the light sees the name of its draft too."""
        if draft.virtual_id is not None:
            self._ledfx.events.fire_event(
                ResourceChangedEvent(Resource.VIRTUAL, draft.virtual_id)
            )

    def _light_lost(self, draft: Draft, reason: LightLost) -> None:
        draft.virtual_id = None
        draft.light_lost = reason
        if draft.id in self._drafts:
            self._show_on_screen(draft)
            self._changed(draft)

    def _leave_light(self, draft: Draft) -> None:
        """Nobody operated the light, so a silence scene that shows goes on."""
        if draft.virtual_id is not None:
            with self._ledfx.events.automated():
                self._ledfx.virtuals.end_draft(draft.virtual_id, draft.effect)
            draft.virtual_id = None

    def _look_at(self, draft_id: str) -> None:
        """Something about how a draft runs has changed. One that can't go on gives
        its light back."""
        draft = self._drafts.get(draft_id)
        if draft is None:
            return
        status = draft.effect.status
        if draft.virtual_id is not None and (status.is_dark or status.too_slow):
            self._leave_light(draft)
            draft.light_lost = (
                LightLost.FAILED if status.is_dark else LightLost.TOO_SLOW
            )
            self._show_on_screen(draft)
        self._changed(draft)

    # ---- trying out

    async def _try_change(
        self, draft: Draft, changes: DraftChanges, number: int
    ) -> _Trial | None:
        """Try out what request number makes of draft. When others have changed that
        meanwhile, it was tried in the wrong place, and what that refused says
        nothing: then it is tried once more, and the others wait. So nobody who keeps
        changing a draft holds another up.

        None when there is nothing to try. Raises NotFound when the draft ends
        meanwhile. Nothing else runs between the last look at the draft and the
        caller, which has to take the change before it awaits anything."""
        with self._checking(changes.get("description", draft.description)) as sent:
            tried = await self._try_out(draft, changes, number, sent)
            async with draft.turn:
                self.get_or_raise(draft.id)
                # More than once only when the draft loses its light, say.
                while self._outcome(draft, changes, number) != tried.outcome:
                    tried = await self._try_out(draft, changes, number, sent)
                    self.get_or_raise(draft.id)
        if tried.refusal is not None:
            raise tried.refusal
        if tried.trial is None:
            return None
        return replace(tried.trial, description=sent.description)

    def _outcome(self, draft: Draft, changes: DraftChanges, number: int) -> _Outcome:
        """A later request may have set the same thing: then that stays."""
        is_new = "description" in changes and draft.may_set("definition", number)
        virtual_id = draft.virtual_id
        if "virtual_id" in changes and draft.may_set("light", number):
            virtual_id = changes["virtual_id"]
        on_screen, sets_shape = draft.own_shape, False
        if "shape" in changes and draft.may_set("shape", number):
            on_screen, sets_shape = changes["shape"], True
        if on_screen is None and virtual_id is None:
            on_screen = draft.effect.status.shape
        is_shown_so = (
            virtual_id is None and draft.frames is not None and on_screen == draft.shape
        )
        return _Outcome(
            revision=None if is_new else draft.revision,
            virtual_id=virtual_id,
            moves=virtual_id is not None and virtual_id != draft.virtual_id,
            on_screen=on_screen,
            is_new_shape=sets_shape and on_screen is not None and not is_shown_so,
            is_shown_so=is_shown_so,
        )

    async def _try_out(
        self, draft: Draft, changes: DraftChanges, number: int, sent: _Sent
    ) -> _Tried:
        outcome = self._outcome(draft, changes, number)
        if not outcome.is_to_be_tried:
            return _Tried(outcome)
        if not outcome.is_new:
            sent.description = draft.description
        pictures = await self._ledfx.pictures.load(picture_srcs(sent.description))
        # The draft can have changed meanwhile, also its definition.
        outcome = self._outcome(draft, changes, number)
        if not outcome.is_to_be_tried:
            return _Tried(outcome)
        if not outcome.is_new:
            sent.description = draft.description
            # One that was missing can have been uploaded since. One that is shown
            # and was deleted stays.
            pictures = without_missing(pictures)
        try:
            trial = await self._try_outcome(draft, outcome, sent, pictures)
        except LedFxError as refusal:
            return _Tried(outcome, refusal=refusal)
        return _Tried(outcome, trial)

    async def _try_outcome(
        self, draft: Draft, outcome: _Outcome, sent: _Sent, pictures: Pictures
    ) -> _Trial:
        """Try out a new definition where the draft is to be, and in the shape that it
        has for the time without a light, so that nothing is drawn there unmeasured. A
        new light and a new shape are tried in any case."""
        is_new, virtual_id = outcome.is_new, outcome.virtual_id
        on_light = virtual_id is not None
        with_its_own = {**draft.effect.pictures, **pictures}
        version = version_of(sent.description, self._ledfx.palette)
        pace: Pace | None = None
        screen_problem: Told | None = None
        if virtual_id is not None and outcome.moves:
            refusal = _in_definition if is_new else _on_this_light
            pace = await self._try_on_light(virtual_id, version, with_its_own, refusal)
        elif is_new and (on_light or outcome.is_shown_so):
            pace = await self._try_where_it_is(draft, version, with_its_own)
        is_tried_on_screen = outcome.is_new_shape or (
            is_new and not outcome.is_shown_so
        )
        if outcome.on_screen is not None and is_tried_on_screen:
            is_to_blame = is_new and not on_light
            refusal = _in_definition_on_screen if is_to_blame else _in_shape
            try:
                screen_pace = await self._try_on(
                    Screen(outcome.on_screen), version, with_its_own, refusal
                )
            except LedFxError as refused:
                if outcome.is_new_shape or not on_light:
                    raise
                screen_problem = refused.told
            else:
                pace = pace if on_light else screen_pace
        return _Trial(sent.description, version, pace, pictures, screen_problem)

    async def _try_where_it_is(
        self, draft: Draft, version: Version, pictures: Pictures
    ) -> Pace | None:
        """Try version out where the draft is drawn now. None when it is taken from
        there meanwhile."""
        with self._between_frames(draft):
            effect = draft.effect  # not one that is still in a long frame
        try:
            return await self._ledfx.loop.run_in_executor(
                None, effect.try_out, version, pictures
            )
        except (NodeFailed, TooHeavy) as error:
            refusal = (
                _in_definition if draft.frames is None else _in_definition_on_screen
            )
            raise refusal(version.description, error) from error
        except RuntimeError:  # it has lost its light meanwhile
            return None

    async def _try_on_light(
        self,
        virtual_id: VirtualId,
        version: Version,
        pictures: Pictures,
        refusal: "Callable[[Description, NodeFailed | TooHeavy], LedFxError]",
    ) -> Pace:
        """Try version out for a light that doesn't show it yet."""
        light = self._ledfx.virtuals.can_show_draft(virtual_id)
        return await self._try_on(light, version, pictures, refusal)

    async def _try_on(
        self,
        canvas: Canvas,
        version: Version,
        pictures: Pictures,
        refusal: "Callable[[Description, NodeFailed | TooHeavy], LedFxError]",
    ) -> Pace:
        try:
            return await self._ledfx.loop.run_in_executor(
                None,
                try_out,
                version,
                grid_of(canvas),
                budget_of(canvas, has_whole_effects=version.has_whole_effects),
                Memory(pictures=pictures),
                SILENCE,
            )
        except (NodeFailed, TooHeavy) as error:
            raise refusal(version.description, error) from error

    # ---- its end

    def _ensure_room(self) -> None:
        if len(self._drafts) >= MAX_DRAFTS:
            raise Conflict(
                Message(
                    "too_many_effects_tried_out",
                    "{most} effects are being tried out already. Close one of them"
                    " first.",
                    most=MAX_DRAFTS,
                )
            )

    def _renew(self, draft: Draft) -> None:
        if draft.end_timer is not None:
            draft.end_timer.cancel()
        draft.end_timer = self._ledfx.loop.call_later(
            draft.duration_s, self._time_is_up, draft
        )

    def _time_is_up(self, draft: Draft) -> None:
        if draft.turn.locked():  # who renews it may be waiting for that
            draft.end_timer = self._ledfx.loop.call_later(1, self._time_is_up, draft)
        elif self._drafts.get(draft.id) is draft:
            _LOGGER.info("A draft ends: nobody renewed it")
            self.end(draft.id)

    def _forget(self, draft: Draft) -> None:
        if draft.end_timer is not None:
            draft.end_timer.cancel()
        del self._drafts[draft.id]
        self._leave_screen(draft)
        self._ledfx.preview_sampler.forget(PreviewKind.DRAFT, draft.id)
        self._changed(draft, "removed")

    def _changed(self, draft: Draft, change: "ResourceChange" = "changed") -> None:
        self._ledfx.events.fire_event(
            ResourceChangedEvent(Resource.EFFECT_DRAFT, draft.id, change)
        )


def loc_of_node(description: Description, node_id: str | None) -> list[str | int]:
    """Where a node is in a request's definition; of None, the whole definition."""
    for index, node in enumerate(description.nodes):
        if node.id == node_id:
            return ["definition", "nodes", index]
    return ["definition"]


def _reason(error: NodeFailed | TooHeavy) -> Message:
    if isinstance(error, TooHeavy):
        return Message(
            "effect_too_slow", "This effect takes too long to draw on this light"
        )
    _LOGGER.warning("%s: %s", error, error.__cause__)
    return Message(
        "node_not_drawn", "LedFx can't draw this node. See the log for details."
    )


def _reason_on_screen(error: NodeFailed | TooHeavy) -> Message:
    return _TOO_SLOW_AT_SIZE if isinstance(error, TooHeavy) else _reason(error)


def _in_definition(
    description: Description, error: NodeFailed | TooHeavy
) -> LedFxError:
    """The refusal of a definition that was sent, at the node that is to blame."""
    node_id = error.node_id if isinstance(error, NodeFailed) else error.dearest_node
    return Invalid(_reason(error), loc=("body", *loc_of_node(description, node_id)))


def _in_definition_on_screen(
    description: Description, error: NodeFailed | TooHeavy
) -> LedFxError:
    """The same without a light."""
    refused = _in_definition(description, error)
    return Invalid(_reason_on_screen(error), loc=refused.loc)


def _in_shape(_description: Description, error: NodeFailed | TooHeavy) -> LedFxError:
    """The refusal of a shape, for a definition that is fine elsewhere."""
    return Invalid(_reason_on_screen(error), loc=("body", "shape"))


def _on_this_light(
    _description: Description, error: NodeFailed | TooHeavy
) -> LedFxError:
    return Conflict(_reason(error))
