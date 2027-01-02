"""The buttons and faders outside LedFx that operate the lights.

An integration hears them, and says so with heard and silent. It doesn't know what one
does: people set that up here, in one list for all kinds.

A button does one thing. A fader can do several, each a mapping of its own: the speed of
one light and the blur of another, or one setting with Smoke and another with Fire."""

import asyncio
import logging
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import TYPE_CHECKING, NamedTuple

from pydantic import ValidationError

from ledfx.actions import (
    Brightness,
    Button,
    EffectSlider,
    FaderAction,
    FaderMove,
    Outcome,
    PressPad,
    Result,
    StartScene,
    failed,
    move_faders,
)
from ledfx.controls.finding import ControlFinder, Tell, Universe
from ledfx.controls.mappings import (
    Control,
    ControlKey,
    ControlMapping,
    ControlMappingSettings,
    DmxControl,
    DmxKey,
    OscKey,
    Press,
)
from ledfx.errors import InUse, Invalid, NotFound, ensure_writable
from ledfx.events import Resource, ResourceChange, ResourceChangedEvent
from ledfx.ids import IdKind, new_id
from ledfx.integrations.dmx_input import telling_what_dmx_maps
from ledfx.loop_thread import assert_loop_thread
from ledfx.messages import Message

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

PRESS_PAUSE = 1 / 10  # seconds from one press of a button to the next
FADER_PAUSE = 1 / 30  # the same for a fader, and for a light that follows a button
# Faders that move many lights may not keep LedFx from drawing them: after each step,
# they wait this many times as long as the step took.
WAIT_PER_STEP = 3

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


class _Faders:
    """Moves the faders, all of them in one step, and then waits a moment: what LedFx
    spends on them doesn't grow with how many somebody moves. The newest place of each
    counts. kind: what it moves, as the brightness doesn't wait for slower sliders."""

    def __init__(self, ledfx: "LedFxCore", kind: type[FaderAction]) -> None:
        self._ledfx = ledfx
        self._kind = kind
        self._wanted: dict[_Control, float] = {}
        self._task: asyncio.Task[None] | None = None

    def is_working(self) -> bool:
        return self._task is not None

    def move(self, fader: "_Control", share: float) -> None:
        if not any(isinstance(action, self._kind) for action in fader.actions):
            return
        self._wanted.pop(fader, None)  # of two that move the same, the last one counts
        self._wanted[fader] = share
        if self._task is None:
            self._task = self._ledfx.loop.create_task(self._work())

    def forget(self, fader: "_Control") -> None:
        self._wanted.pop(fader, None)

    async def _work(self) -> None:
        while self._wanted:
            began = time.perf_counter()
            self._step()
            took = time.perf_counter() - began
            await asyncio.sleep(max(FADER_PAUSE, took * WAIT_PER_STEP))
        self._task = None

    def _step(self) -> None:
        wanted = self._wanted.copy()
        self._wanted.clear()
        moves = [
            FaderMove(
                share,
                [one for one in fader.actions if isinstance(one, self._kind)],
                fader.by_dmx,
            )
            for fader, share in wanted.items()
        ]
        for fader, came in zip(wanted, move_faders(self._ledfx, moves), strict=True):
            fader.take_results(came)


