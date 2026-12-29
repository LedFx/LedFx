"""--ci-smoke-test fails when a part of LedFx is missing or doesn't start."""

import asyncio
import importlib
import logging
import sys
from collections.abc import Callable
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest

from ledfx import core, smoke_test
from ledfx.core import LedFxCore
from ledfx.log_queue import LogQueue
from ledfx.support_package import shipped

FailImport = Callable[[str, Exception], None]


@pytest.fixture
def fail_import(monkeypatch: pytest.MonkeyPatch) -> FailImport:
    """Has the import of one module raise an error, as the smoke test sees it."""
    real_import = importlib.import_module

    def fail(failing: str, error: Exception) -> None:
        def import_module(name: str) -> ModuleType:
            if name == failing:
                raise error
            return real_import(name)

        monkeypatch.setattr(smoke_test.importlib, "import_module", import_module)

    return fail


def test_this_ledfx_is_complete() -> None:
    smoke_test.check_modules()


@pytest.mark.parametrize("missing", ["psutil", "sounddevice", "ledfx.devices.lifx"])
def test_a_missing_module_is_named(fail_import: FailImport, missing: str) -> None:
    fail_import(missing, ModuleNotFoundError("No module named 'somewhere'"))

    with pytest.raises(RuntimeError, match=f"{missing}: No module named 'somewhere'"):
        smoke_test.check_modules()


def test_a_module_without_its_library_is_named(fail_import: FailImport) -> None:
    fail_import("sounddevice", OSError("PortAudio library not found"))

    with pytest.raises(RuntimeError, match="sounddevice: PortAudio library not found"):
        smoke_test.check_modules()


def test_a_computer_without_sound_is_no_fault_of_the_build(
    fail_import: FailImport,
) -> None:
    class PortAudioError(Exception):
        """sounddevice's own, which is no OSError."""

    fail_import("sounddevice", PortAudioError("Error initializing PortAudio"))

    smoke_test.check_modules()


def test_a_ledfx_for_sendspin_only_needs_no_sounddevice(
    fail_import: FailImport, monkeypatch: pytest.MonkeyPatch
) -> None:
    fail_import("sounddevice", OSError("PortAudio library not found"))
    monkeypatch.setattr(smoke_test, "SENDSPIN_ONLY", True)

    smoke_test.check_modules()


@pytest.mark.parametrize(
    ("system", "program", "license_file"),
    [
        ("win32", "LedFx.exe", "LICENSE.txt"),
        ("darwin", "Contents/MacOS/LedFx", "Contents/Resources/LICENSE.txt"),
    ],
)
def test_an_app_has_the_license_where_people_look(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    system: str,
    program: str,
    license_file: str,
) -> None:
    monkeypatch.setattr(smoke_test, "currently_frozen", lambda: True)
    monkeypatch.setattr(sys, "platform", system)
    monkeypatch.setattr(sys, "executable", str(tmp_path / program))

    with pytest.raises(RuntimeError, match="no LICENSE.txt"):
        smoke_test.check_license()

    where = tmp_path / license_file
    where.parent.mkdir(parents=True, exist_ok=True)
    where.touch()
    smoke_test.check_license()


def test_a_license_without_its_text_is_a_fault(monkeypatch: pytest.MonkeyPatch) -> None:
    smoke_test.check_licenses()

    monkeypatch.setattr(smoke_test, "licenses", dict)
    with pytest.raises(RuntimeError, match="Of 0 licenses"):
        smoke_test.check_licenses()


async def test_windows_that_never_answers_ends_the_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def never_answers() -> None:
        await asyncio.Event().wait()

    control = SimpleNamespace(
        GlobalSystemMediaTransportControlsSessionManager=SimpleNamespace(
            request_async=never_answers
        )
    )
    monkeypatch.setitem(sys.modules, "winrt.windows.media.control", control)
    monkeypatch.setattr(smoke_test, "MEDIA_PLAYERS_TIMEOUT_S", 0.01)

    check = asyncio.create_task(smoke_test.check_windows_media())
    ended, _ = await asyncio.wait([check], timeout=5)

    assert ended, "it still waits"
    assert isinstance(check.exception(), TimeoutError)


@pytest.mark.parametrize("file_loader", [False, True])
def test_an_app_knows_its_own_modules(
    monkeypatch: pytest.MonkeyPatch, file_loader: bool
) -> None:
    """In an app they come from its archive. One from a file was added by somebody."""
    loader = SourceFileLoader("a", "a.py") if file_loader else object()
    monkeypatch.setattr(smoke_test, "currently_frozen", lambda: True)
    monkeypatch.setattr(shipped, "currently_frozen", lambda: True)
    monkeypatch.setattr(
        shipped, "find_spec", Mock(return_value=SimpleNamespace(loader=loader))
    )
    shipped.is_shipped.cache_clear()
    try:
        if file_loader:
            with pytest.raises(RuntimeError, match=r"ledfx\.core"):
                smoke_test.check_support_package()
        else:
            smoke_test.check_support_package()
        assert shipped.is_shipped("ledfx.__main__")
        assert not shipped.is_shipped("annas_module")
    finally:
        shipped.is_shipped.cache_clear()


@pytest.mark.parametrize(
    "name",
    ["check_modules", "check_license", "check_licenses", "check_support_package"],
)
def test_the_smoke_test_of_an_incomplete_ledfx_ends_with_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setattr(LogQueue, "install", Mock())
    # Its failure would end the start with 1 too, before the check.
    monkeypatch.setattr(core, "create_monitor", Mock())
    check = Mock(side_effect=RuntimeError("incomplete"))
    monkeypatch.setattr(core, name, check)
    ledfx = LedFxCore(
        str(tmp_path), host="127.0.0.1", port=0, ci_testing=True, offline_mode=True
    )

    assert ledfx.start() == 1
    check.assert_called_once_with()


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
