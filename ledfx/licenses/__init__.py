"""The work of others in this LedFx, and under which licenses.

A Python package says it itself, and most have the text in their wheel. For one that
hasn't, and for a library, font or picture that comes with no package, there is a file
in this folder. It begins with headers and an empty line, as an email does:

    Name, License: what people read
    From: the address of the text
    Package: the name of the Python package. Or
    Files: the names of the files that show it is in this LedFx, with * for any letters
    Text: the file with the text, from the folder of LedFx, if it isn't below

installer/licenses.py ends the build of an app when neither is there.
"""

import os
import re
import sys
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from email.parser import Parser
from fnmatch import fnmatch
from functools import cache
from importlib import metadata
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from ledfx.utils import currently_frozen

FOLDER = Path(__file__).parent
LEDFX_FOLDER = FOLDER.parent
LICENSE_FILE = re.compile(r"(un)?licen[cs]e|copying|copyright|notice", re.IGNORECASE)


@dataclass(frozen=True)
class License:
    """Something by others in LedFx."""

    id: str
    name: str
    version: str | None
    license: str | None  # its short name, such as MIT
    url: str
    text: str | None


@dataclass(frozen=True)
class ByHand:
    """A file of this folder."""

    license: License
    package: str
    files: list[str]

    def is_of(self, file_name: str) -> bool:
        return any(fnmatch(file_name.lower(), each.lower()) for each in self.files)


@cache
def licenses() -> Mapping[str, License]:
    """What is in this LedFx, by id. Reads many files: not on the loop."""
    found = [license_of(package) for package in _packages()]
    names = set(_file_names())
    found += [each.license for each in by_hand() if any(map(each.is_of, names))]
    return {each.id: each for each in sorted(found, key=lambda each: each.name.lower())}


@cache
def by_hand() -> list[ByHand]:
    return [_read(path) for path in sorted(FOLDER.glob("*.txt"))]


def license_of(package: metadata.Distribution) -> License:
    texts = [
        path.read_text(encoding="utf-8", errors="replace")
        for each in license_files(package)
        if (path := Path(str(package.locate_file(each)))).is_file()
    ]
    text, short_name = "\n\n".join(dict.fromkeys(texts)), _short_name(package)
    for each in by_hand():
        if fnmatch(package.name, each.package):
            text = text or each.license.text
            short_name = short_name or each.license.license
    return License(
        id=canonicalize_name(package.name),
        name=package.name,
        version=package.version,
        license=short_name,
        url=f"https://pypi.org/project/{package.name}/{package.version}/",
        text=text or None,
    )


def license_files(package: metadata.Distribution) -> list[metadata.PackagePath]:
    return [
        path
        for path in package.files or []
        if path.parent.name == "licenses"
        or (LICENSE_FILE.match(path.name) and not path.suffix.startswith(".py"))
    ]


def _packages() -> list[metadata.Distribution]:
    if currently_frozen():
        # An app has nothing else in it. By the folder, as setuptools adds its own.
        installed = metadata.distributions(path=[str(LEDFX_FOLDER.parent)])
        return [each for each in installed if canonicalize_name(each.name) != "ledfx"]
    try:
        ledfx = metadata.distribution("ledfx")
    except metadata.PackageNotFoundError:
        return []
    extras = ledfx.metadata.get_all("Provides-Extra") or []
    found: dict[str, metadata.Distribution] = {}
    _add_needed(ledfx, {"", *extras}, found)
    return list(found.values())


def _add_needed(
    package: metadata.Distribution,
    extras: set[str],
    found: dict[str, metadata.Distribution],
) -> None:
    """What a package needs, and what that needs, as far as it is installed."""
    for line in package.requires or []:
        needed = Requirement(line)
        name = canonicalize_name(needed.name)
        if name in found or not _applies(needed, extras):
            continue
        try:
            found[name] = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        _add_needed(found[name], {"", *needed.extras}, found)


def _applies(needed: Requirement, extras: set[str]) -> bool:
    marker = needed.marker
    return marker is None or any(marker.evaluate({"extra": each}) for each in extras)


def _file_names() -> Iterator[str]:
    """Of all files of the app, or of LedFx's own where it is a Python package. A
    library in a package there is that package's."""
    if currently_frozen():
        folders = [Path(sys.executable).parent]
        if sys.platform == "darwin":
            folders = [folders[0].parent]
    else:
        beside = LEDFX_FOLDER.parent
        folders = [LEDFX_FOLDER, beside / "ledfx_assets", beside / "loopback"]
    for folder in folders:
        for _, _, names in os.walk(folder):
            # Not the files here, which are named after what they are for.
            yield from (name for name in names if not name.endswith(".txt"))


def _read(path: Path) -> ByHand:
    headers, _, text = path.read_text(encoding="utf-8").partition("\n\n")
    about = Parser().parsestr(headers)
    if elsewhere := about["Text"]:
        text = (LEDFX_FOLDER / elsewhere).read_text(encoding="utf-8")
    return ByHand(
        license=License(
            id=path.stem,
            name=about["Name"],
            version=None,
            license=about["License"],
            url=about["From"],
            text=text,
        ),
        package=about.get("Package", ""),
        files=about.get("Files", "").split(),
    )


def _short_name(package: metadata.Distribution) -> str | None:
    about = package.metadata
    kinds = [
        kind.rpartition(" :: ")[2]
        for kind in about.get_all("Classifier") or []
        if kind.startswith("License ::")
    ]
    # Some have the whole text in License.
    name = about.get("License-Expression") or ", ".join(kinds) or about.get("License")
    return name.splitlines()[0] if name else None
