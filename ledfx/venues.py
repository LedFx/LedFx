"""Venue manager for LedFx.

A venue is a named collection of virtuals. It provides:
  - a filtered view: only that venue's virtuals are shown in the UI
  - a color-override pad grid (NxM): each pad holds a solid color or gradient
    string; activating a pad overpaints all venue virtuals until cleared.

Venues are persisted in config.json under the "venues" key as a dict keyed
by venue ID.  Each value has the shape:

    {
        "name": str,
        "virtual_ids": [str, ...],          # virtuals belonging to this venue
        "paused": bool,                     # mute DMX Input takeover for this venue
        "color_pads": {
            "rows": int,                    # grid height
            "cols": int,                    # grid width
            "pads": [                       # flat list, row-major order
                {"color": "#rrggbb"},       # solid color pad
                {"gradient": "linear-gradient(...)"},  # gradient pad
                ...
            ]
        }
    }

Exclusive membership is enforced: a virtual may belong to at most one venue.
"""

from __future__ import annotations

import colorsys
import itertools
import logging
from collections.abc import Collection, Mapping, Sequence
from types import MappingProxyType
from typing import TYPE_CHECKING, NamedTuple

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import (
    Venue,
    VenueColorPads,
    VenuePad,
    replace_model,
)
from ledfx.errors import InUse, Invalid, NotFound, ensure_writable
from ledfx.events import Resource, ResourceChange, ResourceChangedEvent
from ledfx.ids import IdKind, new_id
from ledfx.integrations.dmx_input import telling_what_dmx_maps
from ledfx.loop_thread import assert_loop_thread
from ledfx.messages import Message
from ledfx.names import NAME_IN_BODY, ensure_unique_name, name_and_id

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.virtuals import PadNotShown, Virtual

_LOGGER = logging.getLogger(__name__)


# What a pad with neither a color nor a gradient shows.
WHITE = "#ffffff"


def pad_shows(pad: VenuePad) -> str:
    """The color or gradient that the pad gives the lights. A stored pad can
    have both (the gradient is used) or neither (white)."""
    return pad.gradient or pad.color or WHITE


def rainbow_pads(rows: int, cols: int) -> VenueColorPads:
    """A grid with evenly spaced hues on its pads. Raises ValidationError for
    a grid that is too big, before it makes any pad."""
    grid = VenueColorPads(rows=rows, cols=cols)
    n_pads = grid.rows * grid.cols
    for i in range(n_pads):
        r, g, b = colorsys.hls_to_rgb(i / n_pads, 0.5, 1.0)
        hex_color = f"#{int(r * 255):02x}{int(g * 255):02x}{int(b * 255):02x}"
        grid.pads.append(VenuePad(color=hex_color))
    return grid


class GridSize(NamedTuple):
    rows: int
    cols: int


def resized_pads(color_pads: VenueColorPads, size: GridSize) -> VenueColorPads:
    """A grid of this size with the pads that still fit, each at its row and
    column. The others are as in a new venue of this size."""
    grid = rainbow_pads(size.rows, size.cols)
    for index, pad in enumerate(color_pads.pads):
        moved_to = _index_after_resize(index, color_pads, grid)
        if moved_to is not None:
            grid.pads[moved_to] = pad
    return grid


def _index_after_resize(
    index: int, before: VenueColorPads, after: VenueColorPads
) -> int | None:
    """Where the pad at index is in a grid of another size, or None when its row
    or column is gone."""
    row, col = divmod(index, before.cols)
    if row >= after.rows or col >= after.cols:
        return None
    return row * after.cols + col


class ActivePad(NamedTuple):
    """The pad that is on. It keeps the color or gradient it had when it was
    pressed, also when the pad is changed after that."""

    index: int
    shown: str
    press: int
    """Tells one press from the next, also of the same pad."""
    by_dmx: bool
    """Then it isn't for a virtual that keeps DMX off."""


def venue_payload(venue_id: str, venue: Venue) -> dict[str, object]:
    """A venue as the API shows it: its config plus its ID."""
    return {"id": venue_id, **venue.model_dump()}


