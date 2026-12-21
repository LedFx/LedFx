"""Keeps the tests off the audio devices of this machine.

The tests show audio effects, and LedFx opens the default input for them: on a
developer's machine, a microphone. So a guarded process gets a stand-in for
sounddevice (fake_sounddevice.py), and may not start PortAudio, through which
the real one reaches every device. LedFx survives without PortAudio, so an
attempt to start it is also recorded, and tests/conftest.py fails the test that
was running.
"""

import os
import sys
from collections.abc import Sequence
from types import ModuleType

from tests.test_utilities import fake_sounddevice, refusals

# Set for a LedFx that must ask for the real sounddevice, and be refused.
WITHOUT_THE_FAKE = "LEDFX_TEST_WITHOUT_FAKE_AUDIO"
# What sounddevice loads PortAudio with.
_PORTAUDIO = "_sounddevice"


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


def install() -> None:
    """Guard this process from now on. It cannot be undone."""
    if "sounddevice" in sys.modules:
        raise RuntimeError("PortAudio had started before the guard was installed")
    sys.meta_path.insert(0, _RefusePortAudio)
    if WITHOUT_THE_FAKE not in os.environ:
        sys.modules["sounddevice"] = fake_sounddevice
