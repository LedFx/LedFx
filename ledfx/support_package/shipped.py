"""Which modules are LedFx's own. Somebody can put an effect or a device of their own into
LedFx's folders: its texts and names are theirs, and not for everybody."""

import subprocess
from functools import cache
from importlib import metadata
from importlib.machinery import SourceFileLoader, SourcelessFileLoader
from importlib.util import find_spec
from pathlib import Path

from ledfx.utils import currently_frozen

_PLACES_FOR_PLUGINS = ("ledfx.api.", "ledfx.devices.", "ledfx.effects.")


@cache
def _shipped_files() -> frozenset[str]:
    """What the package lists as its files, or git for a checkout. Empty if neither does."""
    try:
        listed = frozenset(str(file) for file in metadata.files("ledfx") or ())
    except metadata.PackageNotFoundError:
        listed = frozenset()
    if "ledfx/__main__.py" in listed:
        return listed
    try:
        done = subprocess.run(
            ["git", "ls-files", "ledfx"],
            cwd=Path(__file__).parents[2],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return frozenset()
    return frozenset(done.stdout.splitlines())


@cache
def is_shipped(module: str) -> bool:
    if module.partition(".")[0] != "ledfx":
        return False
    if currently_frozen():
        # The app has its modules in an archive. A module that Python reads from a file
        # was added. (LedFx's own files are there as well, but nothing reads them.)
        if module == "ledfx.__main__":
            return True  # the program itself, which is no module of the archive
        try:
            spec = find_spec(module)
        except (ImportError, ValueError):
            return False
        return spec is not None and not isinstance(
            spec.loader, (SourceFileLoader, SourcelessFileLoader)
        )
    files = _shipped_files()
    if not files:
        return not module.startswith((*_PLACES_FOR_PLUGINS, "ledfx.integrations."))
    path = module.replace(".", "/")
    return f"{path}.py" in files or f"{path}/__init__.py" in files
