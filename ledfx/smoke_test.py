"""What --ci-smoke-test checks beyond the start: that no part of LedFx is missing.

LedFx starts without a module that it can't import, and only the log says so. In a
package, an image and above all a frozen app that is a fault in the build."""

import asyncio
import importlib
import logging
import pkgutil
import platform
import sys
from collections.abc import Iterator
from pathlib import Path

import aubio

from ledfx.effects.audio import SENDSPIN_ONLY
from ledfx.effects.live_beat import read_weights
from ledfx.licenses import licenses
from ledfx.utils import currently_frozen

_LOGGER = logging.getLogger(__name__)

# LedFx imports every module in these, and goes on without those that fail.
PLUGIN_PACKAGES = ("ledfx.api", "ledfx.devices", "ledfx.effects", "ledfx.integrations")
# Seconds that Windows has to name its media players.
MEDIA_PLAYERS_TIMEOUT_S = 20.0
# What a Raspberry Pi may call itself: pyproject.toml has rpi-ws281x only for these.
RASPBERRY_PI_MACHINES = ("aarch64", "armv8l", "armv7l", "armv6l")


def _optional_modules() -> Iterator[str]:
    # Loaded only when a LIFX light is used, so no plugin module
    # imports it at the start any more.
    yield "lifx"
    yield "psutil"
    yield "soundfile"
    if not SENDSPIN_ONLY:
        yield "sounddevice"
    if sys.version_info >= (3, 12):
        yield "ledfx.sendspin.stream"
    if sys.platform == "linux":
        yield "dbus_fast.aio"
        if platform.machine() in RASPBERRY_PI_MACHINES:
            yield "rpi_ws281x"
    if sys.platform == "win32":
        # Checks updates, and only the installed LedFx for Windows gets any.
        yield "cryptography.hazmat.primitives.asymmetric.mldsa"
        yield "winrt.windows.media.control"
        yield "winrt.windows.storage.streams"
        if currently_frozen():
            yield "velopack"


def _plugin_modules() -> Iterator[str]:
    for package in PLUGIN_PACKAGES:
        path = importlib.import_module(package).__path__
        for module in pkgutil.iter_modules(path, package + "."):
            yield module.name


def check_modules() -> None:
    """Raise when a module can't be imported that LedFx would do without."""
    missing = []
    for name in (*_optional_modules(), *_plugin_modules()):
        try:
            importlib.import_module(name)
        except (ImportError, OSError) as error:  # OSError: a library didn't load
            missing.append(f"{name}: {error}")
        except Exception as error:  # noqa: BLE001
            # It is there. sounddevice starts PortAudio when it is imported, which
            # fails on a computer without sound.
            _LOGGER.info("%s doesn't work here: %s", name, error)
    if missing:
        raise RuntimeError("This LedFx is incomplete. " + "; ".join(missing))


def check_license() -> None:
    """Raise when an app lacks LedFx's license where people look for it: beside
    LedFx.exe, and on a Mac among the app's resources."""
    if not currently_frozen():
        return
    folder = Path(sys.executable).parent
    if sys.platform == "darwin":
        folder = folder.parent / "Resources"
    if not (folder / "LICENSE.txt").is_file():
        raise RuntimeError(f"This LedFx has no LICENSE.txt in {folder}")


def check_support_package() -> None:
    """Raise when an app doesn't know its own modules: the log in a support package
    would only have [...] then."""
    from ledfx.support_package.shipped import is_shipped  # it imports most of LedFx

    if not currently_frozen():
        return  # somebody can work on an effect of their own
    foreign = [
        name for name in ("ledfx.core", *_plugin_modules()) if not is_shipped(name)
    ]
    if foreign:
        raise RuntimeError(f"This LedFx takes its own modules for others: {foreign}")


def check_licenses() -> None:
    """Raise when LedFx can't show the licenses of the work of others in it."""
    texts = {each.name: each.text for each in licenses().values()}
    without = [name for name, text in texts.items() if not text]
    if without or "aiohttp" not in texts:
        raise RuntimeError(f"Of {len(texts)} licenses, these have no text: {without}")


def check_live_beat() -> None:
    """Raise when the weights of the live beat network aren't there, or aubio-ledfx
    doesn't take them. LedFx would go on without them."""
    aubio.livebeat(read_weights(), 500, 30000)


async def check_windows_media() -> None:
    """Ask Windows for its media players, as Now Playing does. winrt's compiled
    code imports winrt.windows.foundation only then. Raises TimeoutError when
    Windows doesn't answer in time."""
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as MediaManager,
    )

    def changed(*_: object) -> None: ...

    async with asyncio.timeout(MEDIA_PLAYERS_TIMEOUT_S):
        manager = await MediaManager.request_async()
    token = manager.add_current_session_changed(changed)
    manager.remove_current_session_changed(token)