class VenueManager:
    """Manages venues in LedFx config."""

    def __init__(self, ledfx: LedFxCore) -> None:
        self._ledfx = ledfx
        # The pad that is on, by venue id. In memory, as the override itself.
        self._active_pads: dict[str, ActivePad] = {}
        self._presses = itertools.count(1)

    @property
    def _venues(self) -> dict[str, Venue]:
        return self._ledfx.config.venues

    def _changed(self, venue_id: str, change: ResourceChange = "changed") -> None:
        self._ledfx.events.fire_event(
            ResourceChangedEvent(Resource.PAD_SET, venue_id, change)
        )

    def list_venues(self) -> dict[str, Venue]:
        return dict(self._venues)

    def get_or_raise(self, venue_id: str) -> Venue:
        venue = self._venues.get(venue_id)
        if venue is None:
            raise NotFound("Venue", venue_id)
        return venue

    def ensure_free_name(self, name: str, renamed_id: str | None = None) -> None:
        """Raise NameInUse when another venue is called name, ignoring case and
        surrounding spaces. renamed_id is the venue being renamed, which may
        keep its name, or None for a new one.

        create and update don't ask this, as v1 may use a name twice: v2 calls
        it before them."""
        assert_loop_thread(self._ledfx.loop)
        names = {venue_id: venue.name for venue_id, venue in self._venues.items()}
        ensure_unique_name(
            "pad_set", name, names, exclude_id=renamed_id, loc=NAME_IN_BODY
        )

    def active_pad(self, venue_id: str) -> int | None:
        """The index of the pad pressed last, until the override is cleared."""
        active = self._active_pads.get(venue_id)
        return None if active is None else active.index

    def press_that_is_on(self, venue_id: str) -> int | None:
        """What activate_override returned for the pad that is on."""
        assert_loop_thread(self._ledfx.loop)
        active = self._active_pads.get(venue_id)
        return None if active is None else active.press

    def shown_on(self, virtual_id: str) -> str | None:
        """The color or gradient of the pad that is on in the virtual's venue."""
        for venue_id, active in self._active_pads.items():
            if virtual_id in self._venues[venue_id].virtual_ids:
                return active.shown
        return None

    def pad_for(self, virtual_id: VirtualId) -> str | None:
        """As shown_on, but None for a virtual that keeps DMX off when DMX pressed the
        pad."""
        assert_loop_thread(self._ledfx.loop)
        for venue_id, active in self._active_pads.items():
            if virtual_id in self._venues[venue_id].virtual_ids:
                is_for_it = self._those_it_is_for([virtual_id], by_dmx=active.by_dmx)
                return active.shown if is_for_it else None
        return None

    def pad_not_shown_on(self, venue_id: str) -> dict[VirtualId, PadNotShown]:
        """The venue's virtuals that don't show the pad that is on, and why. Empty
        when no pad is on."""
        assert_loop_thread(self._ledfx.loop)
        if venue_id not in self._active_pads:
            return {}
        why = {
            virtual_id: self._ledfx.virtuals.why_pad_is_not_shown(virtual_id)
            for virtual_id in self.get_or_raise(venue_id).virtual_ids
            if self._ledfx.virtuals.get(virtual_id) is not None
        }
        return {id: reason for id, reason in why.items() if reason is not None}

    def create(
        self,
        name: str,
        rows: int = 4,
        cols: int = 4,
        *,
        virtual_ids: Sequence[VirtualId] = (),
        move: bool = False,
    ) -> tuple[str, Venue]:
        """Create a venue with these virtuals, its pads a rainbow; all or
        nothing. For virtual_ids, move and what it raises, see update."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        members = list(dict.fromkeys(virtual_ids))
        self._check_joining(members, move=move)
        losing = self._venues_without(members)
        venue_id = new_id(IdKind.VENUE, self._venues)
        venue = Venue(
            name=name, virtual_ids=members, color_pads=rainbow_pads(rows, cols)
        )
        moved = [v for v in members if self._find_venue_for_virtual(v) is not None]
        with telling_what_dmx_maps(self._ledfx):
            self._venues.update(losing)
            self._venues[venue_id] = venue
        self._clear_colors(moved)
        self._ledfx.config_store.request_save()
        _LOGGER.info("Created venue %s", name_and_id(name, venue_id))
        for changed_id in (*losing, venue_id):
            self._changed(changed_id)
        return venue_id, venue

    def update(
        self,
        venue_id: str,
        *,
        name: str | None = None,
        virtual_ids: Sequence[VirtualId] | None = None,
        color_pads: VenueColorPads | None = None,
        resize_to: GridSize | None = None,
        changed_pads: Mapping[int, VenuePad] = MappingProxyType({}),
        paused: bool | None = None,
        move: bool = False,
    ) -> Venue:
        """Change what is given; all or nothing.

        paused keeps the DMX input off the venue's virtuals. Pausing also takes
        the color of the pad that is on off them: to an operator, both are
        "this venue's manual takeover".

        virtual_ids replaces the list. While a pad is on, a virtual that
        joins gets the color the others have, and one that leaves loses it.
        With move, one that is in another venue leaves that one. Raises
        NotFound for a new one that isn't there, InUse for one in another venue
        without move, and Invalid (loc body.grid.pads, as in v2) unless there is
        one pad per cell. Changed pads count from the next press.

        resize_to, in place of color_pads, keeps the pads that still fit (see
        resized_pads). The pad that is on goes with its row and column, and off
        when the grid loses those.

        changed_pads, in place of both, has the pads that change, by their index.
        Raises Invalid (loc body.changed_pads, as in v2) for one that isn't there.
        """
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        venue = self.get_or_raise(venue_id)
        changes: dict[str, object] = {}
        joining: list[VirtualId] = []
        leaving: list[VirtualId] = []
        if name is not None:
            changes["name"] = name
        if virtual_ids is not None:
            members = list(dict.fromkeys(virtual_ids))
            joining = [v for v in members if v not in venue.virtual_ids]
            self._check_joining(joining, move=move)
            leaving = [v for v in venue.virtual_ids if v not in members]
            changes["virtual_ids"] = members
        if color_pads is not None:
            _check_pad_count(color_pads)
            changes["color_pads"] = color_pads.model_dump()
        elif resize_to is not None:
            changes["color_pads"] = resized_pads(
                venue.color_pads, resize_to
            ).model_dump()
        elif changed_pads:
            pads = list(venue.color_pads.pads)
            for place, (index, pad) in enumerate(changed_pads.items()):
                loc = ("body", "changed_pads", place, "pad_index")
                self.pad_or_raise(venue_id, index, loc=loc)
                pads[index] = pad
            changes["color_pads"] = replace_model(
                venue.color_pads, pads=pads
            ).model_dump()
        if paused is not None:
            changes["paused"] = paused

        updated = replace_model(venue, **changes)
        if updated == venue:
            return venue
        losing = self._venues_without(joining)
        moved = [v for v in joining if self._find_venue_for_virtual(v) is not None]
        with telling_what_dmx_maps(self._ledfx):
            self._venues.update(losing)
            self._venues[venue_id] = updated
        self._clear_colors(leaving)
        if updated.paused and not venue.paused:
            self._active_pads.pop(venue_id, None)
            self._clear_colors(updated.virtual_ids)
        if resize_to is not None:
            self._keep_pad_in_grid(venue_id, venue.color_pads)
        active = self._active_pads.get(venue_id)
        if active is None:
            self._clear_colors(moved)
        else:
            shows_it = self._those_it_is_for(joining, by_dmx=active.by_dmx)
            self._clear_colors([v for v in moved if v not in shows_it])
            self._show(shows_it, active.shown)
        self._ledfx.config_store.request_save()
        for changed_id in (*losing, venue_id):
            self._changed(changed_id)
        return updated

    def _keep_pad_in_grid(self, venue_id: str, before: VenueColorPads) -> None:
        """Give the pad that is on its index in the venue's new grid."""
        active = self._active_pads.get(venue_id)
        if active is None:
            return
        venue = self._venues[venue_id]
        index = _index_after_resize(active.index, before, venue.color_pads)
        if index is None:
            del self._active_pads[venue_id]
            self._clear_colors(venue.virtual_ids)
        else:
            self._active_pads[venue_id] = active._replace(index=index)

    def _check_joining(self, virtual_ids: list[VirtualId], *, move: bool) -> None:
        """Every virtual exists, and none is in a venue unless move takes it out."""
        self._ledfx.virtuals.ensure_known(virtual_ids)
        if move:
            return
        for virtual_id in virtual_ids:
            owner_id = self._find_venue_for_virtual(virtual_id)
            if owner_id is not None:
                virtual = self._ledfx.virtuals.get_or_raise(virtual_id)
                raise InUse(
                    Message(
                        "light_in_other_pad_set",
                        '"{light}" is already in "{pad_set}"',
                        light=virtual.name,
                        pad_set=self._venues[owner_id].name,
                    ),
                    "pad_set",
                    owner_id,
                )

    def delete(self, venue_id: str) -> None:
        """Delete a venue; its virtuals lose its color."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        venue = self.get_or_raise(venue_id)
        with telling_what_dmx_maps(self._ledfx):
            del self._venues[venue_id]
        self._active_pads.pop(venue_id, None)
        self._clear_colors(venue.virtual_ids)
        self._ledfx.config_store.request_save()
        _LOGGER.info("Deleted venue %s", name_and_id(venue.name, venue_id))
        self._changed(venue_id, "removed")

    def _venues_without(self, virtual_ids: Collection[VirtualId]) -> dict[str, Venue]:
        """The venues that have any of these virtuals, as they are without
        them, by id."""
        return {
            venue_id: replace_model(
                venue,
                virtual_ids=[v for v in venue.virtual_ids if v not in virtual_ids],
            )
            for venue_id, venue in self._venues.items()
            if not set(virtual_ids).isdisjoint(venue.virtual_ids)
        }

    def _find_venue_for_virtual(self, virtual_id: VirtualId) -> str | None:
        """The id of the venue the virtual is in, or None."""
        for venue_id, venue in self._venues.items():
            if virtual_id in venue.virtual_ids:
                return venue_id
        return None

    def holding(self, virtual_ids: Collection[VirtualId]) -> list[str]:
        """The ids of the venues that these virtuals are in."""
        return [
            venue_id
            for venue_id, venue in self._venues.items()
            if any(virtual_id in venue.virtual_ids for virtual_id in virtual_ids)
        ]

    def add_virtual(self, venue_id: str, virtual_id: VirtualId) -> Venue:
        """Add a virtual to the venue; one that is in it already stays."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        venue = self.get_or_raise(venue_id)
        self._ledfx.virtuals.ensure_known([virtual_id])
        return self.update(venue_id, virtual_ids=[*venue.virtual_ids, virtual_id])

    def remove_virtual(self, venue_id: str, virtual_id: VirtualId) -> Venue:
        """Remove a virtual from the venue; it loses the venue's color."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        venue = self.get_or_raise(venue_id)
        remaining = [v for v in venue.virtual_ids if v != virtual_id]
        return self.update(venue_id, virtual_ids=remaining)

    def cleanup_virtual(self, virtual_id: VirtualId) -> None:
        """Remove a virtual that is being deleted from the venue it is in."""
        assert_loop_thread(self._ledfx.loop)
        owner_id = self._find_venue_for_virtual(virtual_id)
        if owner_id is not None:
            self.remove_virtual(owner_id, virtual_id)

    def set_paused(self, venue_id: str, paused: bool) -> Venue:
        """Keep the DMX input off the venue's virtuals, or let it back (see
        update)."""
        assert_loop_thread(self._ledfx.loop)
        return self.update(venue_id, paused=paused)

    def is_paused(self, venue_id: str) -> bool:
        venue = self._venues.get(venue_id)
        return venue is not None and venue.paused

    def keep_dmx_off(self, virtual: Virtual) -> bool:
        """Whether the DMX input is kept off the virtual, or off a venue of it."""
        return virtual.is_dmx_paused() or any(
            venue.paused and virtual.id in venue.virtual_ids
            for venue in self._venues.values()
        )

    def may_dmx_clear(self, venue_id: str) -> bool:
        """Whether DMX may take the pad off that is on in the venue. It may not if the
        pad shows on a virtual that keeps DMX off: a hand pressed it then."""
        return not any(
            virtual.is_dmx_paused() and self.pad_for(virtual_id) is not None
            for virtual_id in self.get_or_raise(venue_id).virtual_ids
            if (virtual := self._ledfx.virtuals.get(virtual_id)) is not None
        )

    def dmx_pause_changed(self, virtual: Virtual) -> None:
        """The virtual keeps DMX off from now on, or not any more: a pad that DMX
        pressed shows on it, or doesn't."""
        assert_loop_thread(self._ledfx.loop)
        shown = self.shown_on(virtual.id)
        # A DMX mapping that colors it lets go with the next frame, and then the pad
        # shows if it may.
        if shown is None or virtual.follows_color:
            return
        if self.pad_for(virtual.id) is not None:
            virtual.set_color_override(shown)
        elif virtual.color_override == shown:
            virtual.clear_color_override()
        self._ledfx.virtuals.follow_pads()

    def pad_or_raise(
        self,
        venue_id: str,
        pad_index: int,
        *,
        loc: tuple[str | int, ...] = ("body", "pad_index"),
    ) -> VenuePad:
        """The venue's pad with this index. Raises Invalid (at loc) when there is no
        such pad, and NotFound when there is no such venue."""
        venue = self.get_or_raise(venue_id)
        pads = venue.color_pads.pads
        if 0 <= pad_index < len(pads):
            return pads[pad_index]
        raise Invalid(
            Message(
                "pad_not_found",
                '"{name}" has no pad with this number. Number of its pads: {count}',
                name=venue.name,
                count=len(pads),
            ),
            loc=loc,
            with_ids=f"Pad index {pad_index} out of range (0-{len(pads) - 1})",
        )

    # Nothing about an override is saved, so it works in safe mode too.

    def activate_override(
        self, venue_id: str, pad_index: int, *, by_dmx: bool = False
    ) -> int:
        """Give the venue's virtuals the pad's color or gradient. One that has no
        effect shows it as it is; one that is switched off stays off (see
        pad_not_shown_on). by_dmx leaves out those that keep DMX off. Returns a
        number for this press (see press_that_is_on). Raises what get_or_raise
        and pad_or_raise raise."""
        assert_loop_thread(self._ledfx.loop)
        venue = self.get_or_raise(venue_id)
        pad = self.pad_or_raise(venue_id, pad_index)
        was_on = self.active_pad(venue_id)
        pressed = ActivePad(pad_index, pad_shows(pad), next(self._presses), by_dmx)
        self._active_pads[venue_id] = pressed
        self._show(
            self._those_it_is_for(venue.virtual_ids, by_dmx=by_dmx), pressed.shown
        )
        if was_on != pad_index:
            self._changed(venue_id)
        self._ledfx.virtuals.ask_for_light()
        return pressed.press

    def _those_it_is_for(
        self, virtual_ids: Sequence[VirtualId], *, by_dmx: bool
    ) -> list[VirtualId]:
        virtuals = self._ledfx.virtuals
        return [
            virtual_id
            for virtual_id in virtual_ids
            if (virtual := virtuals.get(virtual_id)) is not None
            and not (by_dmx and virtual.is_dmx_paused())
        ]

    def clear_override(self, venue_id: str, *, by_dmx: bool = False) -> None:
        """Take the pad's color off the venue's virtuals. by_dmx leaves out those that
        keep DMX off."""
        assert_loop_thread(self._ledfx.loop)
        venue = self.get_or_raise(venue_id)
        self._clear_colors(self._those_it_is_for(venue.virtual_ids, by_dmx=by_dmx))
        if self._active_pads.pop(venue_id, None) is not None:
            self._changed(venue_id)

    def _show(self, virtual_ids: Sequence[VirtualId], shown: str) -> None:
        for virtual_id in virtual_ids:
            virtual = self._ledfx.virtuals.get(virtual_id)
            if virtual is not None:
                virtual.set_color_override(shown)
        self._ledfx.virtuals.follow_pads()

    def _clear_colors(self, virtual_ids: Sequence[VirtualId]) -> None:
        for virtual_id in virtual_ids:
            virtual = self._ledfx.virtuals.get(virtual_id)
            if virtual is not None:
                virtual.clear_color_override()
        self._ledfx.virtuals.follow_pads()


def _check_pad_count(color_pads: VenueColorPads) -> None:
    n_cells = color_pads.rows * color_pads.cols
    if len(color_pads.pads) != n_cells:
        raise Invalid(
            Message(
                "pads_count_wrong",
                "{rows} x {columns} cells need {needed} pads, not {sent}",
                rows=color_pads.rows,
                columns=color_pads.cols,
                needed=n_cells,
                sent=len(color_pads.pads),
            ),
            loc=("body", "grid", "pads"),
        )
