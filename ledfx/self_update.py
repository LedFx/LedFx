"""LedFx for Windows installs an update by itself, where its own setup put it.

LedFx downloads the package that signed_update.py found to be ours, checks it, and gives
it to Velopack in a folder of its own. Then LedFx stops. The last thing that it does is
to have Velopack install the package: that waits until LedFx has ended, puts the new one
into its place and starts it with the same options. A note in the folder of the settings
lets the next start say what came of it.
"""

import datetime
import errno
import hashlib
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from functools import partial
from http.client import HTTPException
from pathlib import Path
from typing import TYPE_CHECKING, Literal, NamedTuple

from packaging.version import Version
from pydantic import AwareDatetime

from ledfx.consts import PROJECT_VERSION
from ledfx.errors import Conflict, NotReady
from ledfx.fsutil import write_atomically
from ledfx.installation import installation_kind
from ledfx.log_records import VersionText
from ledfx.loop_thread import call_on_loop, on_a_daemon_thread
from ledfx.messages import Message, Sentence
from ledfx.power import RESTART_EXIT_CODE, UPDATE_EXIT_CODE, stop_later
from ledfx.signed_update import NOT_ACCEPTED, server_of
from ledfx.update_list import (
    PACKAGE_ID,
    SignedPackage,
    checked_version,
    update_source,
)
from ledfx.utilities.security_utils import error_for_log, safe_urlopen_within

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# The whole download, and the longest time in it without a byte.
DOWNLOAD_SECONDS = 30 * 60.0
LONGEST_SILENCE_SECONDS = 30.0
_PIECE_BYTES = 256 * 1024
SECONDS_BETWEEN_PERCENTS = 1.0

# The download, Velopack's copy of it, and the new LedFx unpacked beside the old one,
# which is about twice the size of its package. The last one is to spare.
SPACE_FOR_EACH_BYTE = 5

# So that whoever pressed the button hears that the job has succeeded.
SECONDS_TO_THE_END = 1.0

NOTE_FILE = "update-started.json"
# Of the folder that LedFx makes for each download.
_DOWNLOAD_PREFIX = "LedFx-update-"

# Options for one start: the new LedFx is not to clear what people have changed since,
# nor to answer again for them. The page is open already.
_FOR_ONE_START = ("--clear-config", "--clear-effects", "--open-ui")
_FOR_ONE_START_WITH_A_VALUE = ("--crash-reports", "--check-for-updates")

_NEEDS_SPACE = Sentence(
    "update_needs_space",
    "The update needs {needed} MB on the disk that LedFx is on, and only {free} MB are "
    "free.",
)
_DOWNLOAD_BROKE_OFF = Sentence(
    "update_download_broke_off",
    "The download of LedFx {version} was interrupted or took too long. Check the "
    "internet connection of the computer LedFx runs on, then try again.",
)
_NOT_STARTED = Sentence(
    "update_not_started",
    "LedFx couldn't start the update to {version}. The log explains why.",
)
_NOT_INSTALLED = Sentence(
    "update_not_installed",
    "LedFx {to_version} couldn't be installed, so LedFx {from_version} keeps running. "
    "Another program may have had one of LedFx's files open, or the disk was full. Try "
    "again.",
)


@dataclass(frozen=True)
class InstallStep:
    """What the install of an update is doing."""

    doing: Literal["downloading", "checking", "installing"]
    # How much of the download is there, from 0 to 100. None for the other steps.
    percent: int | None = None


Tell = Callable[[InstallStep], None]


@dataclass(frozen=True)
class StartedInstall:
    """An update that is ready: LedFx ends, and the new one starts."""

    from_version: str
    to_version: str
    started_at: AwareDatetime


@dataclass(frozen=True)
class ReadyUpdate:
    """An update that Velopack has, to install once LedFx has stopped."""

    started: StartedInstall
    package: SignedPackage
    path: Path
    # Takes the options that the new LedFx starts with.
    install: Callable[[list[str]], None]


class LastInstall(NamedTuple):
    """What came of the last update."""

    install: StartedInstall
    # Why the old LedFx goes on, or None when the new one runs.
    failure: Message | None
    # Whether this start is the first one that knows it.
    is_news: bool


class _GivenUp(Exception):
    """Somebody cancelled it, or LedFx stops. Nobody waits for the outcome."""


