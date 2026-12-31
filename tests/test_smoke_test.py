"""--ci-smoke-test fails when a part of LedFx is missing or doesn't start."""

import asyncio
import importlib
import logging
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest

from installer.own_modules import own_modules_data
from ledfx import core, smoke_test
from ledfx.core import LedFxCore
from ledfx.log_queue import LogQueue
from ledfx.support_package import shipped
from tests.test_utilities.logged import logged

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

    with pytest.raises(RuntimeError):
        smoke_test.check_license()

    where = tmp_path / license_file
    where.parent.mkdir(parents=True, exist_ok=True)
    where.touch()
    smoke_test.check_license()


def test_a_license_without_its_text_is_a_fault(monkeypatch: pytest.MonkeyPatch) -> None:
    smoke_test.check_licenses()

    monkeypatch.setattr(smoke_test, "licenses", dict)
    with pytest.raises(RuntimeError):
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


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The folder of a packed app, which has no list of its modules yet."""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setattr(shipped, "_ROOT", tmp_path)
    shipped._shipped_files.cache_clear()
    shipped.is_shipped.cache_clear()
    yield tmp_path
    shipped._shipped_files.cache_clear()
    shipped.is_shipped.cache_clear()


def test_an_app_knows_its_own_modules(app: Path) -> None:
    """By the list that it was built with. Its effects are read from files, as one is
    that somebody added."""
    own_modules_data(str(app))

    smoke_test.check_support_package()
    assert shipped.is_shipped("ledfx.__main__")
    # A folder without an __init__.py: an app finds it as a module, a checkout doesn't.
    assert shipped.is_shipped("ledfx.effects.utils")
    assert not shipped.is_shipped("ledfx.effects.annas_effect")
    assert not shipped.is_shipped("annas_effect")


def test_an_app_without_the_list_is_incomplete(app: Path) -> None:
    with pytest.raises(RuntimeError, match=r"'ledfx\.effects\.rainbow'"):
        smoke_test.check_support_package()


@pytest.mark.parametrize("spec", ["windows-binary.spec", "osx-binary.spec"])
def test_each_app_is_built_with_the_list(spec: str) -> None:
    text = (Path(__file__).parents[1] / spec).read_text(encoding="utf-8")
    assert "[own_modules_data(workpath)]" in text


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
    ("create_monitor", "level", "error"),
    [
        (refuses_to_start, logging.WARNING, TypeError),
        (is_not_there, logging.DEBUG, RuntimeError),
    ],
)
def test_only_the_smoke_test_fails_without_a_device_monitor(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    create_monitor: object,
    level: int,
    error: type[Exception],
) -> None:
    monkeypatch.setattr(core, "create_monitor", create_monitor)
    ledfx = object.__new__(LedFxCore)
    ledfx.loop = Mock()
    ledfx.ci_testing = False

    with caplog.at_level(logging.DEBUG):
        ledfx._start_audio_device_monitor()
    assert len(logged(caplog, "ledfx.core", level)) == 1

    ledfx.ci_testing = True
    with pytest.raises(error):
        ledfx._start_audio_device_monitor()
