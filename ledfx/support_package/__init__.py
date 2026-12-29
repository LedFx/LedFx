"""One file with what others need to help with a problem: the zip that people drop into
a report on GitHub, where everybody can read it.

LedFx sends it nowhere, and keeps no copy. It is made from what may be in it: see
ledfx.support_package.cleaning for texts, and ledfx.support_package.settings for the
settings. build() needs no running LedFx. docs/developer/support_package.md explains
the whole.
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
from collections.abc import Iterable, Iterator, Mapping, Sequence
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
from ledfx.configuration.store import CONFIG_FILE_NAME, QUARANTINE_FILE_NAME
from ledfx.consts import PROJECT_VERSION, SILENCE_RECOVERY_FILE_NAME
from ledfx.installation import installation_kind
from ledfx.support_package.cleaning import Cleaner
from ledfx.support_package.log import ReadLog, clean_log, read_log
from ledfx.support_package.own_texts import OwnTexts
from ledfx.support_package.private_values import LEFT_OUT, PrivateValues
from ledfx.support_package.settings import (
    SettingsShown,
    is_public_text,
    names_and_choices,
    names_of_plugins,
    secret_settings,
)
from ledfx.updates import is_release
from ledfx.utils import currently_frozen, runs_in_container

_LOGGER = logging.getLogger(__name__)

# The names that many computers have. In a text they are only words.
_NAMES_OF_MANY = frozenset({"admin", "home", "ledfx", "pi", "root", "user"})
# Of MessageBoxW: OK, the sign for information, and in front of other windows.
_INFORMATION = 0x40 | 0x10000
_MOST_BACKUPS = 30
_MOST_BYTES_OF_A_CONFIG = 20_000_000
# What the names of audio inputs are made of, beside the names of people and products.
_OF_SOUND = frozenset(
    [
        "Aggregate",
        "Analog",
        "Audio",
        "BlackHole",
        "Built",
        "CABLE",
        "Cable",
        "Capture",
        "Default",
        "Device",
        "Digital",
        "Focusrite",
        "HDMI",
        "Headset",
        "High",
        "Input",
        "Interface",
        "Line",
        "Loopback",
        "Mic",
        "Microphone",
        "Mix",
        "Mono",
        "Monitor",
        "Output",
        "PipeWire",
        "Playback",
        "PnP",
        "Pulse",
        "PulseAudio",
        "Realtek",
        "Scarlett",
        "SoundCard",
        "Speakers",
        "Stereo",
        "USB",
        "VB",
        "Virtual",
        "VoiceMeeter",
        "Voicemeeter",
        "Webcam",
        "hw",
        "input",
        "loopback",
        "mic",
        "mono",
        "monitor",
        "output",
        "pipewire",
        "pulse",
        "speakers",
        "stereo",
        "sysdefault",
        "usb",
        "ALSA",
        "ASIO",
        "Core",
        "Direct",
        "DirectSound",
        "JACK",
        "KS",
        "MME",
        "OSS",
        "SENDSPIN",
        "SNAPCAST",
        "WASAPI",
        "WDM",
        "WEB",
        "AUDIO",
        "Windows",
    ]
)
_DISTRIBUTIONS = frozenset(
    [
        "alpine",
        "arch",
        "debian",
        "elementary",
        "endeavouros",
        "fedora",
        "gentoo",
        "kali",
        "linuxmint",
        "manjaro",
        "nixos",
        "opensuse-leap",
        "opensuse-tumbleweed",
        "pop",
        "raspbian",
        "rhel",
        "rocky",
        "ubuntu",
        "void",
    ]
)


class Plain(str):
    """A text that LedFx's own code has written, and no user or device."""

    __slots__ = ()


def made_of(sound_input: str) -> Plain:
    """What an input is, by the words in its name that are no person's or product's:
    "ALSA: Anna's USB Mic" is "ALSA [...] USB Mic"."""
    words = re.findall(r"\w+", sound_input)
    shown = [word if word in _OF_SOUND else LEFT_OUT for word in words]
    return Plain(re.sub(r"\[\.\.\.\]( \[\.\.\.\])+", LEFT_OUT, " ".join(shown)))


@dataclass(frozen=True)
class Facts:
    """What a running LedFx knows beside its files. The texts are not cleaned yet."""

    about: Mapping[str, object] = field(default_factory=dict)
    lights: Mapping[str, object] = field(default_factory=dict)
    # None: LedFx runs on its default settings, as config.json did not load.
    config: Mapping[str, object] | None = None
    sound_inputs: Sequence[str] = ()