async def install_update(
    ledfx: "LedFxCore", package: SignedPackage, tell: Tell
) -> StartedInstall:
    """Download the package, check it, make it ready, and stop LedFx soon after.

    It can be cancelled while it is downloading. tell says each step, on the loop. When
    it raises Conflict or NotReady, LedFx goes on as before. Loop only."""
    given_up = threading.Event()

    def tell_percent(percent: int) -> None:
        if not given_up.is_set():
            tell(InstallStep("downloading", percent))

    def tell_from_thread(step: InstallStep) -> None:
        call_on_loop(ledfx.loop, tell, step)

    try:
        tell(InstallStep("downloading", 0))
        downloaded = await on_a_daemon_thread(
            partial(
                _download,
                package,
                lambda percent: call_on_loop(ledfx.loop, tell_percent, percent),
                given_up,
            ),
            "Update download",
        )
        # Without an await before it, so that nobody can cancel from here on.
        tell(InstallStep("checking"))
        ready = await on_a_daemon_thread(
            partial(_make_ready, package, downloaded, tell_from_thread, given_up),
            "Update install",
        )
    finally:
        given_up.set()
    _LOGGER.warning("LedFx ends for the update to %s.", VersionText(package.version))
    ledfx.ready_update = ready
    stop_later(ledfx, UPDATE_EXIT_CODE, SECONDS_TO_THE_END)
    return ready.started


def hand_over(ledfx: "LedFxCore", ready: ReadyUpdate) -> int:
    """Have Velopack install the update once this process has ended, within 60 seconds.
    To call when LedFx has stopped, as the last thing that it does. Returns the exit code
    that LedFx then has: that of a restart if the update can't be started. Blocks."""
    try:
        _write_note(ledfx.config_dir, _Note(ready.started))
    except OSError as error:
        _LOGGER.warning("Can't write %s: %s", NOTE_FILE, error)
    # LedFx's build sets it, and the new LedFx has its own.
    commit = os.environ.pop("GITHUB_SHA", None)
    try:
        # Once more, as LedFx took its time to stop.
        _check(ready.path, ready.package)
        ready.install(_options_after_update(ledfx))
    except Exception as error:
        if not isinstance(error, NotReady):
            _LOGGER.exception("The update couldn't be started")
        _delete_packages(ready.package.file_name)
        if commit is not None:
            os.environ["GITHUB_SHA"] = commit
        return RESTART_EXIT_CODE
    return UPDATE_EXIT_CODE


def _installation() -> Path:
    """The folder that the setup installed LedFx in."""
    return Path(sys.executable).parent.parent


def clear_packages() -> None:
    """Delete the package that this LedFx was installed from, and what an update that
    didn't come to its end left: they only take space. To call before LedFx takes
    requests, as an install has its package there. Blocks."""
    if installation_kind() != "windows_setup":
        return
    try:
        _clear_downloads()
        _delete_packages(f"{PACKAGE_ID}-*-full.nupkg")
    except OSError as error:
        _LOGGER.debug("Can't clear up after an update: %s", error)


def _delete_packages(name: str) -> None:
    """Delete the packages of this name, which can have a * in it, that Velopack has."""
    # The half of one ends in .partial instead of .nupkg.
    for path in (_installation() / "packages").glob(f"{Path(name).stem}.*"):
        try:
            path.unlink(missing_ok=True)
        except OSError as error:
            _LOGGER.debug("%s stays: %s", path.name, error)


def _downloads() -> Path:
    return _installation() / "download"


def _clear_downloads() -> None:
    """Delete what a LedFx that was ended in the middle of a download left. Only the
    folders that LedFx makes for that: another one there is somebody's own."""
    for folder in _downloads().glob(f"{_DOWNLOAD_PREFIX}*"):
        shutil.rmtree(folder, ignore_errors=True)


def is_replaced_by_updates(folder: str) -> bool:
    """Whether an update replaces this folder, or a link on the way to it. For a LedFx
    that the setup installed. Blocks."""
    program = Path(sys.executable).parent
    return any(
        _is_same_folder(each, program)
        for path in (Path(os.path.abspath(folder)), Path(os.path.realpath(folder)))
        for each in (path, *path.parents)
    )


def _is_same_folder(one: Path, other: Path) -> bool:
    """Also by another name of it: a link, or a short one of Windows."""
    try:
        return one.samefile(other)
    except OSError:  # one of them isn't there
        return False


