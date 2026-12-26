"""On 64-bit Windows, LedFx loads its own PortAudio, which hears what plays there.

The real sounddevice looks for its library here as on Windows, on any system. None
is loaded."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import loopback

LEDFX = Path(loopback.__file__).parent.parent
OWN = LEDFX / "loopback" / "portaudio-binaries" / "libportaudio64bit.dll"

LOOK_FOR_PORTAUDIO = """
import ctypes.util
import platform
import sys
import sysconfig
from types import SimpleNamespace

windows, bits = sys.argv[1:]


def show(library):
    print(library)
    raise SystemExit


sysconfig.get_platform = lambda: windows
platform.system = lambda: "Windows"
platform.architecture = lambda: (bits, "WindowsPE")
ctypes.util.find_library = lambda name: None
sys.modules["_sounddevice"] = SimpleNamespace(ffi=SimpleNamespace(dlopen=show))

from loopback import use_own_portaudio

use_own_portaudio()
import sounddevice
"""


@pytest.fixture
def brought(tmp_path: Path) -> Path:
    """Where sounddevice has the libraries that it brings."""
    package = tmp_path / "_sounddevice_data"
    package.mkdir()
    (package / "__init__.py").touch()
    return package / "portaudio-binaries"


def loaded_library(
    brought: Path,
    ledfx: Path = LEDFX,
    windows: str = "win-amd64",
    bits: str = "64bit",
    **variables: str,
) -> Path:
    """The library that sounddevice loads for the LedFx in this folder."""
    env = {
        name: value for name, value in os.environ.items() if name != "SD_ENABLE_ASIO"
    }
    looked = subprocess.run(
        [sys.executable, "-c", LOOK_FOR_PORTAUDIO, windows, bits],
        cwd=ledfx,
        env=env | {"PYTHONPATH": str(brought.parent.parent)} | variables,
        capture_output=True,
        check=True,
        text=True,
        timeout=60,
    )
    return Path(looked.stdout.strip())


def test_sounddevice_loads_the_library_of_ledfx(brought: Path) -> None:
    assert OWN.is_file()
    assert loaded_library(brought) == OWN


@pytest.mark.parametrize(
    ("windows", "bits", "name"),
    [
        ("win32", "32bit", "libportaudio32bit.dll"),
        ("win-arm64", "64bit", "libportaudioarm64.dll"),
    ],
)
def test_other_processors_have_the_one_of_sounddevice(
    brought: Path, windows: str, bits: str, name: str
) -> None:
    assert loaded_library(brought, windows=windows, bits=bits) == brought / name


def test_who_asks_sounddevice_for_asio_gets_it(brought: Path) -> None:
    library = loaded_library(brought, SD_ENABLE_ASIO="1")
    assert library == brought / "libportaudio64bit-asio.dll"


def test_the_windows_app_keeps_the_one_in_its_place(
    brought: Path, tmp_path: Path
) -> None:
    """Its build puts LedFx's there, and has none in loopback."""
    app = tmp_path / "app"
    (app / "loopback").mkdir(parents=True)
    shutil.copy(loopback.__file__, app / "loopback")
    assert loaded_library(brought, ledfx=app) == brought / OWN.name
