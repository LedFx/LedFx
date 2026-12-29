"""Read the Docs has the Python that the packages of the docs ask for."""

import re
import tomllib
from pathlib import Path

from packaging.specifiers import SpecifierSet

ROOT = Path(__file__).resolve().parents[1]


def test_read_the_docs_builds_with_a_python_that_the_docs_take() -> None:
    """Otherwise uv refuses there, and the pages stay as they were."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    takes = project["tool"]["uv"]["dependency-groups"]["docs"]["requires-python"]
    settings = (ROOT / ".readthedocs.yml").read_text(encoding="utf-8")
    pythons = re.findall(r'^    python: "(.+)"$', settings, re.MULTILINE)
    assert len(pythons) == 1
    assert pythons[0] in SpecifierSet(takes)
