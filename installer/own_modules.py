"""Which modules an app is built with. Both .spec files pack the list, so that a support
package can tell them from an effect or a device that somebody adds to the app later."""

from pathlib import Path

from ledfx.support_package.shipped import LIST_IN_AN_APP

ROOT = Path(__file__).parents[1]


def own_modules_data(folder: str) -> tuple[str, str]:
    """Write the list into this folder. As one of the datas of PyInstaller: the file, and
    where it goes in the app."""
    modules = sorted(
        path.relative_to(ROOT).as_posix() for path in (ROOT / "ledfx").rglob("*.py")
    )
    file = Path(folder, LIST_IN_AN_APP)
    file.write_text("\n".join(modules), encoding="utf-8")
    return str(file), "."
