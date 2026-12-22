"""The vendored UI, its BUILD_INFO.json and the frontend submodule agree."""

import importlib
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def update_frontend(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    return importlib.import_module("update_frontend")


def test_every_asset_the_ui_loads_is_vendored(update_frontend: ModuleType) -> None:
    assert update_frontend.missing_assets(ROOT / "ledfx_frontend") == []


def test_the_bundle_and_the_submodule_name_the_same_commit(
    update_frontend: ModuleType,
) -> None:
    assert update_frontend.check(ROOT) == []
