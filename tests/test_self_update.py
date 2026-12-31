"""LedFx downloads an update, checks it, hands it over and ends. Until then the LedFx that
runs goes on, whatever happens."""

import asyncio
import datetime
import errno
import hashlib
import json
import logging
import os
import shutil
import sys
import threading
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple
from unittest.mock import MagicMock

import pytest
from typing_extensions import override

from ledfx import self_update
from ledfx.errors import Conflict, NotReady
from ledfx.power import RESTART_EXIT_CODE, UPDATE_EXIT_CODE
from ledfx.self_update import (
    NOTE_FILE,
    InstallStep,
    StartedInstall,
    clear_packages,
    hand_over,
    install_update,
    is_replaced_by_updates,
    last_install,
)
from ledfx.update_list import (
    SignedPackage,
    UpdateSource,
    package_name,
    velopack_version,
)
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.waiting import until

VERSION = "99.1.0"
RUNNING = "99.0.0"
CONTENT = bytes(range(256)) * 4000


def package_of(content: bytes, version: str = VERSION) -> SignedPackage:
    return SignedPackage(
        version=version,
        velopack_version=velopack_version(version),
        file_name=package_name(version),
        size=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
    )


PACKAGE = package_of(CONTENT)


class Server(ThreadingHTTPServer):
    """Has the files of a release."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Answers)
        self.content = CONTENT
        self.status = 200
        # It stops after so many bytes, until go_on. Without go_on, it hangs up.
        self.stops_after: int | None = None
        self.go_on: threading.Event | None = None
        self.asked: list[str] = []


class _Answers(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        server = self.server
        assert isinstance(server, Server)
        server.asked.append(self.path)
        self.send_response(server.status)
        self.end_headers()
        self.wfile.write(server.content[: server.stops_after])
        if server.stops_after is not None and server.go_on is not None:
            server.go_on.wait(10)
            self.wfile.write(server.content[server.stops_after :])

    @override
    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    with Server() as server:
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        files = f"http://127.0.0.1:{server.server_port}/v{{version}}/"
        source = UpdateSource(latest="", releases="", files=files, keys={})
        monkeypatch.setattr(self_update, "update_source", lambda: source)
        yield server
        if server.go_on is not None:
            server.go_on.set()
        server.shutdown()


@pytest.fixture
def installation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The folder that the setup makes."""
    folder = tmp_path / "LedFx"
    (folder / "current").mkdir(parents=True)
    (folder / "packages").mkdir()
    monkeypatch.setattr(sys, "executable", str(folder / "current" / "LedFx.exe"))
    return folder


class Asset(NamedTuple):
    PackageId: str
    Version: str
    Type: str
    FileName: str
    SHA1: str
    SHA256: str
    Size: int
    NotesMarkdown: str
    NotesHtml: str


class Update(NamedTuple):
    TargetFullRelease: Asset
    DeltasToTarget: list[Asset]
    IsDowngrade: bool


@dataclass
class Velopack:
    """Stands in for the library, which the tests don't let install anything."""

    installation: Path
    error: Exception | None = None
    # What it was asked to install, with the options for the start after it.
    installs: list[tuple[Update, bool, bool, list[str]]] = field(default_factory=list)

    def manager(self, source: str) -> "Manager":
        return Manager(self, Path(source))


@dataclass
class Manager:
    velopack: Velopack
    source: Path

    def download_updates(self, update: Update) -> None:
        name = update.TargetFullRelease.FileName
        to = self.velopack.installation / "packages" / name
        if not to.exists():
            shutil.copy(self.source / name, to)

    def wait_exit_then_apply_updates(
        self, update: Update, silent: bool, restart: bool, restart_args: list[str]
    ) -> None:
        if self.velopack.error is not None:
            raise self.velopack.error
        self.velopack.installs.append((update, silent, restart, restart_args))


@pytest.fixture
def velopack(installation: Path, monkeypatch: pytest.MonkeyPatch) -> Velopack:
    velopack = Velopack(installation)
    module = SimpleNamespace(
        VelopackAsset=Asset, UpdateInfo=Update, UpdateManager=velopack.manager
    )
    monkeypatch.setitem(sys.modules, "velopack", module)
    return velopack


