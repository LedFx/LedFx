"""What devices and effects may use of the core: DeviceHost and EffectHost.

Every device and effect receives the whole core as ``ledfx`` and could reach
any manager. These Protocols name the narrow part a plugin legitimately
uses: the loop, the executor, the event bus, the preview sampler, the
config (read-only) and read-only lookups. They leave out ``config_store``
and every manager command: a plugin asks the owning manager, through an
event or a lookup, instead of changing another component's state.
``PreviewSampler`` already takes its host this way (``_PreviewHost`` in
ledfx/preview.py).

tests/test_plugin_host_boundary.py keeps plugins to these members: it
reads them from the Protocols and counts every use outside them.

The plugins' ``ledfx`` argument is not typed with these Protocols yet.
Typing it would make pyrefly reject code that still does what a host must
not allow, so it waits until these sites move to their owners:
- step 3 (#2198, devices report geometry): ``Device`` uses the result of
  ``virtuals.get`` without a None check (``update_config``,
  ``priority_virtual``, ``add_segments_batch``); ``Device.sub_v`` creates
  virtuals with ``virtuals.create`` and appends their entries to
  ``config.virtuals``; Twinkly Squares saves through ``config_store``;
- step 5 (#2200, one owner for the audio source):
  ``AudioReactiveEffect.activate`` assigns ``core.audio``.
The tests that set attributes through ``device._ledfx`` then build their
fake core before the device instead.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Iterator
from concurrent.futures import Executor
from typing import TYPE_CHECKING, Protocol

from ledfx.configuration.models import LedFxConfig
from ledfx.events import Events

if TYPE_CHECKING:
    from ledfx.devices import Device
    from ledfx.effects.audio import AudioAnalysisSource
    from ledfx.preview import PreviewSampler
    from ledfx.virtuals import Virtual


class VirtualLookup(Protocol):
    """The Virtuals manager's read-only lookups."""

    def get(self, virtual_id: str, /) -> Virtual | None:
        """The virtual with this id, or None. Safe from any thread."""
        ...

    def values(self) -> Iterable[Virtual]:
        """Every virtual. Loop only: the loop adds and removes them."""
        ...

    def __iter__(self) -> Iterator[str]:
        """Every virtual's id. Loop only, as values."""
        ...


class DeviceLookup(Protocol):
    """The Devices manager's read-only lookup."""

    def get(self, device_id: str, /) -> Device | None:
        """The device with this id, or None."""
        ...


class ColorLookup(Protocol):
    """The user colour collection's read-only lookup."""

    def get_all(
        self, merged: bool = False
    ) -> tuple[dict[str, str], dict[str, str]] | dict[str, str]:
        """The built-in and the user colours by name: one dict when merged,
        else the pair (built-in, user)."""
        ...


class DeviceHost(Protocol):
    """What a device may use of the core."""

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        """The event loop, to hand work to it from another thread."""
        ...

    @property
    def thread_executor(self) -> Executor:
        """The executor for blocking I/O: DNS, sockets, HTTP."""
        ...

    @property
    def events(self) -> Events:
        """The event bus, to fire device events. Safe from any thread."""
        ...

    @property
    def preview_sampler(self) -> PreviewSampler:
        """Takes the device's frames for the frontend preview."""
        ...

    @property
    def config(self) -> LedFxConfig:
        """The global settings, read-only (flush_on_deactivate and the like)."""
        ...

    @property
    def virtuals(self) -> VirtualLookup:
        """The virtuals, to find those the device feeds."""
        ...


class EffectHost(Protocol):
    """What an effect may use of the core."""

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        """The event loop, to hand work to it from the render thread."""
        ...

    @property
    def events(self) -> Events:
        """The event bus, to fire effect events. Safe from any thread."""
        ...

    @property
    def config(self) -> LedFxConfig:
        """The global settings, read-only (the audio and melbank sections)."""
        ...

    @property
    def config_dir(self) -> str:
        """The config directory, where cached images and GIFs are read from."""
        ...

    @property
    def audio(self) -> AudioAnalysisSource | None:
        """The audio source audio-reactive effects subscribe to, if any."""
        ...

    @property
    def virtuals(self) -> VirtualLookup:
        """The virtuals, to read another one's frame (Blender, Radial)."""
        ...

    @property
    def devices(self) -> DeviceLookup:
        """The devices, to read the one under the effect's virtual."""
        ...

    @property
    def colors(self) -> ColorLookup:
        """The colour collection, for effects that cycle through it."""
        ...