class _Control:
    """A button or a fader. A button does one thing at a time, and then waits a moment."""

    def __init__(
        self, ledfx: "LedFxCore", rows: Sequence[_Row], faders: Sequence[_Faders]
    ) -> None:
        self._ledfx = ledfx
        self._faders = faders
        self.rows = rows
        self._control = rows[0].mapping.control  # the same in all of them
        self.by_dmx = isinstance(self._control, DmxControl)
        self.source: str | None = None  # that it came from last
        self._active = [row for row in rows if row.mapping.active]
        # Empty for a button.
        self.actions = [
            row.mapping.action
            for row in self._active
            if isinstance(row.mapping.action, FaderAction)
        ]
        self._button: Button | None = None
        if self._active and not isinstance(
            action := self._active[0].mapping.action, FaderAction
        ):
            self._button = Button(ledfx, action, by_dmx=self.by_dmx)
        self._follows = (
            self._button is not None
            and getattr(self._button.action, "when_pressed", None) == "follow"
        )
        self._is_down = False
        self._is_held = False  # and something follows it
        self._task: asyncio.Task[None] | None = None
        self._next: Press | None = None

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
        if self.actions:
            if value is not None and value != last:
                share = self._control.share_at(value)
                for faders in self._faders:
                    faders.move(self, share)
            return
        was_down = self._control.is_down_at(last, self._is_down)
        pressed = self._control.press_in(value, last, is_down=was_down)
        self._is_down = self._control.is_down_at(value, was_down)
        if self._button is None or pressed is None:
            return
        if pressed == "press" or self._follows:
            self._want(pressed)

    def stand_at(self, value: float) -> None:
        """See Controls.stands_at."""
        self._is_down = self._control.is_down_at(value, self._is_down)
        if self._is_held and not self._is_down:
            self._want("let_go")

    def _want(self, wanted: Press) -> None:
        if self._task is None:
            self._task = self._ledfx.loop.create_task(self._work(wanted))
        elif self._follows:
            self._next = wanted  # the newest counts
        # Else it is at work on the last press.

    async def _work(self, wanted: Press | None) -> None:
        pause = FADER_PAUSE if self._follows else PRESS_PAUSE
        while wanted is not None:
            await self._do(wanted)
            await asyncio.sleep(pause)
            wanted, self._next = self._next, None
        self._task = None

    async def _do(self, wanted: Press) -> None:
        assert self._button is not None
        (row,) = self._active
        try:
            if wanted == "let_go":
                self.let_go()  # the press says whether it worked
                return
            result = await self._button.press()
        except Exception as error:  # noqa: BLE001 - failed logs it
            row.result = failed(error, doing=row.mapping.action.type)
        else:
            self._is_held = self._follows
            row.result = result

    def take_results(self, came: Mapping[FaderAction, Result]) -> None:
        for row, action in zip(self._active, self.actions, strict=True):
            row.result = came.get(action, row.result)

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
        for faders in self._faders:
            faders.forget(self)
        if self._is_held:
            self.let_go()


