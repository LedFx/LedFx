"""The lifx-async library, loaded only when a LIFX light is first used.

It takes several megabytes, and most LedFx have no LIFX light: starting
LedFx, knowing the "lifx" type and searching the network do not load it.
Asking a light that answered who it is, adding one or opening one does,
off the event loop the first time, so lights that are already running
do not wait for it. Once load_lifx has returned, a plain ``import lifx``
in the function that uses it costs nothing.
"""

import asyncio
import importlib

_loaded = False


def lifx_is_loaded() -> bool:
    """Whether load_lifx has finished. While it is still loading in
    its thread, "lifx" is already in sys.modules, and importing it
    here would wait on that import lock, so ask this instead."""
    return _loaded


def _load() -> None:
    global _loaded
    if not _loaded:
        for name in ("lifx", "lifx.animation", "lifx.exceptions", "lifx.protocol"):
            importlib.import_module(name)
        _loaded = True


async def load_lifx() -> None:
    """Load lifx-async, off the event loop the first time. While it is
    loading, "lifx" in sys.modules does not mean the import finished,
    and waiting on that import lock here would stall the lights that
    are already running, so unloaded always goes through the thread."""
    if not _loaded:
        await asyncio.to_thread(_load)
