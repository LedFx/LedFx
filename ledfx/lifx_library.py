"""The lifx-async library, loaded only when a LIFX light is first used.

LedFx knows the "lifx" device type, its settings and how to look for one
without the library: it takes several megabytes, and most LedFx have no
LIFX light. Searching for one, adding one or opening one loads it, off
the event loop the first time, so lights that are already running do not
wait for it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lifx import (
        HSBK,
        CeilingLight,
        HevLight,
        InfraredLight,
        LifxError,
        Light,
        MatrixLight,
        MirrorLight,
        MultiZoneLight,
    )
    from lifx import Device as LifxApiDevice
    from lifx.animation import FrameBuffer
    from lifx.devices.base import DeviceState
    from lifx.exceptions import (
        LifxConnectionError,
        LifxNetworkError,
        LifxTimeoutError,
    )


@dataclass(frozen=True)
class LifxLibrary:
    """The parts of lifx-async that LedFx uses, once it is loaded."""

    Light: type[Light]
    HevLight: type[HevLight]
    InfraredLight: type[InfraredLight]
    MultiZoneLight: type[MultiZoneLight]
    MatrixLight: type[MatrixLight]
    CeilingLight: type[CeilingLight]
    MirrorLight: type[MirrorLight]
    HSBK: type[HSBK]
    FrameBuffer: type[FrameBuffer]
    LifxError: type[LifxError]
    LifxTimeoutError: type[LifxTimeoutError]
    LifxConnectionError: type[LifxConnectionError]
    LifxNetworkError: type[LifxNetworkError]
    find_by_ip: Callable[..., Awaitable[LifxApiDevice[DeviceState] | None]]

    def device_class(self, name: str) -> type[Light]:
        """The class a light is driven as, by the name it was found as."""
        return {
            "Light": self.Light,
            "HevLight": self.HevLight,
            "InfraredLight": self.InfraredLight,
            "MultiZoneLight": self.MultiZoneLight,
            "MatrixLight": self.MatrixLight,
            "CeilingLight": self.CeilingLight,
            "MirrorLight": self.MirrorLight,
        }[name]


_loaded: LifxLibrary | None = None


def _load() -> LifxLibrary:
    """Import lifx-async and gather what LedFx uses. Blocking the first
    time: call it through load_lifx, off the loop, unless a light is
    already in use and the library is loaded with it."""
    global _loaded
    if _loaded is None:
        from lifx import (
            HSBK,
            CeilingLight,
            HevLight,
            InfraredLight,
            LifxError,
            Light,
            MatrixLight,
            MirrorLight,
            MultiZoneLight,
            find_by_ip,
        )
        from lifx.animation import FrameBuffer
        from lifx.exceptions import (
            LifxConnectionError,
            LifxNetworkError,
            LifxTimeoutError,
        )

        _loaded = LifxLibrary(
            Light=Light,
            HevLight=HevLight,
            InfraredLight=InfraredLight,
            MultiZoneLight=MultiZoneLight,
            MatrixLight=MatrixLight,
            CeilingLight=CeilingLight,
            MirrorLight=MirrorLight,
            HSBK=HSBK,
            FrameBuffer=FrameBuffer,
            LifxError=LifxError,
            LifxTimeoutError=LifxTimeoutError,
            LifxConnectionError=LifxConnectionError,
            LifxNetworkError=LifxNetworkError,
            find_by_ip=find_by_ip,
        )
    return _loaded


async def load_lifx() -> LifxLibrary:
    """The library, importing it off the event loop the first time."""
    if _loaded is not None:
        return _loaded
    # Always off the loop while unloaded: "lifx" in sys.modules does
    # not mean its import finished, and waiting on that import lock
    # here would stall the lights that are already running.
    return await asyncio.to_thread(_load)


def loaded_lifx() -> LifxLibrary:
    """The library, for code that only runs while a light is in use, so
    it is loaded already. Loads it here if it somehow is not."""
    return _load()