def _download(
    package: SignedPackage,
    tell_percent: Callable[[int], object],
    given_up: threading.Event,
) -> Path:
    """Download the package into a new folder of its own. Blocks."""
    downloads = _downloads()
    _clear_downloads()
    folder: Path | None = None
    try:
        _check_space(package)
        downloads.mkdir(exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix=_DOWNLOAD_PREFIX, dir=downloads))
        path = folder / package.file_name
        _fetch(package, path, tell_percent, given_up)
        if given_up.is_set():
            raise _GivenUp
        return path
    except BaseException as error:
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)
        if not isinstance(error, (OSError, HTTPException)):
            raise
        _LOGGER.warning(
            "The download of %s failed: %s", package.file_name, error_for_log(error)
        )
        if isinstance(error, OSError) and error.errno == errno.ENOSPC:
            raise _needs_space(package) from error
        raise NotReady(_DOWNLOAD_BROKE_OFF(version=package.version)) from error


def _check_space(package: SignedPackage) -> None:
    if _free_bytes() < package.size * SPACE_FOR_EACH_BYTE:
        raise _needs_space(package)


def _needs_space(package: SignedPackage) -> Conflict:
    mb = 1000 * 1000
    needed = package.size * SPACE_FOR_EACH_BYTE
    return Conflict(_NEEDS_SPACE(needed=-(-needed // mb), free=_free_bytes() // mb))


def _free_bytes() -> int:
    return shutil.disk_usage(_installation()).free


def _fetch(
    package: SignedPackage,
    path: Path,
    tell_percent: Callable[[int], object],
    given_up: threading.Event,
) -> None:
    address = update_source().address_of(package.version, package.file_name)
    _LOGGER.info("Downloading %s, %d bytes.", package.file_name, package.size)
    received = 0
    told_at = time.monotonic()
    with (
        safe_urlopen_within(
            DOWNLOAD_SECONDS,
            address,
            max_bytes=package.size,
            longest_silence=LONGEST_SILENCE_SECONDS,
            # As for the list: what the package has in it decides.
            allow_private=True,
            own_server=server_of(address),
        ) as response,
        path.open("wb") as file,
    ):
        while piece := response.read(_PIECE_BYTES):
            if given_up.is_set():
                raise _GivenUp
            received += len(piece)
            if received > package.size:
                raise _not_accepted(package, "it is longer than the signed size")
            file.write(piece)
            if time.monotonic() - told_at >= SECONDS_BETWEEN_PERCENTS:
                told_at = time.monotonic()
                tell_percent(received * 100 // package.size)
    if received < package.size:
        raise ConnectionError(f"{received} of {package.size} bytes came")


def _check(path: Path, package: SignedPackage) -> None:
    """Raises NotReady unless the file is the signed package."""
    with path.open("rb") as file:
        sha256 = hashlib.file_digest(file, "sha256").hexdigest()
    if path.stat().st_size != package.size or sha256 != package.sha256:
        raise _not_accepted(package, f"its SHA-256 is {sha256}")


def _not_accepted(package: SignedPackage, why: str) -> NotReady:
    _LOGGER.warning("Refused %s: %s.", package.file_name, why)
    return NotReady(NOT_ACCEPTED(version=package.version))


def _make_ready(
    package: SignedPackage, downloaded: Path, tell: Tell, given_up: threading.Event
) -> ReadyUpdate:
    """Give the downloaded package to Velopack, and check what it has then. Blocks."""
    try:
        _check(downloaded, package)
        tell(InstallStep("installing"))
        ready = _give_to_velopack(package, downloaded)
        if given_up.is_set():
            raise _GivenUp
    except Exception as error:
        # Velopack says only in words that the disk is full.
        no_space = _needs_space(package) if _free_bytes() < package.size else None
        _delete_packages(package.file_name)
        # A LedFx that starts again meanwhile clears up too, so files can be gone.
        if given_up.is_set() or isinstance(error, NotReady):
            raise
        if no_space is not None:
            raise no_space from error
        _LOGGER.exception(
            "The update to %s couldn't be started", VersionText(package.version)
        )
        raise NotReady(_NOT_STARTED(version=package.version)) from error
    finally:
        shutil.rmtree(downloaded.parent, ignore_errors=True)
    return ready


def _give_to_velopack(package: SignedPackage, downloaded: Path) -> ReadyUpdate:
    # Only the LedFx of the setup has it.
    import velopack

    in_packages = _installation() / "packages" / package.file_name
    in_packages.unlink(missing_ok=True)
    update = velopack.UpdateInfo(
        velopack.VelopackAsset(
            PackageId=PACKAGE_ID,
            Version=package.velopack_version,
            Type="Full",
            FileName=package.file_name,
            SHA1="",
            SHA256=package.sha256,
            Size=package.size,
            NotesMarkdown="",
            NotesHtml="",
        ),
        DeltasToTarget=[],
        IsDowngrade=False,
    )
    manager = velopack.UpdateManager(str(downloaded.parent))
    manager.download_updates(update)
    _check(in_packages, package)

    def install(options: list[str]) -> None:
        manager.wait_exit_then_apply_updates(
            update, silent=True, restart=True, restart_args=options
        )

    started = StartedInstall(
        PROJECT_VERSION, package.version, datetime.datetime.now(UTC)
    )
    return ReadyUpdate(started, package, in_packages, install)


def _options_after_update(ledfx: "LedFxCore") -> list[str]:
    """The options that the new LedFx starts with: those of this one, but for what is
    only for one start. As after a restart, --pause-all counts until a client lets
    LedFx send again."""
    dropped = _FOR_ONE_START
    if not ledfx.virtuals.paused:
        dropped += ("--pause-all",)
    options: list[str] = []
    given = iter(sys.argv[1:])
    for option in given:
        name, _, value = option.partition("=")
        if any(_is_short_for(name, each) for each in _FOR_ONE_START_WITH_A_VALUE):
            if not value:
                next(given, None)
        elif not any(_is_short_for(name, each) for each in dropped):
            options.append(option)
    # The new LedFx starts in another folder. The last -c counts.
    if not os.path.isabs(ledfx.config_dir):
        options += ["-c", os.path.abspath(ledfx.config_dir)]
    return options


def _is_short_for(name: str, option: str) -> bool:
    """argparse takes --open for --open-ui."""
    return len(name) > len("--") and name.startswith("--") and option.startswith(name)


# --- the note for the next start ---------------------------------------------------


class _Note(NamedTuple):
    install: StartedInstall
    # What a start has found so far. None until the first one.
    outcome: Literal["installed", "failed"] | None = None


def last_install(config_dir: str) -> LastInstall | None:
    """What came of the last update, or None when this LedFx didn't come of one: there
    was none, or somebody has installed another version since. To call once, at the
    start. Blocks."""
    note = _read_note(config_dir)
    if note is None:
        return None
    install = note.install
    running = Version(PROJECT_VERSION)
    if running == Version(install.to_version):
        outcome = "installed"
        failure = None
    # An update that had worked, and an older LedFx again: somebody went back to it.
    elif running == Version(install.from_version) and note.outcome != "installed":
        outcome = "failed"
        failure = _NOT_INSTALLED(
            from_version=install.from_version, to_version=install.to_version
        )
    else:
        return None
    is_news = outcome != note.outcome
    if is_news:
        try:
            _write_note(config_dir, _Note(install, outcome))
        except OSError as error:
            _LOGGER.warning("Can't write %s: %s", NOTE_FILE, error)
        if failure is not None:
            _LOGGER.warning(
                "%s The updater's own log says more: %s", failure, _log_of_velopack()
            )
        else:
            _LOGGER.info(
                "LedFx is %s now, after an update.", VersionText(install.to_version)
            )
    return LastInstall(install, failure, is_news)


def _log_of_velopack() -> str:
    return os.path.expandvars(rf"%LocalAppData%\velopack\velopack_{PACKAGE_ID}.log")


def _note_path(config_dir: str) -> Path:
    return Path(config_dir) / NOTE_FILE


def _write_note(config_dir: str, note: _Note) -> None:
    content = {
        "from_version": note.install.from_version,
        "to_version": note.install.to_version,
        "started_at": note.install.started_at.isoformat(),
        "outcome": note.outcome,
    }
    write_atomically(str(_note_path(config_dir)), json.dumps(content, indent=2))


def _read_note(config_dir: str) -> _Note | None:
    try:
        content = json.loads(_note_path(config_dir).read_text(encoding="utf-8"))
        started_at = datetime.datetime.fromisoformat(content["started_at"])
        versions = (
            checked_version(content["from_version"]),
            checked_version(content["to_version"]),
        )
        return _Note(
            StartedInstall(*versions, started_at.astimezone(UTC)), content["outcome"]
        )
    except FileNotFoundError:
        return None
    # LedFx starts, whatever is in it.
    except Exception as error:  # noqa: BLE001
        _LOGGER.warning("Can't read %s: %r", NOTE_FILE, error)
        return None
