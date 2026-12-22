"""tools/bump_frontend_version.py gives the bundled UI the version of a patch."""

import importlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "ledfx_frontend"


@pytest.fixture
def update_frontend(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    return importlib.import_module("update_frontend")


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """What the tool changes of a LedFx checkout, with the bundle that ships."""
    shutil.copytree(BUNDLE, tmp_path / "ledfx_frontend")
    return tmp_path


def bump(checkout: Path, old_version: str, new_version: str) -> None:
    tool = ROOT / "tools" / "bump_frontend_version.py"
    subprocess.run(
        [sys.executable, tool, old_version, new_version, "--root", checkout],
        check=True,
        timeout=20,
    )


def test_the_ui_and_its_build_info_get_the_new_version(
    checkout: Path, update_frontend: ModuleType
) -> None:
    bundle = checkout / "ledfx_frontend"
    before = update_frontend.read_build_info(bundle / "BUILD_INFO.json")
    assert update_frontend.shown_versions(bundle) == [before["label"]]

    bump(checkout, before["label"], "9.9.9")

    assert update_frontend.shown_versions(bundle) == ["9.9.9"]
    after = update_frontend.read_build_info(bundle / "BUILD_INFO.json")
    assert after == {**before, "label": "9.9.9"}
    assert update_frontend.missing_assets(bundle) == []


def test_a_bundle_from_before_build_info_gets_the_new_version(
    checkout: Path, update_frontend: ModuleType
) -> None:
    """The 2.2 line has none."""
    bundle = checkout / "ledfx_frontend"
    label = json.loads((bundle / "BUILD_INFO.json").read_text("utf-8"))["label"]
    (bundle / "BUILD_INFO.json").unlink()

    bump(checkout, label, "9.9.9")

    assert update_frontend.shown_versions(bundle) == ["9.9.9"]
    assert not (bundle / "BUILD_INFO.json").exists()


def test_an_unreadable_build_info_changes_nothing(
    checkout: Path, update_frontend: ModuleType
) -> None:
    """So the same command works once the file is mended."""
    bundle = checkout / "ledfx_frontend"
    [label] = update_frontend.shown_versions(bundle)
    (bundle / "BUILD_INFO.json").write_text("{", encoding="utf-8")

    with pytest.raises(subprocess.CalledProcessError):
        bump(checkout, label, "9.9.9")

    assert update_frontend.shown_versions(bundle) == [label]
    assert update_frontend.missing_assets(bundle) == []
