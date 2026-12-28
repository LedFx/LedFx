"""installer/windows_version.py: what Windows shows about LedFx's files."""

import pytest

from installer.windows_version import nsis_defines, windows_version

COMMIT = "c7009bcd3" + "0" * 31


def test_a_release_shows_its_version_and_nothing_else() -> None:
    version = windows_version("3.0.0", COMMIT, release=True)

    assert version.shown == "3.0.0"
    assert version.label == ""
    assert version.dotted == "3.0.0.0"


@pytest.mark.parametrize(
    ("commit", "shown"),
    [(COMMIT, "3.0.0 (test build c7009bcd3)"), (None, "3.0.0 (test build)")],
)
def test_any_other_build_says_that_it_is_a_test_build(
    commit: str | None, shown: str
) -> None:
    version = windows_version("3.0.0", commit, release=False)

    assert version.shown == shown
    assert version.label == " (test build)"


@pytest.mark.parametrize(
    ("version", "number"),
    [("3.0.0rc1", (3, 0, 0, 0)), ("3.1", (3, 1, 0, 0)), ("2.2.10", (2, 2, 10, 0))],
)
def test_windows_gets_four_numbers(
    version: str, number: tuple[int, int, int, int]
) -> None:
    assert windows_version(version, None, release=True).number == number


def test_a_pre_release_shows_that_it_is_one() -> None:
    assert windows_version("3.0.0rc1", COMMIT, release=True).shown == "3.0.0rc1"


def test_the_setup_gets_the_same_version_as_the_program() -> None:
    lines = nsis_defines(windows_version("3.0.0", COMMIT, release=False)).splitlines()

    assert '!define PRODUCT_VERSION "3.0.0"' in lines
    assert '!define VERSION_NUMBER "3.0.0.0"' in lines
    assert '!define VERSION_SHOWN "3.0.0 (test build c7009bcd3)"' in lines
    assert '!define VERSION_LABEL " (test build)"' in lines


@pytest.mark.parametrize(
    ("version", "release", "docs"),
    [
        ("3.0.0", True, "stable"),
        ("3.0.0rc1", True, "latest"),
        ("3.0.0", False, "latest"),
    ],
)
def test_the_setup_opens_the_docs_of_its_version(
    version: str, release: bool, docs: str
) -> None:
    lines = nsis_defines(windows_version(version, COMMIT, release)).splitlines()

    assert f'!define DOCS "{docs}"' in lines
