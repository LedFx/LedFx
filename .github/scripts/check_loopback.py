"""Record what plays on this computer with a PortAudio library, on Windows.

LedFx listens to what the computer plays through WASAPI loopback devices, which
a common PortAudio doesn't have. This plays a tone on the default output, and
fails unless the library records the same tone from that output's loopback.

    uv run --no-project --with sounddevice --with numpy check_loopback.py LIBRARY

Without LIBRARY, and with the Python of an installed LedFx, it takes the library
that this LedFx loads.
"""

import importlib
import os
import shutil
import sys
import tempfile
import time

import numpy as np

TONE = 1000  # Hz
SECONDS = 2
HOST_APIS = {"MME", "Windows DirectSound", "Windows WASAPI", "Windows WDM-KS"}


def use_library(library: str, directory: str) -> None:
    """Make sounddevice load this library: it looks in its data package."""
    binaries = os.path.join(directory, "_sounddevice_data", "portaudio-binaries")
    os.makedirs(binaries)
    shutil.copy(library, os.path.join(binaries, "libportaudio64bit.dll"))
    with open(os.path.join(directory, "_sounddevice_data", "__init__.py"), "w"):
        pass
    sys.path.insert(0, directory)


def loudest_frequency(sound: np.ndarray, rate: int) -> float:
    return float(np.argmax(np.abs(np.fft.rfft(sound))) * rate / len(sound))


def check() -> str | None:
    """Return what is wrong, or None."""
    import sounddevice as sd

    print(sd.get_portaudio_version()[1])
    print(sd.query_devices())
    apis = {api["name"] for api in sd.query_hostapis()}
    if apis != HOST_APIS:
        return f"Host APIs: {sorted(apis)}, not {sorted(HOST_APIS)}"
    wasapi = next(a for a in sd.query_hostapis() if a["name"] == "Windows WASAPI")
    output = sd.query_devices(wasapi["default_output_device"])
    loopbacks = [
        device
        for device in sd.query_devices()
        if device["name"] == f"{output['name']} [Loopback]"
    ]
    if len(loopbacks) != 1:
        return f"{len(loopbacks)} loopback devices for {output['name']}, not 1"
    loopback = loopbacks[0]
    rate = int(output["default_samplerate"])
    recorded: list[np.ndarray] = []
    played = 0

    def play(out: np.ndarray, frames: int, _time: object, _status: object) -> None:
        nonlocal played
        times = (played + np.arange(frames)) / rate
        out[:] = 0.5 * np.sin(2 * np.pi * TONE * times)[:, None]
        played += frames

    def record(data: np.ndarray, _frames: int, _time: object, _status: object) -> None:
        recorded.append(data.copy())

    with (
        sd.OutputStream(
            rate,
            device=output["index"],
            channels=output["max_output_channels"],
            callback=play,
        ),
        sd.InputStream(
            rate,
            device=loopback["index"],
            channels=loopback["max_input_channels"],
            callback=record,
        ),
    ):
        time.sleep(SECONDS)

    if not recorded:
        return "The loopback device recorded nothing"
    sound = np.concatenate(recorded)[:, 0]
    level = float(np.sqrt(np.mean(sound**2)))
    frequency = loudest_frequency(sound, rate)
    print(
        f"{len(sound) / rate:.2f} s, level {level:.3f}, loudest at {frequency:.0f} Hz"
    )
    if level < 0.01 or abs(frequency - TONE) > 5:
        return f"Recorded something else than the tone of {TONE} Hz"
    return None


def main() -> int:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        if sys.argv[1:]:
            use_library(sys.argv[1], directory)
        else:
            importlib.import_module("ledfx.effects.audio")
        fault = check()
    if fault:
        print(f"::error::{fault}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