@pytest.fixture
async def ledfx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    monkeypatch.setattr(self_update, "SECONDS_TO_THE_END", 0)
    monkeypatch.setattr(self_update, "SECONDS_BETWEEN_PERCENTS", 0)
    monkeypatch.setattr(self_update, "PROJECT_VERSION", RUNNING)
    monkeypatch.setattr(sys, "argv", ["LedFx.exe", "--offline"])
    config_dir = tmp_path / "settings"
    config_dir.mkdir()
    ledfx = fake_ledfx()
    ledfx.config_dir = str(config_dir)
    ledfx.loop = asyncio.get_running_loop()
    ledfx.ready_update = None
    return ledfx


def ignore(step: InstallStep) -> None:
    pass


async def install(ledfx: MagicMock) -> int:
    """All of it: the job, and what LedFx does once it has stopped."""
    await install_update(ledfx, PACKAGE, ignore)
    return hand_over(ledfx, ledfx.ready_update)


async def goes_on(ledfx: MagicMock, installation: Path) -> None:
    """LedFx doesn't end, and keeps nothing of the update."""
    await asyncio.sleep(0.01)
    ledfx.stop.assert_not_called()
    assert ledfx.ready_update is None
    assert not list(installation.glob("download/*"))
    assert not list(installation.glob("packages/*"))
    assert not (Path(ledfx.config_dir) / NOTE_FILE).exists()


async def test_ledfx_downloads_checks_stops_and_hands_over(
    ledfx: MagicMock, server: Server, installation: Path, velopack: Velopack
) -> None:
    steps: list[InstallStep] = []
    before = datetime.datetime.now(UTC)

    started = await install_update(ledfx, PACKAGE, steps.append)

    assert server.asked == [f"/v{VERSION}/{PACKAGE.file_name}"]
    percents = [step.percent for step in steps if step.doing == "downloading"]
    assert None not in percents
    assert percents[0] == 0
    assert percents[-1] == 100
    assert percents == sorted(percents, key=lambda percent: percent or 0)
    assert steps[len(percents) :] == [
        InstallStep("checking"),
        InstallStep("installing"),
    ]
    assert not list(installation.glob("download/*"))
    assert (started.from_version, started.to_version) == (RUNNING, VERSION)
    assert before <= started.started_at <= datetime.datetime.now(UTC)
    await until(lambda: ledfx.stop.called)
    ledfx.stop.assert_called_once_with(UPDATE_EXIT_CODE)

    # Not before LedFx has stopped.
    assert not velopack.installs
    assert hand_over(ledfx, ledfx.ready_update) == UPDATE_EXIT_CODE
    [(update, silent, restart, options)] = velopack.installs
    assert update.TargetFullRelease == Asset(
        PackageId="LedFx",
        Version=VERSION,
        Type="Full",
        FileName=PACKAGE.file_name,
        SHA1="",
        SHA256=PACKAGE.sha256,
        Size=PACKAGE.size,
        NotesMarkdown="",
        NotesHtml="",
    )
    assert (update.DeltasToTarget, update.IsDowngrade) == ([], False)
    assert (silent, restart, options) == (True, True, ["--offline"])
    assert (installation / "packages" / PACKAGE.file_name).read_bytes() == CONTENT


async def test_ledfx_uses_the_package_that_it_has_checked(
    ledfx: MagicMock, server: Server, installation: Path, velopack: Velopack
) -> None:
    """Not a file of that name from before."""
    in_packages = installation / "packages" / PACKAGE.file_name
    in_packages.write_bytes(b"from before")
    await install_update(ledfx, PACKAGE, ignore)
    assert in_packages.read_bytes() == CONTENT


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"x" + CONTENT[1:], id="other"),
        pytest.param(CONTENT + b"x", id="longer"),
        pytest.param(CONTENT * 3, id="much longer"),
    ],
)
async def test_ledfx_installs_only_the_signed_package(
    ledfx: MagicMock,
    server: Server,
    installation: Path,
    velopack: Velopack,
    content: bytes,
) -> None:
    server.content = content
    with pytest.raises(NotReady) as refused:
        await install_update(ledfx, PACKAGE, ignore)
    assert refused.value.message is not None
    assert refused.value.message.key == "update_not_accepted"
    assert not velopack.installs
    await goes_on(ledfx, installation)


