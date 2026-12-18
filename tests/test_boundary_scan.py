from pathlib import Path

from tests.test_utilities.boundary_scan import (
    ROOT,
    SRC_DIR,
    count_violations,
    load_allowlist,
    new_violations,
    python_files,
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


def test_python_files_lists_every_python_file_in_path_order() -> None:
    files = python_files(SRC_DIR)
    assert files == sorted(files)
    assert ROOT / "ledfx" / "loop_thread.py" in files
    assert ROOT / "ledfx" / "api" / "v2" / "__init__.py" in files
    assert all(path.suffix == ".py" for path in files)


def test_count_violations_keys_each_rule_by_the_files_path() -> None:
    loop_thread = ROOT / "ledfx" / "loop_thread.py"
    package = ROOT / "ledfx" / "__init__.py"
    sources_seen: dict[str, str] = {}

    def violations_in_file(path: str, source: str) -> dict[str, int]:
        sources_seen[path] = source
        if path == "ledfx/loop_thread.py":
            return {"rule-b": 1, "rule-a": 2}
        return {}

    assert count_violations([loop_thread, package], violations_in_file) == {
        "ledfx/loop_thread.py:rule-a": 2,
        "ledfx/loop_thread.py:rule-b": 1,
    }
    assert sources_seen == {
        "ledfx/loop_thread.py": loop_thread.read_text("utf-8"),
        "ledfx/__init__.py": package.read_text("utf-8"),
    }
