"""windows_app: LedFx as its Windows setup installs it."""

import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Self
from unittest.mock import Mock

import pytest

from ledfx import __main__ as cli
from ledfx import windows_app
from ledfx.windows_app import (
    APPROVED_KEY,
    RUN_KEY,
    answer_velopack,
    installation_folder,
    is_installed,
    set_start_on_login,
    starts_on_login,
)


@pytest.fixture
def program(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The folder with LedFx.exe, as the setup makes it."""
    program = tmp_path / "LedFx" / "current"
    program.mkdir(parents=True)
    for file in (program / "sq.version", program.parent / "Update.exe"):
        file.touch()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(program / "LedFx.exe"))
    return program


# --- which LedFx it is ----------------------------------------------------------


def test_the_installed_app(program: Path) -> None:
    assert is_installed()
    assert installation_folder() == program.parent


@pytest.mark.parametrize("missing", ["sq.version", "../Update.exe"])
def test_the_zip(program: Path, missing: str) -> None:
    (program / missing).unlink()
    assert not is_installed()


def test_velopacks_own_zip(program: Path) -> None:
    (program.parent / ".portable").touch()
    assert installation_folder() is None


@pytest.mark.parametrize(("name", "value"), [("platform", "darwin"), ("frozen", False)])
def test_no_windows_app(
    program: Path, monkeypatch: pytest.MonkeyPatch, name: str, value: object
) -> None:
    monkeypatch.setattr(sys, name, value)
    assert not is_installed()


# --- Velopack at the start ------------------------------------------------------


class FakeVelopack:
    def __init__(self, fails: BaseException | None = None) -> None:
        self.fails = fails
        self.auto_apply = True
        self.ran = 0
        self.before_uninstall: Callable[[str], None] | None = None

    def App(self) -> Self:
        return self

    def set_auto_apply_on_startup(self, apply: bool) -> Self:
        self.auto_apply = apply
        return self

    def on_before_uninstall_fast_callback(
        self, callback: Callable[[str], None]
    ) -> Self:
        self.before_uninstall = callback
        return self

    def run(self) -> None:
        assert not self.auto_apply, "it would install what lies there"
        self.ran += 1
        if self.fails is not None:
            raise self.fails


@pytest.fixture
def velopack(monkeypatch: pytest.MonkeyPatch) -> FakeVelopack:
    velopack = FakeVelopack()
    monkeypatch.setitem(sys.modules, "velopack", velopack)
    return velopack


def test_velopack_gets_its_answer(program: Path, velopack: FakeVelopack) -> None:
    assert answer_velopack() is None
    assert velopack.ran == 1


def test_other_installations_leave_velopack_alone(velopack: FakeVelopack) -> None:
    assert answer_velopack() is None
    assert velopack.ran == 0


class Panic(BaseException):
    """What a panic in Rust is in Python: no Exception."""


@pytest.mark.parametrize("error", [RuntimeError("broken"), Panic("broken")])
def test_ledfx_starts_when_velopack_fails(
    program: Path, velopack: FakeVelopack, error: BaseException
) -> None:
    velopack.fails = error
    assert "broken" in str(answer_velopack())


def test_ledfx_starts_without_velopack(
    program: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "velopack", None)
    assert "velopack" in str(answer_velopack())


def test_the_log_says_that_velopack_failed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(sys, "argv", ["ledfx", "-c", str(tmp_path), "--no-tray"])
    monkeypatch.setattr(cli, "VELOPACK_PROBLEM", "it is broken")
    monkeypatch.setattr(cli, "setup_logging", Mock())
    monkeypatch.setattr(cli, "entry_point", Mock(return_value=0))
    assert cli.main() == 0
    assert "it is broken" in caplog.text


# --- "Start on login" -----------------------------------------------------------


class FakeRegistry:
    """The part of winreg that windows_app uses, for HKEY_CURRENT_USER."""

    HKEY_CURRENT_USER = "HKCU"
    REG_SZ = 1

    def __init__(self) -> None:
        self.keys: dict[str, dict[str, object]] = {}

    def CreateKey(self, root: str, path: str) -> "FakeKey":
        assert root == self.HKEY_CURRENT_USER
        return FakeKey(self.keys.setdefault(path, {}))

    def OpenKey(self, root: str, path: str) -> "FakeKey":
        if path not in self.keys:
            raise FileNotFoundError(path)
        return self.CreateKey(root, path)

    def QueryValueEx(self, key: "FakeKey", name: str) -> tuple[object, int]:
        if name not in key.values:
            raise FileNotFoundError(name)
        return key.values[name], self.REG_SZ

    def SetValueEx(
        self, key: "FakeKey", name: str, _reserved: int, _type: int, value: str
    ) -> None:
        key.values[name] = value

    def DeleteValue(self, key: "FakeKey", name: str) -> None:
        if name not in key.values:
            raise FileNotFoundError(name)
        del key.values[name]


class FakeKey(SimpleNamespace):
    values: dict[str, object]

    def __init__(self, values: dict[str, object]) -> None:
        super().__init__(values=values)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None: ...


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch, program: Path) -> FakeRegistry:
    registry = FakeRegistry()
    monkeypatch.setitem(sys.modules, "winreg", registry)
    return registry


def test_start_on_login(registry: FakeRegistry, program: Path) -> None:
    assert not starts_on_login()
    set_start_on_login(True)
    assert starts_on_login()
    assert registry.keys[RUN_KEY] == {"LedFx": f'"{program / "LedFx.exe"}"'}
    set_start_on_login(False)
    assert not starts_on_login()
    set_start_on_login(False)  # nothing to do


def test_start_on_login_turned_off_in_windows(registry: FakeRegistry) -> None:
    set_start_on_login(True)
    registry.keys[APPROVED_KEY] = {"LedFx": b"\x02" + bytes(11)}
    assert starts_on_login()
    registry.keys[APPROVED_KEY] = {"LedFx": b"\x03" + bytes(11)}
    assert not starts_on_login()
    set_start_on_login(True)
    assert starts_on_login()


def test_removing_ledfx_ends_start_on_login(
    registry: FakeRegistry, velopack: FakeVelopack
) -> None:
    answer_velopack()
    assert velopack.before_uninstall is not None
    set_start_on_login(True)
    velopack.before_uninstall("3.0.0")
    assert registry.keys[RUN_KEY] == {}


def test_removing_ledfx_leaves_another_one_on_login(
    registry: FakeRegistry, velopack: FakeVelopack
) -> None:
    answer_velopack()
    assert velopack.before_uninstall is not None
    registry.keys[RUN_KEY] = {"LedFx": r'"D:\LedFx\LedFx.exe"'}
    velopack.before_uninstall("3.0.0")
    assert registry.keys[RUN_KEY] == {"LedFx": r'"D:\LedFx\LedFx.exe"'}
    assert not windows_app.starts_on_login()
