"""LedFx's PortAudio for Windows, which hears what the computer plays."""

import os
import sys
import sysconfig
from pathlib import Path


def use_own_portaudio() -> None:
    """Have sounddevice load the PortAudio beside this file, not the one it brings.

    sounddevice loads it when it is imported, so call this before. It is for 64-bit
    Windows on Intel and AMD. The Windows app has it in place of sounddevice's, and
    not here.
    """
    library = Path(__file__).parent / "portaudio-binaries" / "libportaudio64bit.dll"
    if (
        sysconfig.get_platform() == "win-amd64"
        # sounddevice then looks for its library with ASIO, which isn't here.
        and "SD_ENABLE_ASIO" not in os.environ
        and library.is_file()
    ):
        # The package in whose folder sounddevice looks for portaudio-binaries.
        sys.modules["_sounddevice_data"] = sys.modules[__name__]
