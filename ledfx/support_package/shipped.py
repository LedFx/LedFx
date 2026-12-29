"""Which modules are LedFx's own. Somebody can put an effect or a device of their own into
LedFx's folders: its texts and names are theirs, and not for everybody."""

import subprocess
from functools import cache
from importlib import metadata
from pathlib import Path

from ledfx.utils import currently_frozen

# Of the checkout, or where an app keeps its files.
_ROOT = Path(__file__).parents[2]
_PLACES_FOR_PLUGINS = ("ledfx.api.", "ledfx.devices.", "ledfx.effects.")
# An app has no list of its files otherwise. Where Python loads a module from doesn't tell:
# LedFx's own effects and devices are read from files too.
LIST_IN_AN_APP = "ledfx_modules.txt"


@cache
def _shipped_files() -> frozenset[str]:
    """What an app or the package lists as its files, or git for a checkout. Empty if
    there is no list."""
    if currently_frozen():
        try:
            text = (_ROOT / LIST_IN_AN_APP).read_text(encoding="utf-8")
        except OSError:
            return frozenset()
        return frozenset(text.splitlines())
    try:
        listed = frozenset(str(file) for file in metadata.files("ledfx") or ())
    except metadata.PackageNotFoundError:
        listed = frozenset()
    if "ledfx/__main__.py" in listed:
        return listed
    try:
        done = subprocess.run(
            ["git", "ls-files", "ledfx"],
            cwd=_ROOT,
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
    files = _shipped_files()
    if not files:
        return not module.startswith((*_PLACES_FOR_PLUGINS, "ledfx.integrations."))
    path = module.replace(".", "/")
    # Or a folder, which can be without an __init__.py.
    return f"{path}.py" in files or any(one.startswith(f"{path}/") for one in files)
