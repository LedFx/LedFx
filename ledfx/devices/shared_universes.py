"""One sender for the Art-Net or sACN devices that have a universe in common.

A packet has all channels of its universe, so two senders would turn each other's
lights dark. SharedUniverses groups the devices that send to the same address and meet
in a universe. Each group has one sender of ledfx_senders, and each device an output of
its own there (SharedOutput), which fills in the device's channels. The group sends
once all lights that keep up have drawn. A device that meets no other one has a group,
and so a sender, to itself. See docs/developer/threading_model.md.
"""

import asyncio
import logging
import threading
import time
from collections.abc import Awaitable, Callable, Hashable, Sequence
from typing import Generic, Protocol
from weakref import WeakSet

import numpy as np
from numpy.typing import NDArray

from ledfx.devices.output_supervisor import FrameDropped, OutputLost, OutputNotReady
from ledfx.devices.universes import (
    LayoutT,
    UniverseUse,
    have_a_universe_in_common,
    why_not_beside,
)
from ledfx.loop_thread import start_on_loop, wait_despite_cancel

_LOGGER = logging.getLogger(__name__)

# A light keeps up while it brought a frame in each of so many rounds. The others wait
# for it. With fewer, they would wait now and then for one at 40 fps beside one at 60.
KEEPS_UP_AFTER_ROUNDS = 4
# A frame that no other follows, such as the black one of a light that goes out, waits
# this long for one, and twice as long at most.
SENT_AFTER_S = 0.05
# A device that is changed closes its output, and opens it again at once, or after a
# lookup of its address. So its channels are free for others only after this long.
LEFT_FOR_GOOD_AFTER_S = 1.0


class SenderPart(Protocol):
    """One device's channels in a sender of ledfx_senders."""

    def fill(self, frame: NDArray[np.generic], /) -> None: ...

    def remove(self) -> None:
        """Clear the channels, and no others."""
        ...


class SenderOfMany(Protocol[LayoutT]):
    """A shared sender of ledfx_senders, with what runs beside it."""

    def suits(self, uses: Sequence[UniverseUse[LayoutT]]) -> bool:
        """Whether it sends as these devices together want it."""
        ...

    def add(self, use: UniverseUse[LayoutT]) -> SenderPart: ...

    def send(self) -> None:
        """Send one picture of all devices."""
        ...

    async def stop(self) -> None:
        """End what runs beside the sender, before close. Loop only."""
        ...

    def close(self, blackout: bool) -> None: ...


class WaitsForChannels(Protocol):
    """The OutputSupervisor of a device whose channels another one has."""

    def retry_now(self) -> None: ...


RunBlocking = Callable[[Callable[[], None]], Awaitable[None]]
# Opens a sender that suits these devices together.
OpenSender = Callable[[Sequence[UniverseUse[LayoutT]]], SenderOfMany[LayoutT]]


class SharedOutput(Generic[LayoutT]):
    """The output of one device: its part of a group's sender. SharedUniverses.join
    makes it."""

    def __init__(
        self,
        shared: "SharedUniverses[LayoutT]",
        name: Callable[[], str],
        log_name: Callable[[], str],
        use: UniverseUse[LayoutT],
        group: "_Group[LayoutT]",
        part: SenderPart,
        open_sender: OpenSender[LayoutT],
        waits: WaitsForChannels,
    ) -> None:
        # The device's name now, for people and for the log: it can be renamed while its
        # output is open.
        self.name = name
        self.log_name = log_name
        self.open_sender = open_sender
        self.waits = waits
        self.use = use
        self._shared = shared
        # Held while the part is filled, so that the device can move to another group
        # between two frames.
        self._filling = threading.Lock()
        self._group = group
        self._part = part
        # Not a copy: the device may draw the next one into it already.
        self._last_frame: NDArray[np.generic] | None = None
        # In how many rounds in a row it brought a frame. The group's lock guards it.
        self.rounds = 0

    @property
    def destination(self) -> Hashable:
        return self._group.destination

    @property
    def keeps_up(self) -> bool:
        return self.rounds >= KEEPS_UP_AFTER_ROUNDS

    def send(self, frame: NDArray[np.generic]) -> None:
        """Fill in the device's channels, and send the picture if it is complete.
        Raises the OSError with which the group's last send failed, whichever device
        that was for."""
        # A render already in flight may have the previous pixel count.
        if frame.size != self.use.frame_size:
            _LOGGER.warning("Dropping stale frame for %s", self.log_name())
            raise FrameDropped(f"rendered for {frame.size} channels")
        with self._filling:
            self._last_frame = frame
            self._group.bring(self, self._part, frame)

    async def leave(self, *, gives_up: bool = False) -> None:
        """Clear the device's channels, and close the sender after the last device.
        gives_up: every send has failed for long, so the others need a new sender too.
        Loop only."""
        await self._shared._leave(self, self._group, self._part, gives_up=gives_up)

    def close(self) -> None:
        """leave, without waiting for it."""
        start_on_loop(self._shared.loop, self.leave())

    def _move_to(self, group: "_Group[LayoutT]") -> None:
        """Go on in another group, with the last colors."""
        with self._filling:
            part = group.sender.add(self.use)
            if self._last_frame is not None:
                part.fill(self._last_frame)
            self._part = part
            self._group = group
            group.add(self)