class PackedFile(NamedTuple):
    name: str
    text: str


@dataclass(frozen=True)
class SupportPackage:
    file_name: str
    files: tuple[PackedFile, ...]
    zipped: bytes


class _StoredConfig(NamedTuple):
    config: Mapping[str, object] | None  # one that this LedFx can show
    said: Plain


def build(config_dir: str, running: Facts | None = None) -> SupportPackage:
    """The support package of the LedFx whose folder this is. It reads files, and works
    for seconds: not on the loop. running: None if there is no LedFx to ask."""
    now = datetime.datetime.now()
    choices = names_and_choices()
    private = PrivateValues(
        secret_settings(), lambda text: text in choices or is_public_text(text)
    )
    raw, stored = _stored_config(config_dir, private, may_migrate=running is None)
    if running is not None and running.config is not None:
        private.add_config(running.config)
        stored = _StoredConfig(running.config, Plain("loaded"))
    elif stored.config is not None:
        private.add_config(stored.config)
    private.add_config(raw)
    _add_other_configs(config_dir, private)
    _add_computer(config_dir, private)
    facts = Facts() if running is None else running
    for name in facts.sound_inputs:
        private.add_sound_input(name)

    log = read_log(Path(get_log_file_location(config_dir)))
    own = OwnTexts(
        (choice for choice in choices if re.fullmatch(r"\w+", choice)),
        names_of_plugins(),
    )
    cleaner = Cleaner(
        private,
        own,
        [
            *log.lines,
            *_texts_in(facts.about),
            *_texts_in(facts.lights),
            *_texts_in(stored.config),
        ],
    )
    about = {
        "made_at": Plain(now.isoformat(" ", "seconds")),
        "made_by": Plain("LedFx while it ran" if running else "the command"),
        **_about_this_installation(),
        "settings_file": stored.said,
        **facts.about,
    }
    finished = [
        PackedFile("about.json", _as_json(_cleaned(about, cleaner))),
        PackedFile(
            "lights.json",
            _as_json(
                _cleaned(facts.lights, cleaner)
                if running is not None
                else {"note": "LedFx did not run. settings.json has the stored lights."}
            ),
        ),
        PackedFile("settings.json", _settings_text(stored, cleaner)),
        PackedFile("ledfx.log", _log_text(log, cleaner, own)),
    ]
    checked: list[PackedFile] = []
    slipped = 0
    for file in finished:
        text, found = cleaner.still_private(file.text)
        slipped += found
        checked.append(PackedFile(file.name, text))
    if slipped:
        # A fault in LedFx, for its tests and developers. Not what it was.
        _LOGGER.warning("The last check of a support package found %s texts", slipped)
    files = (
        PackedFile("read-me.txt", _read_me(now, private, log, stored, slipped)),
        *checked,
    )
    return SupportPackage(
        f"ledfx-support-{now:%Y-%m-%d}.zip", files, _zipped(files, now)
    )


def _zipped(files: Iterable[PackedFile], now: datetime.datetime) -> bytes:
    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in files:
            entry = zipfile.ZipInfo(file.name, now.timetuple()[:6])
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o644 << 16
            archive.writestr(entry, file.text.encode("utf-8", "replace"))
    return zipped.getvalue()


# ---- what is private ----


def _stored_config(
    config_dir: str, private: PrivateValues, *, may_migrate: bool
) -> tuple[object, _StoredConfig]:
    """config.json as it is, and as this LedFx can show it. may_migrate: the steps
    from an older version write to the log, which is not for a running LedFx."""
    path = Path(config_dir, CONFIG_FILE_NAME)
    if not path.is_file():
        return None, _StoredConfig(None, Plain("missing"))
    try:
        text = path.read_bytes()[:_MOST_BYTES_OF_A_CONFIG].decode("utf-8", "replace")
    except OSError as error:
        reason = type(error).__name__
        return None, _StoredConfig(None, Plain(f"could not be read: {reason}"))
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as error:
        private.add_broken_config(text)
        return None, _StoredConfig(
            None, Plain(f"not valid JSON: line {error.lineno}, column {error.colno}")
        )
    except (ValueError, RecursionError):
        private.add_broken_config(text)
        return None, _StoredConfig(None, Plain("not valid JSON"))
    if not isinstance(raw, dict):
        private.add_broken_config(text)
        return raw, _StoredConfig(None, Plain("not a config of LedFx"))
    version = schema_version_on_disk(raw)
    said = f"schema version {version}, and this LedFx has {CURRENT_SCHEMA_VERSION}"
    if version < CURRENT_SCHEMA_VERSION:
        config = _migrated(raw, version) if may_migrate else None
        if config is None:
            return raw, _StoredConfig(None, Plain(said))
        return raw, _StoredConfig(config, Plain(said))
    strip_envelope(shown := dict(raw))
    return raw, _StoredConfig(shown, Plain(said))


