"""The licenses of what is packed in an app. Both .spec files call license_datas() with
the files that PyInstaller packs, and pack what it returns too.

LedFx reads them there with ledfx/licenses, as it does where it is a Python package. The
build ends here when one is missing, so nothing new gets in without its license.
"""

import os
import sys
from collections.abc import Collection
from importlib import metadata
from pathlib import Path

from ledfx.licenses import by_hand, license_files, license_of

ROOT = Path(__file__).parents[1]

# PyInstaller's: where the file goes in the app, where it is from, and its kind.
PackedFile = tuple[str, str, str]


def license_datas(packed: Collection[PackedFile]) -> list[PackedFile]:
    """What the packed packages say of themselves, and their license texts. Ends the
    build with the names of all that have no text."""
    package_of = {
        _same(package.locate_file(path)): package
        for package in metadata.distributions()
        # Those in setuptools are setuptools' files too, and it has their texts.
        if "_vendor" not in Path(str(package.locate_file(""))).parts
        for path in package.files or []
    }
    packages: dict[str, metadata.Distribution] = {}
    missing: dict[str, str] = {}
    for _, source, kind in packed:
        if not os.path.isabs(source):
            continue  # a link to another file of the app
        name = os.path.basename(source)
        if package := package_of.get(_same(source)):
            if package.name in packages:
                continue
            packages[package.name] = package
            if package.name.lower() != "ledfx" and license_of(package).text is None:
                missing[f"the package {package.name}"] = source
        elif not (
            _is_known(source, kind) or any(each.is_of(name) for each in by_hand())
        ):
            missing[f"the library {name}"] = source
    if missing:
        sys.exit(
            "There is no license text for\n"
            + "".join(f"- {what}, from {source}\n" for what, source in missing.items())
            + "Find the text in its source code, and add it as a file in "
            "ledfx/licenses. ledfx/licenses/__init__.py says how such a file begins."
        )
    there = {os.path.normpath(destination) for destination, _, _ in packed}
    return [
        (destination, str(package.locate_file(path)), "DATA")
        for package in packages.values()
        for path in _to_pack(package)
        if (destination := os.path.normpath(path)) not in there
    ]


def _to_pack(package: metadata.Distribution) -> list[metadata.PackagePath]:
    about = [
        path
        for path in package.files or []
        if path.parent.suffix == ".dist-info" and path.name in ("METADATA", "RECORD")
    ]
    return about + license_files(package)


def _is_known(source: str, kind: str) -> bool:
    """Whether a file of no package is LedFx's own or Python's. Not a library: Python's
    installer brings some of others."""
    file = Path(_same(source))
    if kind == "BINARY":
        return False
    # PyInstaller makes that zip from Python's modules.
    if file.name == "base_library.zip" or file.is_relative_to(_same(sys.base_prefix)):
        return True
    return file.is_relative_to(_same(ROOT)) and not file.is_relative_to(
        _same(sys.prefix)
    )


def _same(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.realpath(path))
