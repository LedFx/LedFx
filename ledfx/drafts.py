"""Effects that are being made: a client shows a draft on a light, and changes it
while it runs.

A draft lives in memory only. It ends when its client no longer renews it, so
none stays when its client is gone. Its light is shown the draft in place of its
own effect (VirtualManager.show_draft), so there is nothing to bring back.
"""

import asyncio
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from functools import partial
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from typing_extensions import override

from ledfx.configuration.fields import VirtualIdStr
from ledfx.effect_builder.description import (
    Description,
    has_palette_id,
    with_palette_id_replaced,
)
from ledfx.effect_builder.effect import (
    SILENCE,
    BuiltEffect,
    Failure,
    budget_of,
    grid_of,
)
from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.made_up_sound import made_up_sound
from ledfx.effect_builder.pace import Pace
from ledfx.effect_builder.pictures import Pictures, without_missing
from ledfx.effect_builder.program import (
    Memory,
    NodeFailed,
    palette_ids,
    picture_srcs,
)
from ledfx.effect_builder.version import TooHeavy, Version, try_out, version_of
from ledfx.effects import Effect
from ledfx.errors import Conflict, Invalid, LedFxError, NotFound, ensure_writable
from ledfx.events import Resource, ResourceChangedEvent
from ledfx.ids import IdKind, new_id
from ledfx.loop_thread import assert_loop_thread, call_on_loop
from ledfx.messages import Message
from ledfx.names import NAME_IN_BODY, ensure_named
from ledfx.saved_effects import SavedChange

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.events import ResourceChange
    from ledfx.virtuals import Virtual

_LOGGER = logging.getLogger(__name__)

MAX_DRAFTS = 8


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


