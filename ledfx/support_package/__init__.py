"""One file with what others need to help with a problem: the zip that people drop into
a report on GitHub, where everybody can read it.

LedFx sends it nowhere, and keeps no copy. It is made from what may be in it, and all
else is left out: ledfx.support_package.cleaning. build() needs no running LedFx.
docs/developer/support_package.md explains the whole.
"""

import datetime
import getpass
import io
import json
import logging
import os
import platform
import re
import socket
import sys
import zipfile
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from ledfx.configuration.migrations import (
    CURRENT_SCHEMA_VERSION,
    run_migrations,
    schema_version_on_disk,
)
from ledfx.configuration.migrations.v2 import strip_envelope
from ledfx.configuration.paths import get_log_file_location
from ledfx.configuration.store import CONFIG_FILE_NAME
from ledfx.consts import PROJECT_VERSION
from ledfx.installation import installation_kind
from ledfx.log_records import Named, VersionText, read_records
from ledfx.support_package.cleaning import LEFT_OUT, Cleaner, Plain
from ledfx.support_package.computer import processor
from ledfx.support_package.figures import a_line_each, figures_of, no_figures
from ledfx.support_package.log import Line, is_known, shown_lines, shown_text
from ledfx.support_package.recording import Recording, frames_csv
from ledfx.support_package.recording_text import summary
from ledfx.support_package.settings import KnownSettings, settings_shown
from ledfx.updates import is_release
from ledfx.utils import currently_frozen, runs_in_container

_LOGGER = logging.getLogger(__name__)

# Of MessageBoxW: OK, the sign for information, and in front of other windows.
_INFORMATION = 0x40 | 0x10000
# Of AttachConsole: that of the program which started this one.
_CONSOLE_OF_THE_PARENT = -1
_MOST_BYTES_OF_A_CONFIG = 20_000_000
_DISTRIBUTIONS = frozenset(
    [
        "alpine",
        "arch",
        "debian",
        "fedora",
        "linuxmint",
        "manjaro",
        "nixos",
        "pop",
        "raspbian",
        "ubuntu",
    ]
)


def name_of(error: Exception) -> Plain:
    """The type of an error. Somebody's own effect can have one with a telling name."""
    kind = type(error)
    return Plain(kind.__name__ if is_known(kind.__module__) else LEFT_OUT)


@dataclass(frozen=True)
class Facts:
    """What a running LedFx knows beside its files. The texts are not cleaned yet."""

    about: Mapping[str, object] = field(default_factory=dict)
    lights: Mapping[str, object] = field(default_factory=dict)
    # None: LedFx runs on its default settings, as config.json did not load.
    config: Mapping[str, object] | None = None
    sound_inputs: Sequence[str] = ()
    # An error: why there is none.
    recording: Recording | Exception | None = None


class PackedFile(NamedTuple):
    name: str
    text: str


@dataclass(frozen=True)
class SupportPackage:
    file_name: str
    files: tuple[PackedFile, ...]
    zipped: bytes


def build(
    config_dir: str, running: Facts | None = None, not_loaded: Exception | None = None
) -> SupportPackage:
    """The support package of the LedFx whose folder this is. It reads files: not on
    the loop. running: None if there is no LedFx to ask. not_loaded: why not all effects
    and devices are there to say what their settings are."""
    now = datetime.datetime.now()
    known = KnownSettings()
    cleaner = Cleaner(known.words())
    facts = running or Facts()
    if facts.config:
        config, settings_file = dict(facts.config), "loaded"
        strip_envelope(config)  # LedFx's own version of the file is no setting
    else:
        config, settings_file = _stored_config(config_dir)
    if config is not None:
        cleaner.add_config(config)
    for name in facts.sound_inputs:
        cleaner.add_sound_input(name)
    if isinstance(facts.recording, Recording):
        for light in facts.recording.lights:
            cleaner.add_name("Light", light.light_id)  # it can be deleted by now
    _add_computer(cleaner)

    about = {
        "made_at": Plain(now.isoformat(" ", "seconds")),
        "made_by": Plain("LedFx while it ran" if running else "the command"),
        **_about_this_installation(),
        "settings_file": Plain(settings_file),
        **facts.about,
    }
    if not_loaded is not None:
        about["effects_and_devices"] = Plain(
            f"not all could be loaded: {name_of(not_loaded)}"
        )
    no_lights = "LedFx wasn't running. The stored lights are in settings.json."
    no_settings = f"No settings to show. config.json: {settings_file}"
    try:
        records, no_log = read_records(get_log_file_location(config_dir)), ""
    except OSError as error:
        records, no_log = list[bytes](), f"The log could not be read: {name_of(error)}."
    lines, not_shown = _checked_lines(shown_lines(records, cleaner), cleaner)
    documents: dict[str, object] = {
        "about.json": _cleaned(about, cleaner),
        "lights.json": _cleaned(
            facts.lights if running else {"note": Plain(no_lights)}, cleaner
        ),
        "settings.json": _cleaned({"note": Plain(no_settings)}, cleaner)
        if config is None
        else settings_shown(config, known, cleaner),
    }
    checked, not_shown_of_them = _checked(list(documents.values()), cleaner)
    documents = dict(zip(documents, checked, strict=True))
    not_shown += not_shown_of_them
    recorded, not_shown_of_it = _recorded(facts.recording, cleaner)
    if running is not None and facts.recording is None:
        recorded.clear()  # nobody wanted one
    not_shown += not_shown_of_it
    files = [
        *(PackedFile(name, _as_json(shown)) for name, shown in documents.items()),
        PackedFile("ledfx.log", _as_text(lines)),
        *recorded,
    ]
    names = [file.name for file in files]
    read_me = _read_me(now, cleaner, lines, not_shown, no_log, names)
    packed = (PackedFile("read-me.txt", read_me), *files)
    return SupportPackage(
        f"ledfx-support-{now:%Y-%m-%d}.zip", packed, _zipped(packed, now)
    )