async def broken_off(ledfx: MagicMock, installation: Path) -> None:
    with pytest.raises(NotReady) as failed:
        await install_update(ledfx, PACKAGE, ignore)
    assert failed.value.message is not None
    assert failed.value.message.key == "update_download_broke_off"
    await goes_on(ledfx, installation)


async def test_a_download_that_breaks_off_says_so(
    ledfx: MagicMock, server: Server, installation: Path, velopack: Velopack
) -> None:
    server.stops_after = 1000
    await broken_off(ledfx, installation)


async def test_a_server_without_the_package_says_so(
    ledfx: MagicMock, server: Server, installation: Path, velopack: Velopack
) -> None:
    server.status = 404
    await broken_off(ledfx, installation)


@pytest.mark.parametrize("limit", ["DOWNLOAD_SECONDS", "LONGEST_SILENCE_SECONDS"])
async def test_ledfx_doesnt_wait_forever_for_a_download(
    ledfx: MagicMock,
    server: Server,
    installation: Path,
    velopack: Velopack,
    monkeypatch: pytest.MonkeyPatch,
    limit: str,
) -> None:
    monkeypatch.setattr(self_update, limit, 0.2)
    server.stops_after, server.go_on = 1000, threading.Event()
    await broken_off(ledfx, installation)


