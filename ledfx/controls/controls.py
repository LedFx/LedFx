"""The buttons and faders outside LedFx that operate the lights.

An integration hears them, and says so with heard and silent. It doesn't know what one
does: people set that up here, in one list for all kinds.

A button does one thing. A fader can do several, each a mapping of its own: the speed of
one light and the blur of another, or one setting with Smoke and another with Fire."""

import asyncio
import logging
import time
from collections.abc import Collection, Sequence
from typing import TYPE_CHECKING, Literal, NamedTuple

from pydantic import ValidationError

from ledfx.actions import (
    Brightness,
    Button,
    EffectSlider,
    Fader,
    FaderAction,
    Outcome,
    Result,
    StartScene,
    failed,
)
from ledfx.controls.mappings import (
    ControlKey,
    ControlMapping,
    ControlMappingSettings,
    OscControl,
)
from ledfx.errors import InUse, Invalid, NotFound, ensure_writable
from ledfx.events import Resource, ResourceChange, ResourceChangedEvent
from ledfx.ids import IdKind, new_id
from ledfx.loop_thread import assert_loop_thread
from ledfx.messages import Message

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

PRESS_PAUSE = 1 / 10  # seconds from one press of a button to the next
FADER_PAUSE = 1 / 30  # the same for a fader, and for a light that follows a button
# A fader that moves many lights may not keep LedFx from drawing them: after each step,
# it waits this many times as long as the step took. 60 lights still get 16 steps a
# second, and 20 get 27.
WAIT_PER_STEP = 4

_Wanted = float | Literal["press", "let_go"]
# Of several, the first of these says what came of the fader.
_TELLS_MOST = (
    Outcome.DONE,
    Outcome.FAILED,
    Outcome.NOT_NOW,
    Outcome.NOTHING,
    Outcome.SWITCHED_OFF,
)


class _Row:
    """A mapping, and what it did last."""

    def __init__(self, mapping: ControlMapping) -> None:
        self.mapping = mapping
        nothing = Outcome.NOTHING if mapping.active else Outcome.SWITCHED_OFF
        self.result = Result(nothing)


class ControlState(NamedTuple):
    """What a button or a fader did last."""

    result: Result
    by_mapping: tuple[tuple[str, Result], ...]  # with the id of each


_NOT_SET_UP = ControlState(Result(Outcome.NOT_SET_UP), ())


class _Control:
    """A button or a fader. It does one thing at a time, and then waits a moment."""

    def __init__(self, ledfx: "LedFxCore", rows: Sequence[_Row]) -> None:
        self._ledfx = ledfx
        self.rows = rows
        # Which integration heard it last.
        self.source: str | None = None
        self._active = [row for row in rows if row.mapping.active]
        fader_actions = [
            row.mapping.action
            for row in self._active
            if isinstance(row.mapping.action, FaderAction)
        ]
        self._fader = Fader(ledfx, fader_actions) if fader_actions else None
        self._button: Button | None = None
        if self._active and not isinstance(
            action := self._active[0].mapping.action, FaderAction
        ):
            self._button = Button(ledfx, action)
        self._follows = (
            self._button is not None
            and getattr(self._button.action, "when_pressed", None) == "follow"
        )
        self._is_held = False  # and something follows it
        self._task: asyncio.Task[None] | None = None
        self._next: _Wanted | None = None

    def is_working(self) -> bool:
        return self._task is not None

    def state(self) -> ControlState:
        results = [row.result for row in self.rows]
        return ControlState(
            min(results, key=lambda result: _TELLS_MOST.index(result.outcome)),
            tuple((row.mapping.id, row.result) for row in self.rows),
        )

    def take(self, value: float | None, last: float | None) -> None:
        """See Controls.heard."""
        if self._fader is not None:
            if value is not None and value != last:
                self._want(self.rows[0].mapping.control.share_at(value))
        elif self._button is None:
            return  # switched off
        elif value == 0:
            if self._follows and value != last:
                self._want("let_go")
        elif value is None or not last:
            self._want("press")

    def _want(self, wanted: _Wanted) -> None:
        if self._task is None:
            self._task = self._ledfx.loop.create_task(self._work(wanted))
        elif self._follows or self._fader is not None:
            self._next = wanted  # the newest counts
        # Else it is at work on the last press.

    async def _work(self, wanted: _Wanted | None) -> None:
        pause = PRESS_PAUSE if self._button and not self._follows else FADER_PAUSE
        while wanted is not None:
            began = time.perf_counter()
            await self._do(wanted)
            took = time.perf_counter() - began if self._fader is not None else 0.0
            await asyncio.sleep(max(pause, took * WAIT_PER_STEP))
            wanted, self._next = self._next, None
        self._task = None

    async def _do(self, wanted: _Wanted) -> None:
        if isinstance(wanted, float):
            assert self._fader is not None
            results = self._fader.move(wanted)
            for row, result in zip(self._active, results, strict=True):
                row.result = result
            return
        assert self._button is not None
        (row,) = self._active
        try:
            if wanted == "let_go":
                self.let_go()  # the press says whether it worked
                return
            await self._button.press()
        except Exception as error:  # noqa: BLE001 - failed logs it
            row.result = failed(row.mapping.action, error)
        else:
            self._is_held = self._follows
            row.result = Result(Outcome.DONE)

    def let_go(self) -> None:
        self._is_held = False
        if self._button is not None:
            self._button.let_go()

    def end(self) -> None:
        """It does nothing more, and nothing follows it any longer."""
        if self._task is not None:
            self._task.cancel()
            self._task = None
        self._next = None
        if self._is_held:
            self.let_go()