def _recorded(
    recording: Recording | Exception | None, cleaner: Cleaner
) -> tuple[list[PackedFile], int]:
    """What was recorded, as files, and how many lines only the last check left out."""
    if isinstance(recording, Recording):
        try:
            return _files_of(recording, cleaner)
        except Exception as error:  # the log is more than nothing
            _LOGGER.exception("The support package has no recording")
            return _no_recording(error), 0
    return _no_recording(recording), 0


def _no_recording(error: Exception | None) -> list[PackedFile]:
    why = (
        "LedFx wasn't running"
        if error is None
        else f"Something went wrong ({name_of(error)})"
    )
    said = Plain(f"{why}, so there is no recording of what it did.")
    return [
        PackedFile("recording.txt", f"{said}\n"),
        PackedFile("recording.json", _as_json(no_figures(said))),
    ]


def _files_of(recording: Recording, cleaner: Cleaner) -> tuple[list[PackedFile], int]:
    figures = figures_of(recording, os.cpu_count() or 1)
    said = [shown_text(one, cleaner) for one in summary(figures)]
    text, not_in_text = _checked_lines(said, cleaner)
    [shown], not_in_figures = _checked([_figures_shown(figures, cleaner)], cleaner)
    log, not_in_log = _checked_lines(shown_lines(recording.log, cleaner), cleaner)
    files = [
        PackedFile("recording.txt", _as_text(text)),
        PackedFile("recording.json", a_line_each(shown)),
        PackedFile("recording.log", _as_text(log)),
        PackedFile("frames.csv", frames_csv(recording, cleaner)),
    ]
    return files, not_in_text + not_in_log + not_in_figures


def _figures_shown(value: object, cleaner: Cleaner) -> object:
    """As _cleaned. But LedFx has measured the numbers, so a large one is nobody's."""
    if isinstance(value, Mapping):
        return {Plain(key): _figures_shown(one, cleaner) for key, one in value.items()}
    if isinstance(value, list):
        if value and not isinstance(value[0], (str, Mapping)):
            return value
        return [_figures_shown(one, cleaner) for one in value]
    return _cleaned(value, cleaner) if isinstance(value, str) else value


def _checked(shown: list[object], cleaner: Cleaner) -> tuple[list[object], int]:
    """Without the texts that have something private in them after all, and how many
    those were. There should be none, but this does not trust the rest."""
    texts = set(_texts_in(shown))
    own_texts = {text for text in texts if isinstance(text, Plain)}
    leaking = cleaner.leaks(texts - own_texts, own_texts)
    return [_without(one, leaking) for one in shown], len(leaking)


def _as_text(lines: Iterable[str]) -> str:
    return "".join(f"{line}\n" for line in lines)


def _checked_lines(lines: Iterable[Line], cleaner: Cleaner) -> tuple[list[str], int]:
    """The lines without those that have something private in them after all, and how
    many those were."""
    made = list(lines)
    leaking = cleaner.leaks(
        {value for line in made for value in line.values},
        {text for line in made for text in line.own_texts},
    )
    shown = [
        line.shown
        for line in made
        if not leaking or leaking.isdisjoint((*line.values, *line.own_texts))
    ]
    return shown, len(made) - len(shown)


def _texts_in(shown: object) -> Iterator[str]:
    """All but the names of LedFx's own facts."""
    if isinstance(shown, str):
        yield shown
    elif isinstance(shown, Mapping):
        yield from (name for name in shown if not isinstance(name, Plain))
        for one in shown.values():
            yield from _texts_in(one)
    elif isinstance(shown, list):
        for one in shown:
            yield from _texts_in(one)