@Effect.no_registration
class DraftEffect(BuiltEffect):
    """Runs a draft, and tells when something about it changes by itself."""

    NAME = "Draft"

    def __init__(
        self,
        ledfx: "LedFxCore",
        version: Version,
        on_change: Callable[[], object],
    ) -> None:
        self._revisions = WeakKeyDictionary({version: 1})
        self._on_change = on_change  # on the drawing thread
        self.sound = DraftSound.LIVE  # set on the loop, and read for each frame
        super().__init__(ledfx, {}, version)
        self._status = self._present_status()

    @property
    def status(self) -> _Status:
        """As the last frame or change left it. The drawing thread may be in the middle
        of a frame: nobody sees half of what that changes."""
        return self._status

    def _present_status(self) -> _Status:
        """For a caller that holds self.lock."""
        return _Status(
            self._revisions[self.running],
            self.failure,
            self.pace,
            self.is_dark,
            self.too_slow,
        )

    def show_revision(self, revision: int, version: Version, pace: Pace | None) -> None:
        with self.lock:
            self._revisions[version] = revision
            self.go_over_to(version, pace)
            self._status = self._present_status()

    @override
    def activate(self, channel: "Virtual") -> None:
        super().activate(channel)
        with self.lock:
            self._status = self._present_status()

    @override
    def go_on_from(self, other: BuiltEffect) -> None:
        super().go_on_from(other)
        with self.lock:
            self._status = self._present_status()

    @override
    def _present_signals(self) -> Signals:
        if self.sound is DraftSound.TEST:
            return made_up_sound(self.now)
        return super()._present_signals()

    @override
    def render(self) -> None:
        super().render()
        status = self._present_status()
        if status != self._status:
            self._status = status
            self._on_change()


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
    virtual_id: VirtualIdStr | None = None
    light_lost: LightLost | None = None
    end_timer: asyncio.TimerHandle | None = None
    # The number of the last request to change it, and for each thing about it, of the
    # request that set it: one whose definition took longer to check comes too late.
    changes_sent: int = field(default=0, repr=False)
    set_by: dict[str, int] = field(default_factory=dict, repr=False)
    # The same of the requests to move it.
    moves_sent: int = field(default=0, repr=False)
    moves_done: int = field(default=0, repr=False)

    def takes(self, thing: str, number: int) -> bool:
        """Let request number set a thing, unless a later one has set it."""
        if number < self.set_by.get(thing, 0):
            return False
        self.set_by[thing] = number
        return True

    @property
    def is_drawn_as_it_is(self) -> bool:
        """Not if its last change failed, though the version before it may be drawn."""
        status = self.effect.status
        return not status.is_dark and status.revision == self.revision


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
        virtual_id: VirtualIdStr | None = None,
        sound: DraftSound = DraftSound.LIVE,
    ) -> Draft:
        """Make a draft that ends duration_s seconds after its last change, and show
        it on a light. Where that runs the saved effect effect_id, the draft goes on
        from there.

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
        description = sent.description
        version = self._with_present_colors(version, description)
        self._ensure_room()  # others can have come meanwhile
        draft_id = new_id(IdKind.DRAFT, self._drafts)
        look = partial(call_on_loop, self._ledfx.loop, self._look_at, draft_id)
        effect = DraftEffect(self._ledfx, version, look)
        effect.show_revision(1, version, pace)
        effect.sound = sound
        draft = Draft(draft_id, name, effect_id, description, duration_s, effect)
        if virtual_id is not None:
            running = self._ledfx.virtuals.get_or_raise(virtual_id).active_effect
            if isinstance(running, BuiltEffect) and running.type == effect_id:
                effect.go_on_from(running)
        effect.take_pictures(pictures)
        if virtual_id is not None:
            self._show(draft, virtual_id)
        self._drafts[draft_id] = draft
        self._renew(draft)
        self._changed(draft)
        return draft

    async def change(
        self,
        draft_id: str,
        *,
        description: Description | None = None,
        duration_s: float | None = None,
        name: str | None = None,
        sound: DraftSound | None = None,
    ) -> Draft:
        """Change what a draft draws, from the next frame on, and renew it. Its time
        goes on, and so does every node that is still there. A definition that can't be
        drawn is refused: that changes nothing, so it doesn't renew the draft. Of two
        that come together the later one counts, for each thing that both change.

        Raises NotFound, and Invalid as create does."""
        assert_loop_thread(self._ledfx.loop)
        draft = self.get_or_raise(draft_id)
        if name is not None:
            ensure_named("effect", name, loc=NAME_IN_BODY)
        draft.changes_sent += 1
        number = draft.changes_sent
        has_changed = False
        if description is not None:
            with self._checking(description) as sent:
                pictures = await self._ledfx.pictures.load(picture_srcs(description))
                draft = self.get_or_raise(draft_id)
                draft.effect.take_pictures(pictures)
                version = version_of(sent.description, self._ledfx.palette)
                pace = await self._try_where_it_is(draft, version, description)
            draft = self.get_or_raise(draft_id)
            if draft.takes("definition", number):
                has_changed = True
                draft.revision += 1
                draft.description = sent.description
                version = self._with_present_colors(version, sent.description)
                draft.effect.show_revision(draft.revision, version, pace)
                if draft.virtual_id is not None:
                    self._ledfx.virtuals.ask_for_light()
        if duration_s is not None and draft.takes("duration", number):
            has_changed |= duration_s != draft.duration_s
            draft.duration_s = duration_s
        if sound is not None and draft.takes("sound", number):
            has_changed |= sound is not draft.effect.sound
            draft.effect.sound = sound
        self._renew(draft)
        if name is not None and draft.takes("name", number) and name != draft.name:
            has_changed = True
            draft.name = name
            self._tell_light(draft)
        if has_changed:
            self._changed(draft)
        return draft

    async def move(self, draft_id: str, virtual_id: VirtualIdStr | None) -> Draft:
        """Show a draft on another light, or on none, and renew it. Of two requests
        that come together the later one counts. Raises as create does, but Conflict
        when it can't be drawn there; the draft stays where it is then, and isn't
        renewed."""
        assert_loop_thread(self._ledfx.loop)
        draft = self.get_or_raise(draft_id)
        draft.moves_sent += 1
        number = draft.moves_sent
        tried: tuple[Version, Pace] | None = None
        found: Pictures = {}
        if virtual_id is not None and virtual_id != draft.virtual_id:
            # One that was missing can have been uploaded since. One that is shown and
            # was deleted stays.
            found = without_missing(
                await self._ledfx.pictures.load(picture_srcs(draft.description))
            )
            draft = self.get_or_raise(draft_id)
            pictures = {**draft.effect.pictures, **found}
            version = version_of(draft.description, self._ledfx.palette)
            pace = await self._try_on_light(
                virtual_id, version, pictures, _on_this_light
            )
            tried = version, pace
            draft = self.get_or_raise(draft_id)
            if number >= draft.moves_done:
                self._ledfx.virtuals.can_show_draft(virtual_id)
        self._renew(draft)
        if number < draft.moves_done:
            return draft
        draft.moves_done = number
        if virtual_id == draft.virtual_id:
            return draft
        self._leave_light(draft)
        draft.light_lost = None
        if virtual_id is not None:
            if (
                tried is not None
                and tried[0].description is draft.description
                and not draft.is_drawn_as_it_is
            ):
                # It failed where it was, but has just passed the trial, so it is
                # shown at once.
                version, pace = tried
                version = self._with_present_colors(version, draft.description)
                draft.effect.show_revision(draft.revision, version, pace)
            draft.effect.take_pictures(found)
            self._show(draft, virtual_id)
        self._changed(draft)
        return draft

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
        if draft.virtual_id is not None:
            # Not among the drafts meanwhile: nobody is to hear that it lost its light.
            del self._drafts[draft.id]
            try:
                self._ledfx.virtuals.set_effect(
                    draft.virtual_id, change.entry.id, None, goes_on_from=draft.effect
                )
            finally:
                self._drafts[draft.id] = draft
        self._forget(draft)
        return change

    def redraw_users_of(self, palette_id: str) -> None:
        """A colour or gradient changed: the drafts with it draw its new value."""
        assert_loop_thread(self._ledfx.loop)
        for draft in self._drafts.values():
            if palette_id in palette_ids(draft.description):
                version = version_of(draft.description, self._ledfx.palette)
                before = draft.effect.status
                draft.effect.show_revision(draft.revision, version, None)
                if draft.effect.status != before:  # it had failed
                    self._changed(draft)

    def replace_in_definitions(self, palette_id: str, value: str) -> None:
        """A colour or gradient is about to be deleted: the drafts with it keep its
        value, also in a node that isn't drawn. A definition with an id that is gone
        would be refused."""
        assert_loop_thread(self._ledfx.loop)
        for sent in self._being_checked:
            if has_palette_id(sent.description, palette_id):
                sent.description = with_palette_id_replaced(
                    sent.description, palette_id, value
                )
        for draft in self._drafts.values():
            if has_palette_id(draft.description, palette_id):
                draft.description = with_palette_id_replaced(
                    draft.description, palette_id, value
                )
                self._changed(draft)

    @contextmanager
    def _checking(self, description: Description) -> Iterator[_Sent]:
        """While this runs, a colour that is deleted is replaced in description too."""
        sent = _Sent(description)
        self._being_checked.append(sent)
        try:
            yield sent
        finally:
            self._being_checked.remove(sent)

    def _with_present_colors(
        self, version: Version, description: Description
    ) -> Version:
        """version, or a new one of description if a colour of the palette in it has
        changed, or was deleted, while it was checked."""
        present = version_of(description, self._ledfx.palette)
        return version if version.has_colors_of(present) else present

    # ---- its light

    def _show(self, draft: Draft, virtual_id: VirtualIdStr) -> None:
        """Show draft on a light, but not on one that is switched off: that stays
        dark until somebody turns it on and moves the draft there again."""
        if self._ledfx.virtuals.is_switched_off(virtual_id):
            draft.light_lost = LightLost.OFF
            return
        on_lost = partial(self._light_lost, draft)
        self._ledfx.virtuals.show_draft(virtual_id, draft.effect, on_lost)
        draft.virtual_id = virtual_id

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
        self._changed(draft)

    # ---- trying out

    async def _try_where_it_is(
        self, draft: Draft, version: Version, description: Description
    ) -> Pace | None:
        """Try version out where the draft is now. On no light, nothing can be
        measured."""
        if draft.virtual_id is None:
            return None
        try:
            return await self._ledfx.loop.run_in_executor(
                None, draft.effect.try_out, version
            )
        except (NodeFailed, TooHeavy) as error:
            raise _in_definition(description, error) from error
        except RuntimeError:  # it has lost its light meanwhile
            return None

    async def _try_on_light(
        self,
        virtual_id: VirtualIdStr,
        version: Version,
        pictures: Pictures,
        refusal: "Callable[[Description, NodeFailed | TooHeavy], LedFxError]",
    ) -> Pace:
        """Try version out for a light that doesn't show it yet."""
        virtual = self._ledfx.virtuals.can_show_draft(virtual_id)
        try:
            return await self._ledfx.loop.run_in_executor(
                None,
                try_out,
                version,
                grid_of(virtual),
                budget_of(virtual),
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
        if self._drafts.get(draft.id) is draft:
            _LOGGER.info("A draft ends: nobody renewed it")
            self.end(draft.id)

    def _forget(self, draft: Draft) -> None:
        if draft.end_timer is not None:
            draft.end_timer.cancel()
        del self._drafts[draft.id]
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
        "node_not_drawn", "LedFx can't draw this node. The log has the details."
    )


def _in_definition(
    description: Description, error: NodeFailed | TooHeavy
) -> LedFxError:
    """The refusal of a definition that was sent, at the node that is to blame."""
    node_id = error.node_id if isinstance(error, NodeFailed) else error.dearest_node
    return Invalid(_reason(error), loc=("body", *loc_of_node(description, node_id)))


def _on_this_light(
    _description: Description, error: NodeFailed | TooHeavy
) -> LedFxError:
    return Conflict(_reason(error))
