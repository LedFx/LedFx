"""Folder ratchet (sibling of test_config_boundary): a new file goes into the folder of
its topic, not into ledfx/ itself.

tests/folder_boundary_allowlist.txt holds the files that lie there today. It may only
shrink, until they have moved into folders too (#3870, which has the plan). Two more may
join it: environment.py and registry.py, which that plan takes out of utils.py.
After moving a file out of ledfx/ itself, regenerate it:
    uv run python -m tests.test_folder_boundary > tests/folder_boundary_allowlist.txt
"""

import functools
from pathlib import Path

import pytest

from tests.test_utilities.boundary_scan import (
    SRC_DIR,
    count_violations,
    load_allowlist,
    new_violations,
    python_files,
    stale_entries,
)

ALLOWLIST = Path(__file__).with_name("folder_boundary_allowlist.txt")


def violations_in_file(path: str, _source: str) -> dict[str, int]:
    return {"no-folder": 1} if path.count("/") == 1 else {}


@functools.cache
def scan() -> dict[str, int]:
    return count_violations(python_files(SRC_DIR), violations_in_file)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("ledfx/new.py", {"no-folder": 1}),
        ("ledfx/audio/new.py", {}),
        ("ledfx/api/v2/new.py", {}),
    ],
)
def test_rules(path: str, expected: dict[str, int]) -> None:
    assert violations_in_file(path, "") == expected


def test_no_new_violations() -> None:
    assert new_violations(scan(), load_allowlist(ALLOWLIST)) == {}, (
        "A new file lies directly in ledfx/. Put it into the folder of its topic, or "
        "make that folder: #3870 says which there will be"
    )


def test_allowlist_is_not_stale() -> None:
    assert stale_entries(scan(), load_allowlist(ALLOWLIST)) == {}, (
        "A file is gone from ledfx/ itself: shrink the allowlist with "
        "`uv run python -m tests.test_folder_boundary > tests/folder_boundary_allowlist.txt`"
    )


if __name__ == "__main__":
    for key, count in scan().items():
        print(f"{key}:{count}")