def _migrated(raw: dict[str, object], version: int) -> Mapping[str, object] | None:
    disabled = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        config = run_migrations(raw, version)
        strip_envelope(config)
    except Exception:  # noqa: BLE001 - LedFx itself says at its start what is wrong
        return None
    finally:
        logging.disable(disabled)
    return config


def _add_other_configs(config_dir: str, private: PrivateValues) -> None:
    """The names and secrets of the backups, and of what LedFx put aside: a light that
    is gone can still be in the log."""
    folder = Path(config_dir)
    backups = sorted(folder.glob("config_backup_*.json"), key=_changed_at, reverse=True)
    others = [folder / QUARANTINE_FILE_NAME, folder / SILENCE_RECOVERY_FILE_NAME]
    for path in (*backups[:_MOST_BACKUPS], *others):
        try:
            text = path.read_bytes()[:_MOST_BYTES_OF_A_CONFIG].decode(
                "utf-8", "replace"
            )
        except OSError:
            continue
        try:
            private.add_config(json.loads(text))
        except (ValueError, RecursionError):
            private.add_broken_config(text)


def _changed_at(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _add_computer(config_dir: str, private: PrivateValues) -> None:
    folder = os.path.abspath(config_dir)
    home = os.path.expanduser("~")
    for path in (folder, home):
        if len(path) > 3:  # not "/" or "C:\\"
            private.word_for("Folder", path, path.replace("\\", "/"))
    users = [os.path.basename(home)]
    with suppress(Exception):  # it needs a user that the system knows
        users.append(getpass.getuser())
    for name in users:
        if name.casefold() not in _NAMES_OF_MANY:
            private.word_for("User", name)
    for computer in {socket.gethostname(), platform.node()}:
        if computer.casefold() not in _NAMES_OF_MANY | {"localhost"}:
            private.word_for("Computer", computer, computer.partition(".")[0])


# ---- the files ----


def _about_this_installation() -> dict[str, object]:
    return {
        "version": Plain(PROJECT_VERSION),
        "commit": Plain(_commit()),
        "release": is_release(),
        "installation": Plain(installation_kind()),
        "app": currently_frozen(),
        "container": runs_in_container(),
        "system": Plain(_system()),
        "python": Plain(platform.python_version()),
        "processors": os.cpu_count(),
        "memory_gb": _memory_gb(),
    }


def _system() -> str:
    """The system and its version. Not all of platform.platform(): somebody who builds
    a kernel gives it a name."""
    release = platform.version() if sys.platform == "win32" else platform.release()
    if sys.platform == "darwin":
        release = platform.mac_ver()[0]
    number = re.match(r"[\d.]+", release)
    said = [platform.system(), number[0] if number is not None else ""]
    with suppress(OSError):
        distribution = platform.freedesktop_os_release()
        if distribution["ID"] in _DISTRIBUTIONS:
            version = re.match(r"[\d.]+", distribution.get("VERSION_ID", ""))
            said += [distribution["ID"], version[0] if version is not None else ""]
    if "microsoft" in release.lower():
        said.append("WSL")
    if re.fullmatch(
        r"(?i)x86_64|amd64|x86|i[36]86|arm64|aarch64|armv\dl?",
        machine := platform.machine(),
    ):
        said.append(machine)
    return " ".join(part for part in said if part)


def _commit() -> str:
    commit = os.getenv("GITHUB_SHA", "")
    return commit if re.fullmatch(r"[0-9a-f]{7,40}", commit) else "unknown"


def _memory_gb() -> float | None:
    try:
        import psutil  # as in __main__, LedFx runs without it

        return round(psutil.virtual_memory().total / 1024**3, 1)
    except Exception:  # noqa: BLE001 - only nice to know
        return None


def _texts_in(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for key, one in value.items():
            yield str(key)
            yield from _texts_in(one)
    elif isinstance(value, (list, tuple)):
        for one in value:
            yield from _texts_in(one)


def _cleaned(value: object, cleaner: Cleaner) -> object:
    """Facts with their texts cleaned, but for those that are Plain. The names of the
    facts are LedFx's own."""
    if isinstance(value, Plain):
        return cleaner.own_text(str(value))
    if isinstance(value, str):
        return cleaner.value(value)
    if isinstance(value, Mapping):
        return {
            cleaner.own_text(str(key)): _cleaned(one, cleaner)
            for key, one in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_cleaned(one, cleaner) for one in value]
    if value is None or isinstance(value, bool | int | float):
        return value
    return LEFT_OUT


def _as_json(value: object) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def _settings_text(stored: _StoredConfig, cleaner: Cleaner) -> str:
    if stored.config is None:
        return _as_json({"note": f"No settings to show. config.json: {stored.said}"})
    return _as_json(SettingsShown(cleaner).config(stored.config))


def _log_text(log: ReadLog, cleaner: Cleaner, own: OwnTexts) -> str:
    return "\n".join([*clean_log(log.lines, cleaner, own), ""])


def _read_me(
    now: datetime.datetime,
    private: PrivateValues,
    log: ReadLog,
    stored: _StoredConfig,
    slipped: int,
) -> str:
    replaced = [
        f"  [{kind} 1] ...: {count}" for kind, count in private.counted().items()
    ]
    left_out = [
        "  passwords, keys, and the user names that belong to them",
        "  texts that you typed, titles of songs, and names of files",
        "  every other text that LedFx doesn't know to be its own",
    ]
    if log.of_older:
        left_out.append(
            f"  {log.of_older} lines of the log: a LedFx older than 3.0.0 wrote them, and"
            " that could write passwords there"
        )
    if log.not_read:
        left_out.append(
            f"  {log.not_read} files of the log, which LedFx could not read"
        )
    if stored.config is None:
        left_out.append(f"  the settings. config.json: {stored.said}")
    if slipped:
        left_out.append(f"  {slipped} more places, which only the last check found")
    return "\n".join(
        [
            "LedFx support package",
            f"Made on {now:%Y-%m-%d} by LedFx {PROJECT_VERSION}. LedFx sent it to nobody.",
            "",
            "LOOK THROUGH THE FILES BEFORE YOU POST THIS. Everybody can read what is on",
            "GitHub. LedFx takes out what it knows, but no program finds everything.",
            "",
            "The files",
            "  about.json     the version, the computer's system, and the sound",
            "  lights.json    the lights and devices, and what was wrong with them",
            "  settings.json  the settings",
            "  ledfx.log      what LedFx did, from old to new",
            "",
            "Replaced, the same one by the same word in every file. How many there are,",
            "also of those that are gone and only in a backup:",
            *(replaced or ["  nothing"]),
            "",
            f"Left out. Where something was, there is {LEFT_OUT}",
            *left_out,
            "",
            "Times are those of the computer's own clock.",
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
        _tell(f"There is no folder {config_dir}. Name LedFx's folder with --config")
        return 1
    # Only the devices, effects and integrations say what their settings are.
    from ledfx.api.v2.core.registry import load_plugin_registries

    logging.disable(logging.CRITICAL)  # a console shows what only LedFx's log is for
    try:
        load_plugin_registries()
        package = build(config_dir)
    finally:
        logging.disable(logging.NOTSET)
    try:
        path = _write_new(Path(folder), package)
    except OSError as error:
        _tell(f"LedFx can't write to {folder}: {error}")
        return 1
    _tell(
        f"The support package is {path}\n"
        "Look through the files in it before you post it: everybody can read them."
    )
    return 0


def _tell(text: str) -> None:
    """On the console, or in a window: a released LedFx for Windows has no console."""
    if sys.stdout is not None:
        # The path can have letters that a console of Windows doesn't.
        encoding = sys.stdout.encoding or "utf-8"
        print(text.encode(encoding, "backslashreplace").decode(encoding))
    elif sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, "LedFx", _INFORMATION)


def _write_new(folder: Path, package: SupportPackage) -> Path:
    """Writes the zip under a name that is free."""
    plain = Path(package.file_name)
    number = 1
    path = folder / plain
    while True:
        try:
            with path.open("xb") as file:
                file.write(package.zipped)
        except FileExistsError:
            number += 1
            path = folder / f"{plain.stem}-{number}{plain.suffix}"
        else:
            return path.absolute()
