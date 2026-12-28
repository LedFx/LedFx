"""What Windows shows about LedFx.exe and its setup: the Details
tab of a file's properties, the Task Manager and SmartScreen."""

import re
from typing import NamedTuple

from packaging.version import Version

PUBLISHER = "LedFx"
COPYRIGHT = "Copyright (C) LedFx Developers. Licensed under the GPL-3.0."


class WindowsVersion(NamedTuple):
    version: str  # LedFx's version
    number: tuple[int, int, int, int]  # Windows compares these four numbers
    shown: str  # the product version that people read
    label: str  # follows the name in the file's description

    @property
    def dotted(self) -> str:
        return ".".join(map(str, self.number))


def windows_version(version: str, commit: str | None, release: bool) -> WindowsVersion:
    """Return the version for a build of a commit.

    Every build that isn't a release says so, as anyone can download those of
    pull requests, and they are never signed.
    """
    major, minor, patch = (*Version(version).release, 0, 0)[:3]
    number = (major, minor, patch, 0)
    if release:
        return WindowsVersion(version, number, version, "")
    build = f"test build {commit[:9]}" if commit else "test build"
    return WindowsVersion(version, number, f"{version} ({build})", " (test build)")


def nsis_defines(version: WindowsVersion) -> str:
    """Return the same for the setup: ledfx.nsi includes this."""
    defines = {
        "PRODUCT_VERSION": version.version,
        "PRODUCT_PUBLISHER": PUBLISHER,
        "PRODUCT_COPYRIGHT": COPYRIGHT,
        "VERSION_NUMBER": version.dotted,
        "VERSION_SHOWN": version.shown,
        "VERSION_LABEL": version.label,
        # The docs called "stable" are those of the newest final version.
        "DOCS": "stable" if re.fullmatch(r"[0-9.]+", version.shown) else "latest",
    }
    return "".join(f'!define {name} "{value}"\n' for name, value in defines.items())
