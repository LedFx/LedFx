"""How LedFx was installed, which decides how it gets a new version."""

import os
import sys
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from typing import Literal

from ledfx.utils import currently_frozen

InstallationKind = Literal[
    "windows_setup",
    "windows_zip",
    "mac_app",
    "docker",
    "home_assistant",
    "uv_tool",
    "python_package",
    "source",
]

# Home Assistant's Supervisor gives each of its apps one or both of these.
_OF_HOME_ASSISTANT = ("SUPERVISOR_SOCKET", "SUPERVISOR_TOKEN")


def is_home_assistant_app() -> bool:
    """Whether Home Assistant runs this LedFx as one of its apps, and updates it."""
    return any(name in os.environ for name in _OF_HOME_ASSISTANT)


def installation_kind() -> InstallationKind:
    """Which kind of installation this LedFx is. Reads some files: not on the loop."""
    # First, as an app of Home Assistant can be made from LedFx's own image.
    if is_home_assistant_app():
        return "home_assistant"
    # ledfx_docker/Dockerfile sets it. That LedFx is in a container doesn't tell:
    # it can be there as a Python package too.
    if os.getenv("LEDFX_INSTALLATION") == "docker":
        return "docker"
    if currently_frozen():
        return _kind_of_app(Path(sys.executable))
    return _kind_of_package()


def _kind_of_app(executable: Path) -> InstallationKind:
    if sys.platform == "darwin":
        return "mac_app"
    if sys.platform == "win32":
        return "windows_setup" if _put_there_by_velopack(executable) else "windows_zip"
    return "source"  # we make no app for Linux: somebody built it


def _put_there_by_velopack(executable: Path) -> bool:
    """Whether the setup installed this app: it has Velopack inside. Velopack
    itself goes by the same files (its locator.rs)."""
    program = executable.parent
    installed = program.parent
    return (
        (program / "sq.version").is_file()
        and (installed / "Update.exe").is_file()
        and not (installed / ".portable").exists()
    )


def _kind_of_package() -> InstallationKind:
    running = Path(__file__).resolve().parent
    try:
        installed = Path(str(distribution("ledfx").locate_file("ledfx"))).resolve()
    except PackageNotFoundError:
        return "source"
    # An editable installation, as uv sync makes it, has no copy of the code.
    if installed != running:
        return "source"
    # uv keeps its notes about a tool there. uvx has none, and neither has uv pip.
    if (Path(sys.prefix) / "uv-receipt.toml").is_file():
        return "uv_tool"
    return "python_package"