def _without(shown: object, leaking: set[str]) -> object:
    if isinstance(shown, Mapping):
        return {
            LEFT_OUT
            if name in leaking and not isinstance(name, Plain)
            else name: _without(one, leaking)
            for name, one in shown.items()
        }
    if isinstance(shown, list):
        return [_without(one, leaking) for one in shown]
    return LEFT_OUT if isinstance(shown, str) and shown in leaking else shown


def _as_json(value: object) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def _zipped(files: Iterable[PackedFile], now: datetime.datetime) -> bytes:
    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in files:
            entry = zipfile.ZipInfo(file.name, now.timetuple()[:6])
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o644 << 16
            archive.writestr(entry, file.text.encode("utf-8", "replace"))
    return zipped.getvalue()


def _stored_config(config_dir: str) -> tuple[dict[str, object] | None, str]:
    """config.json as this LedFx can show it, if it can, and what it is."""
    try:
        with Path(config_dir, CONFIG_FILE_NAME).open("rb") as file:
            raw = json.loads(file.read(_MOST_BYTES_OF_A_CONFIG))
    except FileNotFoundError:
        return None, "missing"
    except OSError as error:
        return None, f"could not be read: {type(error).__name__}"
    except json.JSONDecodeError as error:
        return None, f"not valid JSON: line {error.lineno}, column {error.colno}"
    except (ValueError, RecursionError):
        return None, "not valid JSON"
    if not isinstance(raw, dict):
        return None, "not a config of LedFx"
    version = schema_version_on_disk(raw)
    said = f"schema version {version}, and this LedFx has {CURRENT_SCHEMA_VERSION}"
    try:
        if version < CURRENT_SCHEMA_VERSION:
            raw = run_migrations(raw, version)
        strip_envelope(raw)
    except Exception:  # noqa: BLE001 - LedFx itself says at its start what is wrong
        return None, said
    return raw, said


def _add_computer(cleaner: Cleaner) -> None:
    """The names of the computer and its user, for the last check."""
    home = os.path.expanduser("~")
    names = {home, os.path.basename(home), socket.gethostname(), platform.node()}
    with suppress(Exception):  # it needs a user that the system knows
        names.add(getpass.getuser())
    for name in names - {"ledfx", "root", "user"}:
        cleaner.add_private(name)


def _about_this_installation() -> dict[str, object]:
    commit = os.getenv("GITHUB_SHA", "")
    return {
        "version": Plain(PROJECT_VERSION),
        "commit": Plain(
            commit if re.fullmatch(r"[0-9a-f]{7,40}", commit) else "unknown"
        ),
        "release": is_release(),
        "installation": Plain(installation_kind()),
        "app": currently_frozen(),
        "container": runs_in_container(),
        "system": Plain(_system()),
        "python": Plain(platform.python_version()),
        "processor": Plain(processor()),
        "processors": os.cpu_count(),
        "memory_gb": _memory_gb(),
    }


def _system() -> str:
    """The system and its version. Not all of platform.platform(): somebody who builds
    a kernel gives it a name."""
    release = platform.version() if sys.platform == "win32" else platform.release()
    if sys.platform == "darwin":
        release = platform.mac_ver()[0]
    said = [platform.system(), *re.findall(r"^[\d.]+", release)]
    with suppress(OSError):
        distribution = platform.freedesktop_os_release()
        if distribution["ID"] in _DISTRIBUTIONS:
            version = re.findall(r"^[\d.]+", distribution.get("VERSION_ID", ""))
            said += [distribution["ID"], *version]
    if "microsoft" in release.lower():
        said.append("WSL")
    return " ".join((*said, platform.machine()))


def _memory_gb() -> float | None:
    try:
        import psutil  # as in __main__, LedFx runs without it

        return round(psutil.virtual_memory().total / 1024**3, 1)
    except Exception:  # noqa: BLE001 - only nice to know
        return None


def _cleaned(value: object, cleaner: Cleaner) -> object:
    """Facts with their texts cleaned, but for those that are Plain. The names of the
    facts are LedFx's own."""
    if isinstance(value, Plain):
        return value
    if isinstance(value, Named):
        return cleaner.word(value) or LEFT_OUT
    if isinstance(value, VersionText):
        return cleaner.version(value)
    if isinstance(value, Mapping):
        return {Plain(key): _cleaned(one, cleaner) for key, one in value.items()}
    if isinstance(value, (list, tuple)):
        return [_cleaned(one, cleaner) for one in value]
    return cleaner.value(value)


