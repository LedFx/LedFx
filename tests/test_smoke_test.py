"""--ci-smoke-test fails when a part of LedFx is missing."""

import importlib
from types import ModuleType

import pytest

from ledfx import smoke_test


def test_this_ledfx_is_complete() -> None:
    smoke_test.check_modules()


@pytest.mark.parametrize("missing", ["psutil", "ledfx.devices.lifx"])
def test_a_missing_module_is_named(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    real_import = importlib.import_module

    def import_module(name: str) -> ModuleType:
        if name == missing:
            raise ModuleNotFoundError("No module named 'somewhere'")
        return real_import(name)

    monkeypatch.setattr(smoke_test.importlib, "import_module", import_module)

    with pytest.raises(RuntimeError, match=f"{missing}: No module named 'somewhere'"):
        smoke_test.check_modules()
