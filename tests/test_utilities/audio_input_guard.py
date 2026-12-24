"""Keeps the tests off the audio devices of this machine.

The tests show audio effects, and LedFx opens the default input for them: on a
developer's machine, a microphone. So a guarded process gets a stand-in for
sounddevice (fake_sounddevice.py), and may not start PortAudio, through which
the real one reaches every device. LedFx survives without PortAudio, so an
attempt to start it is also recorded, and tests/conftest.py fails the test that
was running. The same goes for a connection to this machine's PipeWire, which
LedFx watches for restarts. And on a Mac, LedFx adds no input that hears what the
Mac plays.
"""

import logging
import os
import sys
from collections.abc import Sequence
from types import ModuleType

import audio_hotplug

from tests.test_utilities import fake_sounddevice, refusals

# Set for a LedFx that must ask for the real sounddevice, and be refused.
WITHOUT_THE_FAKE = "LEDFX_TEST_WITHOUT_FAKE_AUDIO"
# What sounddevice loads PortAudio with.
_PORTAUDIO = "_sounddevice"
# Where LedFx looks for PipeWire in a guarded process: there is none.
NO_PIPEWIRE = os.path.join(os.sep, "nonexistent")


class StartsPortAudio(ImportError):
    """The guard refused to start PortAudio."""


class _RefusePortAudio:
    @staticmethod
    def find_spec(
        name: str, path: Sequence[str] | None, target: ModuleType | None = None
    ) -> None:
        if name == _PORTAUDIO:
            refusals.record("starting PortAudio")
            raise StartsPortAudio("tests may not use this machine's audio devices")


class ConnectsToPipeWire(PermissionError):
    """The guard refused a connection to PipeWire."""


def _refuse_pipewire(event: str, args: tuple[object, ...]) -> None:
    if event != "socket.connect":
        return
    _sock, address = args
    if isinstance(address, str) and os.path.basename(address).startswith("pipewire-"):
        refusals.record("connecting to PipeWire")
        raise ConnectsToPipeWire("tests may not use this machine's PipeWire")


def add_no_loopback(name: str, *, logger: logging.Logger | None = None) -> bool:
    """Stands in for audio_hotplug.add_loopback, and answers as on a system without."""
    return False


def install() -> None:
    """Guard this process from now on. It cannot be undone."""
    if "sounddevice" in sys.modules:
        raise RuntimeError("PortAudio had started before the guard was installed")
    sys.meta_path.insert(0, _RefusePortAudio)
    audio_hotplug.add_loopback = add_no_loopback
    os.environ["PIPEWIRE_RUNTIME_DIR"] = NO_PIPEWIRE
    os.environ.pop("PIPEWIRE_REMOTE", None)
    sys.addaudithook(_refuse_pipewire)
    if WITHOUT_THE_FAKE not in os.environ:
        sys.modules["sounddevice"] = fake_sounddevice
