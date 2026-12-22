"""The table in docs/devices/finding_devices.md, written from the device classes.
Run `python -m tests.test_utilities.finding_docs` to write it again."""

from pathlib import Path

from ledfx.finding import Finder
from tests.api_v2.docs_sections import with_section
from tests.test_config_updated_chain import device_classes

PAGE = Path(__file__).resolve().parents[2] / "docs" / "devices" / "finding_devices.md"
START, END = "<!-- found: start -->", "<!-- found: end -->"
NEXT_STEPS = {
    "add": "Add it",
    "pair": "Pair with it: its button has to be pressed",
    "choose": "Choose from its devices",
}


def table() -> str:
    rows = [
        "| Device | How LedFx finds it | What has to be on | What comes next |",
        "|---|---|---|---|",
    ]
    not_found: list[str] = []
    for device_class in sorted(device_classes(), key=lambda one: one.NAME.casefold()):
        finder = device_class.FINDER
        if finder is None:
            not_found.append(device_class.NAME)
            continue
        cells = (
            device_class.NAME,
            _how(finder),
            finder.has_to_be_on or "",
            NEXT_STEPS[finder.next_step],
        )
        rows.append(f"| {' | '.join(cells)} |")
    names = ", ".join(not_found)
    return "\n".join(
        [
            *rows,
            "",
            f"LedFx can't find these by itself, so add them by hand: {names}.",
        ]
    )


def _how(finder: Finder) -> str:
    if finder.announcement is None:
        return "LedFx asks for it"
    if finder.search is None:
        return "It announces itself"
    return "It announces itself, and LedFx asks for it"


def with_table(page: str) -> str:
    return with_section(page, START, END, table())


if __name__ == "__main__":
    PAGE.write_text(with_table(PAGE.read_text(encoding="utf-8")), encoding="utf-8")
