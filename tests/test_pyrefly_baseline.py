"""The baseline of known type errors (pyrefly_errors.json) hides no new one."""

import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "pyrefly_errors.json"

KNOWN = 'def double(x: int) -> int:\n    return 2 * x\n\n\ndouble("a")\n'


def _check(project: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pyrefly", "check", "--summary=none", *arguments],
        cwd=project,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A project with LedFx's settings for the baseline, and one known error."""
    settings = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    pyrefly = settings["tool"]["pyrefly"]
    lines = ['project-includes = ["*.py"]']
    lines += [
        f"{name} = {json.dumps(value)}"
        for name, value in pyrefly.items()
        if name.startswith("baseline")
    ]
    (tmp_path / "pyrefly.toml").write_text("\n".join(lines), "utf-8")
    (tmp_path / "lights.py").write_text(KNOWN, "utf-8")
    _check(tmp_path, "--update-baseline")
    assert len(json.loads((tmp_path / BASELINE).read_text("utf-8"))["errors"]) == 1
    return tmp_path


def test_a_known_error_passes_also_where_it_moves(project: Path) -> None:
    moved = KNOWN.replace('double("a")', 'if double(1):\n    double("a")')
    (project / "lights.py").write_text(moved, "utf-8")
    checked = _check(project, "--error-stale-baseline")
    assert checked.returncode == 0, checked.stdout + checked.stderr


def test_a_new_error_at_the_column_of_a_known_one_fails(project: Path) -> None:
    (project / "lights.py").write_text(KNOWN + "double(None)\n", "utf-8")
    checked = _check(project, "--error-stale-baseline")
    assert checked.returncode == 1
    assert "`None` is not assignable" in checked.stdout
    assert "'a'" not in checked.stdout


def test_a_fixed_error_has_to_leave_the_baseline(project: Path) -> None:
    (project / "lights.py").write_text(KNOWN.replace('"a"', "1"), "utf-8")
    assert _check(project, "--error-stale-baseline").returncode == 1
    assert _check(project, "--prune-baseline").returncode == 0
    assert json.loads((project / BASELINE).read_text("utf-8"))["errors"] == []


def test_the_baseline_has_no_columns() -> None:
    """They would change with each line that moves."""
    errors = json.loads((ROOT / BASELINE).read_text("utf-8"))["errors"]
    assert {key for error in errors for key in error} <= {
        "path",
        "name",
        "concise_description",
        "severity",
    }
