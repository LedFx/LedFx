from pathlib import Path

from tests.test_utilities.boundary_scan import (
    load_allowlist,
    new_violations,
    stale_entries,
)


def test_an_allowlist_skips_comments_and_blank_lines(tmp_path: Path) -> None:
    allowlist = tmp_path / "allowlist.txt"
    allowlist.write_text("a.py:rule:2  # why\n\n# a note\nb.py:other:1\n", "utf-8")
    assert load_allowlist(allowlist) == {"a.py:rule": 2, "b.py:other": 1}


def test_new_violations_are_counts_above_the_allowlist() -> None:
    current = {"a.py:rule": 3, "b.py:rule": 1, "c.py:rule": 1}
    allowed = {"a.py:rule": 2, "b.py:rule": 1}
    assert new_violations(current, allowed) == {"a.py:rule": 3, "c.py:rule": 1}


def test_stale_entries_are_allowlist_counts_above_the_scan() -> None:
    current = {"a.py:rule": 1, "b.py:rule": 2}
    allowed = {"a.py:rule": 2, "b.py:rule": 2, "c.py:rule": 1}
    assert stale_entries(current, allowed) == {"a.py:rule": 2, "c.py:rule": 1}