class Controls:
    """Owns config.control_mappings. Loop only."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        self._rows: list[_Row] = []
        self._not_read: list[dict[str, object]] = []
        self._controls: dict[ControlKey, _Control] = {}
        for stored in ledfx.config.control_mappings:
            try:
                mapping = ControlMapping.model_validate(stored)
                mapping.control.with_range_of(None)
                self._check_fits(mapping)
            except (ValidationError, Invalid, InUse):
                # A later LedFx can have stored it. It stays in config.json.
                self._not_read.append(stored)
            else:
                self._rows.append(_Row(mapping))
        if self._not_read:
            _LOGGER.warning(
                "LedFx can't use %s of the stored buttons and faders",
                len(self._not_read),
            )
        for key in {row.mapping.control.key for row in self._rows}:
            self._renew(key)

    # ---- what each does ----

    def mappings(self) -> list[ControlMapping]:
        return [row.mapping for row in self._rows]

    def get_or_raise(self, mapping_id: str) -> ControlMapping:
        """Raises NotFound."""
        return self._row(mapping_id).mapping

    def _row(self, mapping_id: str) -> _Row:
        for row in self._rows:
            if row.mapping.id == mapping_id:
                return row
        raise NotFound("Control mapping", mapping_id)

    def _of(self, key: ControlKey) -> list[_Row]:
        return [row for row in self._rows if row.mapping.control.key == key]

    def _check_fits(self, mapping: ControlMapping) -> None:
        """Raises InUse when the same button or fader has a mapping that this one can't be
        beside."""
        for row in self._of(mapping.control.key):
            other = row.mapping
            if other.id == mapping.id:
                continue
            if not isinstance(mapping.action, FaderAction) or not isinstance(
                other.action, FaderAction
            ):
                taken = Message(
                    "control_taken",
                    "This button or fader already does something else",
                )
            elif _what_moves(mapping.action) == _what_moves(other.action):
                taken = Message("control_does_that", "This fader already does that")
            else:
                continue
            raise InUse(taken, "control_mapping", other.id, loc=("body", "control"))

    def create(self, settings: ControlMappingSettings) -> ControlMapping:
        """Have a button or a fader do something, and store that. Raises SafeMode, and
        InUse when it does something already that this can't be beside."""
        assert_loop_thread(self._ledfx.loop)
        mapping_id = new_id(
            IdKind.CONTROL_MAPPING, {row.mapping.id for row in self._rows}
        )
        return self._put(ControlMapping(id=mapping_id, **dict(settings)))

    def update(
        self, mapping_id: str, settings: ControlMappingSettings
    ) -> ControlMapping:
        """Change what a mapping does, and store it. Raises what create raises, and
        NotFound."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)  # safe mode answers before a 404
        self._row(mapping_id)
        return self._put(ControlMapping(id=mapping_id, **dict(settings)))

    def remove(self, mapping_id: str) -> None:
        """Raises SafeMode and NotFound."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        gone = self._row(mapping_id)
        self._store([row for row in self._rows if row is not gone])

    def _put(self, mapping: ControlMapping) -> ControlMapping:
        """In the place of the one with its id, or as a new one. Raises Invalid when its
        fader has no range."""
        ensure_writable(self._ledfx)
        known = self._of(mapping.control.key)
        control = mapping.control.with_range_of(
            known[0].mapping.control if known else None
        )
        mapping = mapping.model_copy(update={"control": control})
        self._check_fits(mapping)
        rows = [_with_range_of(row, mapping.control) for row in self._rows]
        for place, row in enumerate(rows):
            if row.mapping.id == mapping.id:
                if row.mapping != mapping:
                    rows[place] = _Row(mapping)
                break
        else:
            rows.append(_Row(mapping))
        self._store(rows)
        return mapping

    def _store(self, rows: list[_Row]) -> None:
        before = {row.mapping.id: row.mapping for row in self._rows}
        after = {row.mapping.id: row.mapping for row in rows}
        if after == before:
            return
        self._rows = rows
        self._ledfx.config.control_mappings = [
            *(row.mapping.model_dump(mode="json") for row in rows),
            *self._not_read,
        ]
        self._ledfx.config_store.request_save()
        changed = {
            mapping_id
            for mapping_id in before.keys() | after.keys()
            if before.get(mapping_id) != after.get(mapping_id)
        }
        both = [*before.values(), *after.values()]
        for key in {one.control.key for one in both if one.id in changed}:
            self._renew(key)
        for mapping_id in sorted(changed):
            self._tell(mapping_id, "changed" if mapping_id in after else "removed")

    def _renew(self, key: ControlKey) -> None:
        """After a change of what it does. What it still had to do is left out."""
        if (control := self._controls.pop(key, None)) is not None:
            control.end()
        if rows := self._of(key):
            self._controls[key] = _Control(self._ledfx, rows)

    def _tell(self, mapping_id: str, change: ResourceChange) -> None:
        self._ledfx.events.fire_event(
            ResourceChangedEvent(Resource.CONTROL_MAPPING, mapping_id, change)
        )

    # Those that name something that is deleted stay, and do nothing until they get
    # another one: nobody has to set up 20 faders again after a mistake.

    def naming_virtuals(self, virtual_ids: Collection[str]) -> list[str]:
        """The ids of those that are only for one of these virtuals."""
        return [
            one.id
            for one in self.mappings()
            if isinstance(one.action, Brightness | EffectSlider)
            and one.action.virtual_id in virtual_ids
        ]

    def naming_scene(self, scene_id: str) -> list[str]:
        """The ids of those that start the scene."""
        return [
            one.id
            for one in self.mappings()
            if isinstance(one.action, StartScene) and one.action.scene_id == scene_id
        ]

    # ---- what comes ----

    def heard(
        self, key: ControlKey, value: float | None, *, last: float | None, source: str
    ) -> None:
        """Somebody used a button or a fader: do what is set up for it. value: what it
        sends now. 0 lets a button go, and all else presses it, None too. last: what it
        sent just before, or None when that was a while ago. source: the id of the
        integration that heard it."""
        assert_loop_thread(self._ledfx.loop)
        control = self._controls.get(key)
        if control is not None:
            control.source = source
            control.take(value, last)

    def silent(self, source: str) -> None:
        """The integration hears nothing more: nothing follows its buttons any longer,
        and what still had to be done is left out."""
        assert_loop_thread(self._ledfx.loop)
        for control in self._controls.values():
            if control.source == source:
                control.end()

    def is_set_up(self, key: ControlKey) -> bool:
        return key in self._controls

    def state(self, key: ControlKey) -> ControlState:
        control = self._controls.get(key)
        return _NOT_SET_UP if control is None else control.state()

    def is_working(self) -> bool:
        """Whether something is still being done."""
        return any(control.is_working() for control in self._controls.values())


def _what_moves(action: FaderAction) -> tuple[object, ...]:
    """What no two mappings of a fader can have in common."""
    if isinstance(action, EffectSlider):
        return action.type, action.virtual_id, action.setting, action.effect_type
    return action.type, action.virtual_id


def _with_range_of(row: _Row, control: OscControl) -> _Row:
    """What a fader sends is the same for all that it does."""
    mapping = row.mapping
    if mapping.control.key != control.key or mapping.control == control:
        return row
    return _Row(mapping.model_copy(update={"control": control}))