class _Group(Generic[LayoutT]):
    """The devices that share a sender, and when it sends."""

    def __init__(self, destination: Hashable, sender: SenderOfMany[LayoutT]) -> None:
        self.destination = destination
        self.sender = sender
        # A new tuple with each change. Changed on the loop, under the lock.
        self.members: tuple[SharedOutput[LayoutT], ...] = ()
        # Whether the sender was given up. All its devices open a new one.
        self.is_broken = False
        # A leaf: held for the round only, not while anything is filled in or sent.
        self._lock = threading.Lock()
        # Who has brought a frame since the last picture, how many of those that keep up
        # have not, and when the first one came.
        self._brought: set[SharedOutput[LayoutT]] = set()
        self._awaited = 0
        self._round_began = 0.0
        # What the last send raised.
        self._error: OSError | None = None
        self._watch: asyncio.Task[None] | None = None

    def add(self, member: SharedOutput[LayoutT]) -> None:
        with self._lock:
            member.rounds = 0
            self.members = (*self.members, member)

    def drop(self, member: SharedOutput[LayoutT]) -> bool:
        """Take a device off. Returns whether another one's frame still waits."""
        with self._lock:
            self.members = tuple(other for other in self.members if other is not member)
            self._brought.discard(member)
            waits = bool(self._brought)
            self._begin_round()
            return waits

    # On the drawing threads.

    def bring(
        self,
        member: SharedOutput[LayoutT],
        part: SenderPart,
        frame: NDArray[np.generic],
    ) -> None:
        """Fill in member's frame. The picture goes out once each light that keeps up has
        brought one, and at the latest when a light brings its second: the first one
        goes out before that. If another thread brings a newer frame of another light
        just then, the picture has that one instead."""
        if self.is_broken:
            raise OutputLost("another device gave the shared sender up")
        if len(self.members) == 1:
            part.fill(frame)
            self.send()
        else:
            with self._lock:
                is_second = member in self._brought
                if is_second:
                    self._end_round()
            if is_second:
                self.send()
            part.fill(frame)
            if self._is_complete_with(member):
                self.send()
        error = self._error
        if error is not None:
            raise type(error)(*error.args) from error

    def _is_complete_with(self, member: SharedOutput[LayoutT]) -> bool:
        with self._lock:
            if not self._brought:
                self._round_began = time.monotonic()
            self._brought.add(member)
            if not member.keeps_up:
                return False
            self._awaited -= 1
            if self._awaited > 0:
                return False
            self._end_round()
            return True

    def _end_round(self) -> None:
        """The caller holds the lock."""
        for member in self.members:
            member.rounds = member.rounds + 1 if member in self._brought else 0
        self._begin_round()

    def _begin_round(self) -> None:
        """The caller holds the lock."""
        self._brought.clear()
        self._awaited = sum(member.keeps_up for member in self.members)

    def send(self) -> None:
        """Send what is filled in. What that raises, each device raises with its next
        frame."""
        try:
            self.sender.send()
        except OSError as error:
            self._error = error
        else:
            self._error = None

    # On the loop.

    def watch_as_needed(
        self, loop: asyncio.AbstractEventLoop, run_blocking: RunBlocking
    ) -> None:
        """Look for a frame that waits, while there are two devices or more."""
        if len(self.members) < 2:
            if self._watch is not None:
                self._watch.cancel()
        elif self._watch is None or self._watch.cancelling() or self._watch.done():
            self._watch = loop.create_task(self._keep_watch(run_blocking))

    async def _keep_watch(self, run_blocking: RunBlocking) -> None:
        while True:
            await asyncio.sleep(SENT_AFTER_S)
            if self._brought:
                await run_blocking(self._send_what_waits)

    def _send_what_waits(self) -> None:
        with self._lock:
            waited = time.monotonic() - self._round_began
            if not self._brought or waited < SENT_AFTER_S:
                return
            self._end_round()
        self.send()

    async def close(self, *, blackout: bool) -> None:
        """End the sender, once nothing of it runs in the executor any more."""
        try:
            if self._watch is not None:
                self._watch.cancel()
                await wait_despite_cancel(self._watch)
            await self.sender.stop()
        finally:
            self.sender.close(blackout)


