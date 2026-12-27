"""The lifx-async library is loaded only when a LIFX light is used:
starting LedFx, knowing the "lifx" type, showing its settings and
searching the network do not load it."""

import subprocess
import sys
from pathlib import Path

from ledfx.lifx_library import lifx_is_loaded, load_lifx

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

# Searching the network asks without the library too: only a light
# that answers loads it.
from ledfx.lifx_discovery import (
    _get_service_message,
    _network_errors,
    _serial_that_answered,
)
from ledfx.errors import Unavailable
from ledfx.lifx_library import lifx_is_loaded

assert lifx_is_loaded() is False
assert len(_get_service_message(2)) == 36
assert _serial_that_answered(bytes(36)) is None
assert "lifx" not in sys.modules

# While the library is still loading in its thread, "lifx" is already
# in sys.modules but lifx_is_loaded() is not yet true, and asking what
# a search raises must not import it and wait on that import lock.
import types

sys.modules["lifx"] = types.ModuleType("lifx")
assert lifx_is_loaded() is False
assert _network_errors() == (OSError, Unavailable)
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
    await load_lifx()
    import lifx

    assert lifx_is_loaded() is True

    assert lifx.MatrixLight is not None
    assert issubclass(lifx.LifxTimeoutError, lifx.LifxError)
    assert "lifx" in sys.modules


def test_the_search_question_is_what_lifx_async_would_send() -> None:
    """The broadcast search builds its 36 bytes itself, without the
    library, and reads only the header of an answer. Both are held to
    lifx-async's own create_message and parse_message here, where the
    library is loaded, so they stay right."""
    from lifx.network import create_message, parse_message
    from lifx.protocol import packets
    from lifx.protocol.protocol_types import DeviceService

    from ledfx.lifx_discovery import _get_service_message, _serial_that_answered

    for source in (2, 0xFFFFFFFF):
        assert _get_service_message(source) == create_message(
            packets.Device.GetService(),
            source=source,
            target=bytes(8),
            res_required=True,
        )

    answer = create_message(
        packets.Device.StateService(service=DeviceService.UDP, port=56700),
        source=2,
        target=bytes.fromhex("d073d5000001") + bytes(2),
    )
    header, _payload = parse_message(answer)
    assert _serial_that_answered(answer) == header.target[:6].hex()
    # Not LIFX answers: short, a size that is not the length, and a
    # protocol number that is not LIFX's.
    assert _serial_that_answered(answer[:35]) is None
    assert _serial_that_answered(answer + b"\x00") is None
    wrong_protocol = bytearray(answer)
    wrong_protocol[2] ^= 0x01
    assert _serial_that_answered(bytes(wrong_protocol)) is None
