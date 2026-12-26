"""The lifx-async library is loaded only when a LIFX light is used:
starting LedFx, knowing the "lifx" type and showing its settings do
not load it."""

import subprocess
import sys
from pathlib import Path

from ledfx.lifx_library import load_lifx

# What LedFx loads at the start: the core, and every module of the
# packages the registries import (ledfx.smoke_test.PLUGIN_PACKAGES),
# the v2 discovery routes among them through the core.
STARTUP = """
import importlib
import pkgutil
import sys

import ledfx.core

for package in ("ledfx.api", "ledfx.devices", "ledfx.effects", "ledfx.integrations"):
    root = importlib.import_module(package)
    for module in pkgutil.iter_modules(root.__path__, package + "."):
        try:
            importlib.import_module(module.name)
        except ModuleNotFoundError:
            pass  # as the registry loader does: a part LedFx does without

assert "lifx" not in sys.modules, "starting LedFx loaded lifx-async"

# The type and its settings are known without the library.
from ledfx.devices.lifx import LifxDevice

assert LifxDevice.NAME == "LIFX"
assert "ip_address" in LifxDevice.Config.model_fields
assert "lifx" not in sys.modules
print("not loaded")
"""


def test_starting_ledfx_does_not_load_the_lifx_library() -> None:
    """In a process of its own: this one has the library loaded already,
    as the other LIFX tests use it."""
    ended = subprocess.run(
        [sys.executable, "-c", STARTUP],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=25,
        check=False,
    )
    assert (ended.returncode, ended.stdout.strip()) == (0, "not loaded"), ended.stderr


async def test_using_a_lifx_light_loads_the_library() -> None:
    library = await load_lifx()
    assert library.device_class("MatrixLight") is library.MatrixLight
    assert issubclass(library.LifxTimeoutError, library.LifxError)
    assert "lifx" in sys.modules