async def test_ledfx_looks_for_space_before_it_downloads(
    ledfx: MagicMock,
    server: Server,
    installation: Path,
    velopack: Velopack,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    disk = SimpleNamespace(free=5 * PACKAGE.size - 1)
    monkeypatch.setattr(shutil, "disk_usage", MagicMock(return_value=disk))
    with pytest.raises(Conflict) as full:
        await install_update(ledfx, PACKAGE, ignore)
    assert full.value.message is not None
    assert full.value.message.key == "update_needs_space"
    assert full.value.message.values == {"needed": 6, "free": 5}
    assert not server.asked
    await goes_on(ledfx, installation)


@pytest.mark.parametrize(
    ("step", "error"),
    [
        ("_fetch", OSError(errno.ENOSPC, "No space left on device")),
        # Velopack has an error of its own for all that goes wrong.
        ("_give_to_velopack", RuntimeError("Io error: the disk is full")),
    ],
)
async def test_a_disk_that_gets_full_meanwhile_says_the_same(
    ledfx: MagicMock,
    server: Server,
    installation: Path,
    velopack: Velopack,
    monkeypatch: pytest.MonkeyPatch,
    step: str,
    error: Exception,
) -> None:
    half = installation / "packages" / f"LedFx-{VERSION}-full.partial"

    def fill_the_disk(*_: object) -> None:
        half.touch()
        disk = SimpleNamespace(free=0)
        monkeypatch.setattr(shutil, "disk_usage", MagicMock(return_value=disk))
        raise error

    monkeypatch.setattr(self_update, step, fill_the_disk)
    with pytest.raises(Conflict) as failed:
        await install_update(ledfx, PACKAGE, ignore)
    assert failed.value.message is not None
    assert failed.value.message.key == "update_needs_space"
    if step == "_fetch":
        half.unlink()  # only Velopack leaves one
    await goes_on(ledfx, installation)


async def test_without_velopack_ledfx_goes_on(
    ledfx: MagicMock,
    server: Server,
    installation: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "velopack", None)
    with pytest.raises(NotReady) as failed:
        await install_update(ledfx, PACKAGE, ignore)
    assert failed.value.message is not None
    assert failed.value.message.key == "update_not_started"
    await goes_on(ledfx, installation)


async def starts_again(ledfx: MagicMock, installation: Path) -> None:
    """The same LedFx, which says that there was no update."""
    assert hand_over(ledfx, ledfx.ready_update) == RESTART_EXIT_CODE
    assert not list(installation.glob("packages/*"))
    last = last_install(ledfx.config_dir)
    assert last is not None
    assert last.failure is not None
    assert last.failure.key == "update_not_installed"


async def test_an_updater_that_doesnt_start_brings_the_same_ledfx_back(
    ledfx: MagicMock,
    server: Server,
    installation: Path,
    velopack: Velopack,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_SHA", "of this LedFx")
    velopack.error = RuntimeError("no Update.exe")
    await install_update(ledfx, PACKAGE, ignore)
    await starts_again(ledfx, installation)
    assert os.environ["GITHUB_SHA"] == "of this LedFx"


async def test_the_package_is_checked_again_once_ledfx_has_stopped(
    ledfx: MagicMock, server: Server, installation: Path, velopack: Velopack
) -> None:
    await install_update(ledfx, PACKAGE, ignore)
    in_packages = installation / "packages" / PACKAGE.file_name
    in_packages.write_bytes(b"x" + CONTENT[1:])
    await starts_again(ledfx, installation)
    assert not velopack.installs


async def test_the_new_ledfx_doesnt_get_the_commit_of_this_one(
    ledfx: MagicMock,
    server: Server,
    velopack: Velopack,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_SHA", "of this LedFx")
    assert await install(ledfx) == UPDATE_EXIT_CODE
    assert "GITHUB_SHA" not in os.environ


async def test_an_update_needs_no_note(
    ledfx: MagicMock,
    server: Server,
    velopack: Velopack,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The disk with the settings can be full."""
    full = OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(self_update, "_write_note", MagicMock(side_effect=full))
    assert await install(ledfx) == UPDATE_EXIT_CODE
    assert len(velopack.installs) == 1


async def started_download(
    ledfx: MagicMock, server: Server
) -> asyncio.Task[StartedInstall]:
    """A download that waits in the middle of the file."""
    server.stops_after, server.go_on = 300 * 1024, threading.Event()
    under_way = asyncio.Event()

    def tell(step: InstallStep) -> None:
        if step.percent:
            under_way.set()

    installing = asyncio.create_task(install_update(ledfx, PACKAGE, tell))
    async with asyncio.timeout(5):
        await under_way.wait()
    return installing


async def test_a_cancelled_download_ends_at_once(
    ledfx: MagicMock, server: Server, installation: Path, velopack: Velopack
) -> None:
    installing = await started_download(ledfx, server)
    installing.cancel()
    async with asyncio.timeout(5):  # the server would take 10
        with pytest.raises(asyncio.CancelledError):
            await installing
    assert server.go_on is not None
    server.go_on.set()
    # Its thread clears up once it hears of it.
    await until(lambda: not list(installation.glob("download/*")))
    assert not velopack.installs
    await goes_on(ledfx, installation)


def somebodys_settings(installation: Path) -> Path:
    """Beside LedFx's own downloads, where nobody should have them."""
    settings = installation / "download" / "settings" / "config.json"
    settings.parent.mkdir()
    settings.write_text("{}", encoding="utf-8")
    return settings


async def test_the_next_download_clears_what_the_last_one_left(
    ledfx: MagicMock, server: Server, installation: Path, velopack: Velopack
) -> None:
    """As when LedFx was ended in the middle of it."""
    left = installation / "download" / "LedFx-update-1"
    left.mkdir(parents=True)
    (left / "part").write_bytes(b"half of it")
    settings = somebodys_settings(installation)
    await install_update(ledfx, PACKAGE, ignore)
    assert not left.exists()
    assert settings.exists()


async def test_an_update_isnt_installed_when_ledfx_is_quit_meanwhile(
    ledfx: MagicMock,
    server: Server,
    installation: Path,
    velopack: Velopack,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Somebody who quits LedFx doesn't want it back."""
    checking, go_on = threading.Event(), threading.Event()
    check = self_update._check

    def slow_check(path: Path, package: SignedPackage) -> None:
        check(path, package)
        checking.set()
        go_on.wait(5)

    monkeypatch.setattr(self_update, "_check", slow_check)
    installing = asyncio.create_task(install_update(ledfx, PACKAGE, ignore))
    await asyncio.to_thread(checking.wait, 5)
    installing.cancel()  # as the end of LedFx does with all jobs
    with pytest.raises(asyncio.CancelledError):
        await installing
    go_on.set()
    await until(lambda: not list(installation.glob("download/*")))
    assert not velopack.installs
    await goes_on(ledfx, installation)


async def test_what_fails_after_somebody_quit_ledfx_is_no_error(
    ledfx: MagicMock,
    server: Server,
    velopack: Velopack,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A LedFx that starts again clears up, so the files are gone."""
    at_it, go_on = threading.Event(), threading.Event()

    def files_are_gone(*_: object) -> None:
        at_it.set()
        go_on.wait(5)
        raise FileNotFoundError("the package")

    monkeypatch.setattr(self_update, "_give_to_velopack", files_are_gone)
    installing = asyncio.create_task(install_update(ledfx, PACKAGE, ignore))
    await asyncio.to_thread(at_it.wait, 5)
    [thread] = [each for each in threading.enumerate() if each.name == "Update install"]
    installing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await installing
    go_on.set()
    await asyncio.to_thread(thread.join, 5)
    assert [each for each in caplog.records if each.levelno >= logging.ERROR] == []


# --- the options for the start after it ------------------------------------------------


@pytest.mark.parametrize(
    ("given", "after"),
    [
        ([], []),
        (["-p", "8899", "--offline", "-vv"], ["-p", "8899", "--offline", "-vv"]),
        (["--open-ui", "--tray"], ["--tray"]),
        (["--clear-config", "--host", "0.0.0.0"], ["--host", "0.0.0.0"]),
        (["--clear-effects"], []),
        (["--crash-reports", "yes", "-p", "80"], ["-p", "80"]),
        (["--crash-reports=no", "-p", "80"], ["-p", "80"]),
        (["--open", "--crash", "no", "--no-tray"], ["--no-tray"]),
        (["--check-for-updates", "no", "-p", "80"], ["-p", "80"]),
        (["--check-for-updates=yes", "-p", "80"], ["-p", "80"]),
        (["--check", "no", "--crash-reports", "yes", "--no-tray"], ["--no-tray"]),
    ],
)
async def test_the_new_ledfx_gets_the_options_but_for_those_of_one_start(
    ledfx: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    given: list[str],
    after: list[str],
) -> None:
    monkeypatch.setattr(sys, "argv", ["LedFx.exe", *given])
    assert self_update._options_after_update(ledfx) == after


async def test_the_new_ledfx_has_the_same_settings_wherever_it_starts(
    ledfx: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    ledfx.config_dir = "my settings"
    monkeypatch.setattr(sys, "argv", ["LedFx.exe", "-c", "my settings"])
    options = self_update._options_after_update(ledfx)
    # argparse takes the last one.
    assert options[-2:] == ["-c", str(tmp_path / "my settings")]


@pytest.mark.parametrize(("paused", "after"), [(True, ["--pause-all"]), (False, [])])
async def test_the_lights_stay_paused_only_while_they_are(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch, paused: bool, after: list[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["LedFx.exe", "--pause-all"])
    ledfx.virtuals.paused = paused
    assert self_update._options_after_update(ledfx) == after


def test_settings_beside_the_program_are_in_the_way(
    installation: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program = installation / "current"
    assert is_replaced_by_updates(str(program))
    assert is_replaced_by_updates(str(program / "settings"))
    assert not is_replaced_by_updates(str(installation / "settings"))
    assert not is_replaced_by_updates(str(installation / "current settings"))
    monkeypatch.chdir(program)
    assert is_replaced_by_updates("settings")
    assert not is_replaced_by_updates("../settings")


def link(at: Path, to: Path) -> Path:
    """A link to a folder. On Windows a junction, which needs no administrator."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(to), str(at))
    else:
        at.symlink_to(to, target_is_directory=True)
    return at


def test_a_link_beside_the_program_is_in_the_way_too(
    installation: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The settings stay where they are, but the new LedFx wouldn't find them."""
    program = installation / "current"
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "mine").mkdir(parents=True)
    settings = link(program / "settings", elsewhere)
    assert is_replaced_by_updates(str(settings))
    assert is_replaced_by_updates(str(settings / "mine"))
    assert is_replaced_by_updates(str(settings / "not there yet"))
    monkeypatch.chdir(program)
    assert is_replaced_by_updates("settings")

    # The other way round: from elsewhere into the program's folder.
    to_program = link(tmp_path / "to program", program)
    (program / "inside").mkdir()
    assert is_replaced_by_updates(str(to_program / "inside"))
    assert is_replaced_by_updates(str(to_program / "settings"))
    inside = link(tmp_path / "to inside", program / "inside")
    assert is_replaced_by_updates(str(inside))

    # Links that have nothing to do with it.
    assert not is_replaced_by_updates(str(elsewhere))
    assert not is_replaced_by_updates(str(link(tmp_path / "settings 2", elsewhere)))


# --- what the next start says ----------------------------------------------------------


@pytest.fixture
def config_dir(tmp_path: Path) -> str:
    note = {
        "from_version": "99.0.0",
        "to_version": "99.1.0",
        "started_at": "2026-12-27T01:02:03+00:00",
        "outcome": None,
    }
    (tmp_path / NOTE_FILE).write_text(json.dumps(note), encoding="utf-8")
    return str(tmp_path)


def start(monkeypatch: pytest.MonkeyPatch, config_dir: str, version: str) -> str:
    """What a LedFx of this version says of the last update."""
    monkeypatch.setattr(self_update, "PROJECT_VERSION", version)
    last = last_install(config_dir)
    if last is None:
        return "nothing"
    assert last.install == StartedInstall(
        "99.0.0", "99.1.0", datetime.datetime(2026, 12, 27, 1, 2, 3, tzinfo=UTC)
    )
    said = "succeeded" if last.failure is None else last.failure.key
    return f"{said}, news" if last.is_news else said


@pytest.mark.parametrize(
    ("starts", "said"),
    [
        (["99.1.0", "99.1.0"], ["succeeded, news", "succeeded"]),
        (
            ["99.0.0", "99.0.0"],
            ["update_not_installed, news", "update_not_installed"],
        ),
        # Somebody then ran the setup of the new version.
        (["99.0.0", "99.1.0"], ["update_not_installed, news", "succeeded, news"]),
        # Somebody went back to the version before, with its setup.
        (["99.1.0", "99.0.0"], ["succeeded, news", "nothing"]),
        (["99.2.0"], ["nothing"]),
    ],
)
def test_a_start_says_what_came_of_the_update(
    monkeypatch: pytest.MonkeyPatch, config_dir: str, starts: list[str], said: list[str]
) -> None:
    assert [start(monkeypatch, config_dir, version) for version in starts] == said


async def test_the_next_start_reads_what_this_one_wrote(
    ledfx: MagicMock,
    server: Server,
    velopack: Velopack,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = await install_update(ledfx, PACKAGE, ignore)
    # Somebody who quits LedFx now gets no update, and nothing is to be told.
    assert last_install(ledfx.config_dir) is None
    hand_over(ledfx, ledfx.ready_update)
    monkeypatch.setattr(self_update, "PROJECT_VERSION", VERSION)
    last = last_install(ledfx.config_dir)
    assert last is not None
    assert (last.install, last.failure) == (started, None)


def test_without_an_update_there_is_nothing_to_say(tmp_path: Path) -> None:
    assert last_install(str(tmp_path)) is None


YEAR_1 = {
    "from_version": "99.0.0",
    "to_version": "99.1.0",
    "started_at": "0001-01-01T00:00:00+14:00",
    "outcome": None,
}


@pytest.mark.parametrize(
    "text",
    [
        "",
        "[]",
        "{}",
        '{"from_version": 3}',
        pytest.param(json.dumps(YEAR_1), id="year 1"),
        pytest.param("[" * 200_000, id="nested"),
    ],
)
def test_a_note_that_cant_be_read_doesnt_stop_ledfx(tmp_path: Path, text: str) -> None:
    (tmp_path / NOTE_FILE).write_text(text, encoding="utf-8")
    assert last_install(str(tmp_path)) is None


def test_a_started_ledfx_keeps_nothing_of_an_update(
    installation: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its own package, one that wasn't installed, and halves of others."""
    (installation / "download" / "LedFx-update-1").mkdir(parents=True)
    settings = somebodys_settings(installation)
    other = installation / "packages" / "other.txt"
    left = [
        installation / "packages" / "LedFx-99.0.0-rc.1-full.nupkg",
        installation / "packages" / "LedFx-99.1.0-full.nupkg",
        installation / "packages" / "LedFx-99.1.0-full.partial",
        installation / "download" / "LedFx-update-1" / "LedFx-99.1.0-full.nupkg",
    ]
    for path in (*left, other):
        path.touch()
    monkeypatch.setattr(self_update, "installation_kind", lambda: "windows_zip")
    clear_packages()
    assert all(path.exists() for path in left)
    monkeypatch.setattr(self_update, "installation_kind", lambda: "windows_setup")
    clear_packages()
    assert not any(path.exists() for path in left)
    assert other.exists()
    assert settings.exists()
    clear_packages()  # there is none any more


def test_a_package_that_stays_doesnt_stop_ledfx(
    installation: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(self_update, "installation_kind", lambda: "windows_setup")
    (installation / "packages" / PACKAGE.file_name).touch()
    held = MagicMock(side_effect=PermissionError("another program has it open"))
    monkeypatch.setattr(Path, "unlink", held)
    clear_packages()
    held.assert_called()

    broken = MagicMock(side_effect=OSError("the disk has a fault"))
    monkeypatch.setattr(Path, "glob", broken)
    clear_packages()
    broken.assert_called()


# --- the real Velopack -----------------------------------------------------------------

NUSPEC = """<?xml version="1.0"?>
<package xmlns="http://schemas.microsoft.com/packaging/2010/07/nuspec.xsd"><metadata>
<id>LedFx</id><title>LedFx</title><description>LedFx</description>
<authors>LedFx</authors><version>{version}</version><channel>linux</channel>
<mainExe>LedFx</mainExe></metadata></package>"""


@pytest.mark.skipif(sys.platform != "linux", reason="its paths are Linux's here")
@pytest.mark.parametrize(
    ("version", "for_velopack", "file_name"),
    [
        ("99.1.0", "99.1.0", "LedFx-99.1.0-full.nupkg"),
        ("99.1.0rc1", "99.1.0-rc.1", "LedFx-99.1.0rc1-full.nupkg"),
        ("99.1.0-dev0", "99.1.0-dev0", "LedFx-99.1.0-dev0-full.nupkg"),
    ],
)
async def test_velopack_takes_the_package_as_ledfx_gives_it(
    ledfx: MagicMock,
    server: Server,
    installation: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    version: str,
    for_velopack: str,
    file_name: str,
) -> None:
    """From a folder that has only the package, with no list of releases."""
    velopack = pytest.importorskip("velopack")
    built = tmp_path / "built.nupkg"
    with zipfile.ZipFile(built, "w") as archive:
        archive.writestr("LedFx.nuspec", NUSPEC.format(version=for_velopack))
        archive.writestr("lib/app/LedFx", b"the new LedFx")
    server.content = built.read_bytes()
    manifest = installation / "current" / "sq.version"
    manifest.write_text(NUSPEC.format(version=RUNNING), encoding="utf-8")
    updater = installation / "Update"
    called = tmp_path / "called"
    updater.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{called}"\n')
    updater.chmod(0o755)
    locator = velopack.VelopackLocatorConfig(
        RootAppDir=str(installation / "LedFx.AppImage"),
        UpdateExePath=str(updater),
        PackagesDir=str(installation / "packages"),
        ManifestPath=str(manifest),
        CurrentBinaryDir=str(installation / "current"),
        IsPortable=True,
    )
    manager = partial(velopack.UpdateManager, locator=locator)
    monkeypatch.setattr(velopack, "UpdateManager", manager)

    package = package_of(server.content, version)
    assert (package.velopack_version, package.file_name) == (for_velopack, file_name)
    await install_update(ledfx, package, ignore)
    assert hand_over(ledfx, ledfx.ready_update) == UPDATE_EXIT_CODE

    kept = installation / "packages" / file_name
    assert kept.read_bytes() == server.content
    await until(lambda: called.exists() and "--offline" in called.read_text())
    given = called.read_text().splitlines()
    assert str(os.getpid()) in given
    assert given[-2:] == ["--", "--offline"]