def _that_meet(
    outputs: Sequence[SharedOutput[LayoutT]],
) -> list[list[SharedOutput[LayoutT]]]:
    """The outputs in clusters: those that share a universe, also through others."""
    clusters: list[list[SharedOutput[LayoutT]]] = []
    for output in outputs:
        joined: list[SharedOutput[LayoutT]] = []
        apart: list[list[SharedOutput[LayoutT]]] = []
        for cluster in clusters:
            if any(have_a_universe_in_common(output.use, one.use) for one in cluster):
                joined += cluster
            else:
                apart.append(cluster)
        clusters = [*apart, [*joined, output]]
    return clusters


class SharedUniverses(Generic[LayoutT]):
    """The senders of all Art-Net devices, or of all sACN devices. Loop only."""

    def __init__(
        self, loop: asyncio.AbstractEventLoop, run_blocking: RunBlocking
    ) -> None:
        self.loop = loop
        self._run_blocking = run_blocking
        self._groups: list[_Group[LayoutT]] = []
        self._waiting: WeakSet[WaitsForChannels] = WeakSet()
        # The outputs that have left, and may come back, by their device.
        self._just_left: dict[WaitsForChannels, SharedOutput[LayoutT]] = {}
        # When a new sender that could not be opened is tried again.
        self._try_again: asyncio.TimerHandle | None = None

    def join(
        self,
        destination: Hashable,
        use: UniverseUse[LayoutT],
        name: Callable[[], str],
        log_name: Callable[[], str],
        open_sender: OpenSender[LayoutT],
        waits: WaitsForChannels,
    ) -> SharedOutput[LayoutT]:
        """An output for the device called name, beside the others that it meets at
        destination. open_sender is for one that meets none, or none whose sender
        suits it.

        Raises OutputNotReady if another device has its channels, or left them less than
        LEFT_FOR_GOOD_AFTER_S ago. waits is told to try again once one has left for
        good."""
        met = self._groups_met(destination, use)
        members = [member for group in met for member in group.members]
        may_come_back = [
            left
            for device, left in self._just_left.items()
            if device is not waits and left.destination == destination
        ]
        for other in (*members, *may_come_back):
            told = why_not_beside(use, other.use, other.name())
            if told is not None:
                self._waiting.add(waits)
                raise OutputNotReady(str(told), told=told)
        everybody = [use, *(member.use for member in members)]
        suitable = [group for group in met if group.sender.suits(everybody)]
        if suitable:
            group = max(suitable, key=lambda one: len(one.members))
            part = group.sender.add(use)
        else:
            group = _Group(destination, open_sender(everybody))
            try:
                part = group.sender.add(use)
            except BaseException:
                start_on_loop(self.loop, group.close(blackout=False))
                raise
            self._groups.append(group)
        for met_too in met:
            if met_too is not group:
                self._merge(met_too, group)
        output = SharedOutput(
            self, name, log_name, use, group, part, open_sender, waits
        )
        group.add(output)
        self._just_left.pop(waits, None)
        group.watch_as_needed(self.loop, self._run_blocking)
        return output

    def _groups_met(
        self, destination: Hashable, *uses: UniverseUse[LayoutT]
    ) -> list[_Group[LayoutT]]:
        return [
            group
            for group in self._groups
            if group.destination == destination
            and any(
                have_a_universe_in_common(use, member.use)
                for use in uses
                for member in group.members
            )
        ]

    def _give_senders_that_suit(self) -> None:
        """Give the devices of a group a new sender if theirs doesn't suit them any more.
        Those that no longer meet, as one between them has left, get one each."""
        failed = False
        for group in list(self._groups):
            may_come_back = [
                left for left in self._just_left.values() if left._group is group
            ]
            clusters = [
                cluster
                for cluster in _that_meet([*group.members, *may_come_back])
                if any(one in group.members for one in cluster)
            ]
            if len(clusters) == 1 and group.sender.suits(
                [one.use for one in clusters[0]]
            ):
                continue
            try:
                self._change_sender(group, clusters)
            except OSError as error:
                _LOGGER.debug("Keeping the old sender for now: %s", error)
                failed = True
        if self._try_again is not None:
            self._try_again.cancel()
            self._try_again = None
        if failed:
            self._try_again = self.loop.call_later(
                LEFT_FOR_GOOD_AFTER_S, self._give_senders_that_suit
            )

    def _change_sender(
        self,
        group: _Group[LayoutT],
        clusters: Sequence[Sequence[SharedOutput[LayoutT]]],
    ) -> None:
        """Move each cluster of a group's devices to a new sender that suits it. Raises
        OSError if one can't be opened, and then nothing changes."""
        moves: list[tuple[list[SharedOutput[LayoutT]], _Group[LayoutT]]] = []
        try:
            for cluster in clusters:
                members = [one for one in cluster if one in group.members]
                sender = members[0].open_sender([one.use for one in cluster])
                moves.append((members, _Group(group.destination, sender)))
        except OSError:
            for _, opened in moves:
                start_on_loop(self.loop, opened.close(blackout=False))
            raise
        for members, renewed in moves:
            self._groups.append(renewed)
            self._move(members, renewed)
            renewed.watch_as_needed(self.loop, self._run_blocking)
        self._retire(group)

    def _merge(self, group: _Group[LayoutT], into: _Group[LayoutT]) -> None:
        self._move(group.members, into)
        self._retire(group)

    def _move(
        self, members: Sequence[SharedOutput[LayoutT]], into: _Group[LayoutT]
    ) -> None:
        """Move devices to a group. Their lights stay lit: its sender shows their last
        colors before the old one ends."""
        for member in members:
            member._move_to(into)
        into.send()

    def _retire(self, group: _Group[LayoutT]) -> None:
        """End the sender of a group whose devices have all moved."""
        self._groups.remove(group)
        uses = [member.use for member in group.members]
        start_on_loop(self.loop, self._end(group, uses, blackout=False))

    async def _end(
        self,
        group: _Group[LayoutT],
        uses: Sequence[UniverseUse[LayoutT]],
        *,
        blackout: bool,
    ) -> None:
        """End the sender of a group whose devices, with these uses, have left. The last
        that it sends can be a blackout, or an old picture that was under way. So those
        that share a universe with them now, through another sender, are shown again."""
        await group.close(blackout=blackout)
        for met in self._groups_met(group.destination, *uses):
            met.send()

    async def _leave(
        self,
        output: SharedOutput[LayoutT],
        group: _Group[LayoutT],
        part: SenderPart,
        *,
        gives_up: bool,
    ) -> None:
        self._just_left[output.waits] = output
        a_frame_waits = group.drop(output)
        group.watch_as_needed(self.loop, self._run_blocking)
        try:
            if not group.members:
                if not group.is_broken:
                    self._groups.remove(group)
                # The universes of a broken sender may have a new one by now.
                await self._end(group, [output.use], blackout=not group.is_broken)
            elif group.is_broken:
                pass  # the others leave too, with their next frame
            elif gives_up:
                group.is_broken = True
                self._groups.remove(group)
                # Others may draw nothing, and so stay with the sender. Without this, it
                # would repeat its last picture beside that of the new one.
                await group.sender.stop()
            else:
                part.remove()
                if a_frame_waits:
                    group.send()
        finally:
            self.loop.call_later(LEFT_FOR_GOOD_AFTER_S, self._settle, output)

    def _settle(self, output: SharedOutput[LayoutT]) -> None:
        """output left a while ago, and its device is back or stays away: see whether
        the senders still suit those that stay, and tell those that wait for channels.
        """
        if self._just_left.get(output.waits) is output:
            del self._just_left[output.waits]
        self._give_senders_that_suit()
        waiting, self._waiting = self._waiting, WeakSet()
        for each in waiting:
            each.retry_now()
