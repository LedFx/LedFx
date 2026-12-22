"""--ci-smoke-test fails when a part of LedFx is missing or doesn't start."""

import importlib
import logging
from types import ModuleType
from unittest.mock import Mock

import pytest

from ledfx import core, smoke_test
from ledfx.core import LedFxCore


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


def refuses_to_start(**_: object) -> Mock:
    return Mock(start=Mock(side_effect=TypeError("not a PyObjC closure")))


def is_not_there(**_: object) -> None:
    """What audio-hotplug answers when its library for this system is missing."""


@pytest.mark.parametrize(
    ("create_monitor", "problem"),
    [
        (refuses_to_start, "not a PyObjC closure"),
        (is_not_there, "no audio device monitor"),
    ],
)
def test_only_the_smoke_test_fails_without_a_device_monitor(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    create_monitor: object,
    problem: str,
) -> None:
    monkeypatch.setattr(core, "create_monitor", create_monitor)
    ledfx = object.__new__(LedFxCore)
    ledfx.loop = Mock()
    ledfx.ci_testing = False

    with caplog.at_level(logging.DEBUG):
        ledfx._start_audio_device_monitor()
    assert "udio device monitor" in caplog.text

    ledfx.ci_testing = True
    with pytest.raises((RuntimeError, TypeError), match=problem):
        ledfx._start_audio_device_monitor()
