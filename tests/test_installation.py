"""installation_kind: how this LedFx was installed, which decides how it is updated."""

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx import installation
from ledfx.installation import installation_kind


@pytest.fixture(autouse=True)
def nothing_says_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """Also when the tests run in LedFx's image or in Home Assistant."""
    for name in ("LEDFX_INSTALLATION", "SUPERVISOR_SOCKET", "SUPERVISOR_TOKEN"):
        monkeypatch.delenv(name, raising=False)


# --- the image, and Home Assistant ----------------------------------------------


def test_the_image_says_it_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    dockerfile = Path(__file__).parents[1] / "ledfx_docker" / "Dockerfile"
    assert "ENV LEDFX_INSTALLATION=docker\n" in dockerfile.read_text()
    monkeypatch.setenv("LEDFX_INSTALLATION", "docker")
    assert installation_kind() == "docker"


@pytest.mark.parametrize("name", ["SUPERVISOR_SOCKET", "SUPERVISOR_TOKEN"])
def test_an_app_of_home_assistant_can_be_made_from_the_image(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setenv("LEDFX_INSTALLATION", "docker")
    monkeypatch.setenv(name, "x")
    assert installation_kind() == "home_assistant"


# --- the apps -------------------------------------------------------------------


def the_app_on(monkeypatch: pytest.MonkeyPatch, platform: str, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(installation, "currently_frozen", lambda: True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(sys, "executable", str(folder / "LedFx.exe"))


def test_the_app_for_macos(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    the_app_on(monkeypatch, "darwin", tmp_path)
    assert installation_kind() == "mac_app"


def test_an_app_for_linux_is_built_by_somebody(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    the_app_on(monkeypatch, "linux", tmp_path)
    assert installation_kind() == "source"


@pytest.mark.parametrize(
    ("files", "kind"),
    [
        (["current/sq.version", "Update.exe"], "windows_setup"),
        # Velopack can also make a zip, which has all of its files.
        (["current/sq.version", "Update.exe", ".portable"], "windows_zip"),
        (["current/sq.version"], "windows_zip"),
        (["Update.exe"], "windows_zip"),
        ([], "windows_zip"),
    ],
)
def test_the_files_of_velopack_tell_the_setup_from_the_zip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, files: list[str], kind: str
) -> None:
    the_app_on(monkeypatch, "win32", tmp_path / "current")
    for name in files:
        (tmp_path / name).touch()
    assert installation_kind() == kind


# --- Python packages ------------------------------------------------------------


@pytest.fixture
def environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """LedFx's code runs from an environment in which it is installed."""
    package = tmp_path / "site-packages" / "ledfx"
    package.mkdir(parents=True)
    monkeypatch.setattr(installation, "__file__", str(package / "installation.py"))
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    installed = MagicMock()
    installed.locate_file.side_effect = package.parent.joinpath
    monkeypatch.setattr(installation, "distribution", MagicMock(return_value=installed))
    return tmp_path


def test_a_package(environment: Path) -> None:
    assert installation_kind() == "python_package"


def test_a_tool_of_uv(environment: Path) -> None:
    (environment / "uv-receipt.toml").touch()
    assert installation_kind() == "uv_tool"


def test_code_that_runs_from_elsewhere_than_the_installed_package(
    environment: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    checkout = tmp_path / "LedFx" / "ledfx" / "installation.py"
    monkeypatch.setattr(installation, "__file__", str(checkout))
    assert installation_kind() == "source"


def test_code_without_an_installation(
    environment: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        installation,
        "distribution",
        MagicMock(side_effect=installation.PackageNotFoundError),
    )
    assert installation_kind() == "source"