class Controls:
    """Owns config.control_mappings. Loop only."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        self._rows: list[_Row] = []
        self._not_read: list[dict[str, object]] = []
        self._controls: dict[ControlKey, _Control] = {}
        self._faders = _Faders(ledfx, EffectSlider), _Faders(ledfx, Brightness)
        self._dmx_channels: dict[str, dict[int, list[int]]] = {}
        self._finders: list[ControlFinder] = []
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
        self._find_dmx_channels()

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
        with telling_what_dmx_maps(self._ledfx):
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
        self._find_dmx_channels()
        for mapping_id in sorted(changed):
            self._tell(mapping_id, "changed" if mapping_id in after else "removed")

    def _renew(self, key: ControlKey) -> None:
        """After a change of what it does. What it still had to do is left out."""
        if (control := self._controls.pop(key, None)) is not None:
            control.end()
        if rows := self._of(key):
            self._controls[key] = _Control(self._ledfx, rows, self._faders)

    def _find_dmx_channels(self) -> None:
        self._dmx_channels = {}
        for key in self._controls:
            if isinstance(key, DmxKey):
                universes = self._dmx_channels.setdefault(key.protocol, {})
                universes.setdefault(key.universe, []).append(key.channel)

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

    def moved_by_dmx(self) -> tuple[set[str], set[str]]:
        """The ids of the virtuals and of the sets of pads that a desk operates, and that
        can be kept off it."""
        virtual_ids: set[str] = set()
        pad_set_ids: set[str] = set()
        for one in self.mappings():
            if not isinstance(one.control, DmxControl):
                continue
            match one.action:
                case (
                    Brightness(virtual_id=str(virtual_id))
                    | EffectSlider(virtual_id=str(virtual_id))
                ):
                    virtual_ids.add(virtual_id)
                case EffectSlider():
                    virtual_ids.update(v.id for v in self._ledfx.virtuals.values())
                case PressPad(pad_set_id=pad_set_id):
                    pad_set_ids.add(pad_set_id)
        return virtual_ids, pad_set_ids

    # ---- what comes ----

    def dmx_channels(self, protocol: str) -> Mapping[int, Collection[int]]:
        """The channels that something is set up for, by universe."""
        return self._dmx_channels.get(protocol, {})

    def heard(
        self,
        key: ControlKey,
        value: float | None,
        *,
        last: float | None,
        quiet_for: float,
        source: str,
    ) -> None:
        """Somebody used a button or a fader: do what is set up for it. value: what it
        sends now, or None when that is no number. last: what it sent just before, or
        None when that was a while ago. quiet_for: how many seconds it had sent nothing
        before. source: a name for where it comes from, as silent gets it."""
        assert_loop_thread(self._ledfx.loop)
        if isinstance(key, OscKey):
            for finder in self._finders:
                finder.heard(key, value, quiet_for=quiet_for, source=source)
        control = self._controls.get(key)
        if control is not None:
            control.source = source
            control.take(value, last)

    def desk_sent(self, source: str, universe: Universe, *, went_far: bool) -> None:
        """A desk sends something else than before, set up or not, for whoever looks for
        a fader. went_far: as Moves.add says."""
        assert_loop_thread(self._ledfx.loop)
        for finder in self._finders:
            finder.desk_sent(source, universe, went_far=went_far)

    def stands_at(self, key: ControlKey, value: float) -> None:
        """Where a button or a fader is after a silence. That is no move, but a button
        that was down before lets go if it isn't any longer."""
        assert_loop_thread(self._ledfx.loop)
        control = self._controls.get(key)
        if control is not None:
            control.stand_at(value)

    def silent(self, source: str) -> None:
        """Nothing comes from there any more: nothing follows its buttons any longer, and
        what still had to be done is left out."""
        assert_loop_thread(self._ledfx.loop)
        for control in self._controls.values():
            if control.source == source:
                control.end()
        for finder in self._finders:
            finder.forget(source)

    def find(self, tell: Tell) -> Callable[[], None]:
        """Find the button or the fader that somebody uses from now on, and tell of it
        and of all that it sends. On a desk, another one can take its place later. Call
        what comes back to end that."""
        assert_loop_thread(self._ledfx.loop)
        finder = ControlFinder(self._ledfx.loop, tell, self.is_set_up)
        self._finders.append(finder)

        def end() -> None:
            finder.end()
            self._finders.remove(finder)

        return end

    def is_finding(self) -> bool:
        """Whether somebody wants to hear of every button and fader, set up or not."""
        return bool(self._finders)

    def is_set_up(self, key: ControlKey) -> bool:
        return key in self._controls

    def results(self) -> list[tuple[str, Result]]:
        """What each mapping did last, with its id."""
        return [(row.mapping.id, row.result) for row in self._rows]

    def state(self, key: ControlKey) -> ControlState:
        control = self._controls.get(key)
        return _NOT_SET_UP if control is None else control.state()

    def is_working(self) -> bool:
        """Whether something is still being done."""
        at_work = (*self._faders, *self._controls.values())
        return any(one.is_working() for one in at_work)


def _what_moves(action: FaderAction) -> tuple[object, ...]:
    """What no two mappings of a fader can have in common."""
    if isinstance(action, EffectSlider):
        return action.type, action.virtual_id, action.setting, action.effect_type
    return action.type, action.virtual_id


def _with_range_of(row: _Row, control: Control) -> _Row:
    """What a fader sends is the same for all that it does."""
    mapping = row.mapping
    if mapping.control.key != control.key or mapping.control == control:
        return row
    return _Row(mapping.model_copy(update={"control": control}))