_OF_A_RECORDING = (
    (
        "recording.txt",
        "  recording.txt  how fast each light was while LedFx recorded, and when it was worst",
    ),
    (
        "recording.json",
        "  recording.json the same in numbers and with each second, for programs",
    ),
    ("recording.log", "  recording.log  the log of that time, with more details"),
    ("frames.csv", "  frames.csv     the last frames, and those of the worst seconds"),
)


def _read_me(
    now: datetime.datetime,
    cleaner: Cleaner,
    lines: Sequence[str],
    not_shown: int,
    no_log: str,
    files: Collection[str],
) -> str:
    begins = no_log or (
        f"The log begins on {lines[0][:16]}." if lines else "The log is empty."
    )
    replaced = [f"  [{kind} 1] ...: {n}" for kind, n in cleaner.counted.items()]
    checked = [f"  {not_shown} lines or texts, which only the last check found"]
    return "\n".join(
        [
            "LedFx support package",
            f"Made on {now:%Y-%m-%d} by LedFx {PROJECT_VERSION}. LedFx hasn't sent it to anyone.",
            "",
            "LOOK THROUGH THE FILES BEFORE YOU POST THIS. Anyone can read what is on",
            "GitHub. LedFx only keeps text that it recognizes, but no program is perfect.",
            "",
            "The files",
            "  about.json     the version, the computer's system, and the sound",
            "  lights.json    the lights, devices and connections, and what was wrong",
            "  settings.json  the settings",
            "  ledfx.log      what LedFx did, from oldest to newest",
            *(line for name, line in _OF_A_RECORDING if name in files),
            "",
            f"{begins} Nothing earlier is in it: LedFx has only written the log",
            "this is made from since version 3.0.0. Times are in the computer's local time,",
            "and show when LedFx was running.",
            "",
            "Replaced (each one by the same word in every file), and how many there are",
            *(replaced or ["  nothing"]),
            "",
            f"Left out, and replaced with {LEFT_OUT}",
            "  passwords and keys, and the user names that belong to them",
            "  text that you typed, song titles and file names",
            "  any other text that LedFx doesn't recognize as its own",
            *(checked if not_shown else []),
            "",
        ]
    )


# ---- the command ----


def write_support_package(config_dir: str, folder: str) -> int:
    """ledfx --support-package: writes the file for a LedFx that may not start, and
    says where it is. folder: "" for the user's home, or in a container for LedFx's
    folder, as only that is still there afterwards. Returns the exit code."""
    if not folder:
        folder = config_dir if runs_in_container() else os.path.expanduser("~")
    if not os.path.isdir(config_dir):
        _tell(
            f"The folder {config_dir} doesn't exist. Give LedFx's folder with --config"
        )
        return 1
    # Only the devices, effects and integrations say what their settings are.
    from ledfx.api.v2.core.registry import load_plugin_registries

    logging.disable(logging.CRITICAL)  # a console shows what only LedFx's log is for
    not_loaded: Exception | None = None
    try:
        try:
            load_plugin_registries()
        except Exception as error:  # noqa: BLE001 - LedFx doesn't start with it either
            not_loaded = error
        package = build(config_dir, not_loaded=not_loaded)
    finally:
        logging.disable(logging.NOTSET)
    try:
        path = _write_new(Path(folder), package)
    except OSError as error:
        _tell(f"LedFx can't write to {folder}: {error}")
        return 1
    _tell(
        f"The support package is {path}\n"
        "Look through its files before you post it: anyone can read them."
    )
    return 0


def _tell(text: str) -> None:
    """On the console, or in a window. A released LedFx for Windows has no console of its
    own: it writes into the PowerShell that it was typed into, as that doesn't wait, and
    a window would open behind it. There is none for one started by an icon."""
    if sys.stdout is not None:
        # The path can have letters that a console of Windows doesn't.
        encoding = sys.stdout.encoding or "utf-8"
        print(text.encode(encoding, "backslashreplace").decode(encoding))
    elif sys.platform == "win32":
        import ctypes

        if ctypes.windll.kernel32.AttachConsole(_CONSOLE_OF_THE_PARENT):
            with open("CONOUT$", "w", encoding="utf-8") as console:
                console.write(f"\n{text}\n")
        else:
            ctypes.windll.user32.MessageBoxW(None, text, "LedFx", _INFORMATION)


def _write_new(folder: Path, package: SupportPackage) -> Path:
    """Writes the zip under a name that is free."""
    plain = Path(package.file_name)
    path, number = folder / plain, 1
    while True:
        try:
            file = path.open("xb")
        except FileExistsError:
            number += 1
            path = folder / f"{plain.stem}-{number}{plain.suffix}"
            continue
        try:
            with file:
                file.write(package.zipped)
        except OSError:
            path.unlink(missing_ok=True)  # a full disk: half a zip helps nobody
            raise
        return path.absolute()
