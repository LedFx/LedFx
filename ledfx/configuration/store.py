"""ConfigStore: the only code that reads or writes config.json."""

import asyncio
import contextlib
import datetime
import errno
import glob
import json
import logging
import os
import shutil
import stat
import tempfile
import threading
from collections.abc import Callable, Collection, Generator, Iterable, Mapping
from pathlib import Path

from pydantic_core import PydanticSerializationError

from ledfx.configuration.half_emoji import json_dump
from ledfx.configuration.hubs import drop_if_unused, store_settings
from ledfx.configuration.lenient import lenient_validate
from ledfx.configuration.migration_report import write_report
from ledfx.configuration.migrations import (
    CURRENT_SCHEMA_VERSION,
    run_migrations,
    schema_version_on_disk,
    where_it_failed,
)
from ledfx.configuration.migrations.blender_parts import recovery_with_parts
from ledfx.configuration.migrations.effect_type_names import (
    recovery_with_new_type_names,
)
from ledfx.configuration.migrations.new_ids import recovery_with_new_ids
from ledfx.configuration.migrations.real_strobe import recovery_with_saved_trigger
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.migrations.v2 import strip_envelope
from ledfx.configuration.models import (
    AUDIO_OF_A_NEW_CONFIG,
    DeviceEntry,
    LedFxConfig,
    VirtualEntry,
)
from ledfx.consts import LEGACY_CONFIGURATION_VERSION, SILENCE_RECOVERY_FILE_NAME
from ledfx.fsutil import HALF_AN_EMOJI_AS_JSON, fsync_directory, write_atomically
from ledfx.loop_thread import assert_loop_thread, call_on_loop, on_loop_thread
from ledfx.messages import Message

_LOGGER = logging.getLogger(__name__)

CONFIG_FILE_NAME = "config.json"
_NOT_OF_LEDFX = Message(
    "settings_file_not_of_ledfx", "config.json isn't a LedFx settings file."
)
QUARANTINE_FILE_NAME = "config.quarantine.jsonl"
SAVE_DELAY_SECONDS = 1.0
# The least time from one save to the next, or to the next try after one that
# failed. While somebody moves a fader, a change is saved this late at most. Each
# save writes the whole file, which can be hundreds of KB: once a second, an
# automation that never rests would wear out a Raspberry Pi's SD card.
SECONDS_BETWEEN_SAVES = 5.0

BACKUP_REASONS = {
    "DECODE": "config.json is not valid JSON.",
    "OSERROR": "config.json could not be read.",
    "VERSION": "Upgrading config.json to a newer format.",
    "DOWNGRADE": "config.json was written by a newer LedFx.",
    "IMPORT": "Replacing config.json with an imported config.",
    "DELETE": "Resetting config.json to defaults.",
    "QUARANTINE": "Removing invalid entries from config.json.",
}


def new_config(instance_id: str = "") -> LedFxConfig:
    """What LedFx starts with when it has no config, or loses it. API v1 shows the
    model's defaults and is frozen, so one that is better by now is given here, and to
    whoever updates by a migration."""
    return LedFxConfig(
        instance_id=instance_id,
        flush_on_deactivate=True,
        audio=AUDIO_OF_A_NEW_CONFIG,
    )


def _newest_backup_if_same(config_dir: str, reason: str) -> str | None:
    """The newest backup made for reason, if it holds what config.json does."""
    # The names hold the time, so they sort from old to new.
    prefix = os.path.join(glob.escape(config_dir), f"config_backup_{reason}_")
    newest = max(glob.glob(f"{prefix}*.json"), default=None)
    if newest is None:
        return None
    try:
        # Read both every time: filecmp.cmp caches its answer by size and file
        # time, and Windows can give two quick writes the same time.
        config = Path(config_dir, CONFIG_FILE_NAME).read_bytes()
        return newest if Path(newest).read_bytes() == config else None
    except OSError:  # one of them can't be read: make a new backup
        return None


def _copy_to_a_new_file(source: str, base: str) -> str:
    """Copy source to base.json, or to base_1.json and so on if that exists.

    Two backups can be made at the same time in worker threads: mode "x" lets
    only one of them have a name."""
    dest = f"{base}.json"
    suffix = 1
    with open(source, "rb") as config:
        while True:
            try:
                with open(dest, "xb") as backup:
                    shutil.copyfileobj(config, backup)
                return dest
            except FileExistsError:
                dest = f"{base}_{suffix}.json"
                suffix += 1


def _move_to_a_free_name(source: str, base: str) -> str:
    """Move source to base.json, or to base_1.json and so on if that exists.
    For the start, before any other thread makes backups."""
    dest = f"{base}.json"
    suffix = 1
    while os.path.exists(dest):
        dest = f"{base}_{suffix}.json"
        suffix += 1
    try:
        os.replace(source, dest)
    except OSError:
        shutil.copyfile(source, dest)
    return dest


def backup_config_file(config_dir: str, reason: str, move: bool = False) -> str | None:
    """Copy (or move) config.json to a collision-proof backup; return its path.

    No second copy is made of the same content for the same reason: a config
    that can't be loaded would otherwise get one at every start."""
    source = os.path.join(config_dir, CONFIG_FILE_NAME)
    if not os.path.exists(source):
        return None
    if not move:
        existing = _newest_backup_if_same(config_dir, reason)
        if existing is not None:
            _LOGGER.warning(
                "%s It is backed up already: %s",
                BACKUP_REASONS.get(reason, ""),
                existing,
            )
            return existing
    stamp = datetime.datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    base = os.path.join(config_dir, f"config_backup_{reason}_{stamp}")
    try:
        if move:
            dest = _move_to_a_free_name(source, base)
        else:
            dest = _copy_to_a_new_file(source, base)
        # The backup must outlive a crash during the write that follows it.
        # r+b: Windows can only fsync a writable handle.
        with open(dest, "r+b") as file:
            os.fsync(file.fileno())
        fsync_directory(config_dir)
    except OSError as err:
        # An unreadable config.json must not crash startup (safe mode backs it up).
        _LOGGER.error("Could not back up config.json: %s", err)
        return None
    _LOGGER.warning("%s Backup created: %s", BACKUP_REASONS.get(reason, ""), dest)
    return dest


class _OpenTransaction:
    """The transaction in progress (see ConfigStore.transaction): the
    virtual entries it covers, each with a deep copy of its contents as
    they were when the transaction first named it."""

    def __init__(self) -> None:
        # The thread that opened it: only its save requests wait for the end.
        self.thread_id = threading.get_ident()
        self._entries: list[VirtualEntry] = []
        self._copies: list[VirtualEntry] = []

    def remember(self, entry: VirtualEntry) -> None:
        """Copy entry's contents, unless it is already remembered."""
        if any(remembered is entry for remembered in self._entries):
            return
        self._entries.append(entry)
        self._copies.append(entry.model_copy(deep=True))

    def put_back(self) -> None:
        """Give every remembered entry its copied contents, in place."""
        for entry, copy in zip(self._entries, self._copies, strict=True):
            _put_back_fields(entry, copy)


def _is_a_virtual_entry(path: str) -> bool:
    """Whether a quarantine record's path is a whole virtual: "virtuals.3"."""
    section, _, index = path.partition(".")
    return section == "virtuals" and index.isdigit()


def _put_back_fields(entry: VirtualEntry, copy: VirtualEntry) -> None:
    """Give entry the contents of copy, keeping entry the same object.

    Each field that differs gets its old value back; the others keep their
    objects (a Virtual shares its config object with its entry). Values
    are written past validate_assignment: they were valid when copied, and
    validation could refuse or rebuild what an older LedFx stored.
    """
    for name in type(entry).model_fields:
        old_value = copy.__dict__[name]
        if entry.__dict__[name] != old_value:
            entry.__dict__[name] = old_value
    object.__setattr__(entry, "__pydantic_extra__", copy.__pydantic_extra__)
    object.__setattr__(entry, "__pydantic_fields_set__", copy.__pydantic_fields_set__)


class ConfigStore:
    """Owns config.json: load -> migrate -> validate, and atomic saves."""

    def __init__(self, config_dir: str, data: LedFxConfig) -> None:
        self.config_dir = config_dir
        self.data = data
        # Why nothing is saved, or None: as the log and v1 say it, and as v2
        # tells people.
        self.error: str | None = None
        self.told: Message | None = None
        # config.json exists but could not be read at load (OSERROR safe mode).
        self.unreadable = False
        # data is the default config, as config.json did not load.
        self.on_defaults = False
        # data is a config that LedFx runs on only after a restart (see
        # replace), so nothing of what runs now belongs in it.
        self.replaced = False
        self.quarantined = 0  # records written; load() saves the repaired data
        self.quarantine_failed = False  # a dropped value has no record on disk
        # Why the last save failed, or None. Unlike in safe mode, LedFx still takes
        # changes, and tries again until a save works.
        self.not_saved: Message | None = None
        self._tell_not_saved: Callable[[], None] | None = None
        self._blocked_logged = False
        self._write_lock = threading.Lock()
        self._lock = asyncio.Lock()  # replace(); binds a loop on first wait
        self._seq = 0
        self._written_seq = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._save_handle: asyncio.TimerHandle | None = None
        self._last_save_began = float("-inf")  # in the loop's time
        self._held = False  # see hold_saves
        self._asked_while_held = False
        self._open_transaction: _OpenTransaction | None = None

    @property
    def path(self) -> str:
        return os.path.join(self.config_dir, CONFIG_FILE_NAME)

    @property
    def read_only(self) -> bool:
        """True in safe mode: changes are kept in memory but never saved."""
        return self.error is not None

    # ---- loading -------------------------------------------------------
    @classmethod
    def load(cls, config_dir: str) -> "ConfigStore":
        os.makedirs(config_dir, exist_ok=True)
        store = cls(config_dir, new_config())
        if not os.path.isfile(store.path):
            store.save_now()
            return store
        try:
            with open(store.path, encoding="utf-8") as file:
                raw = json.load(file)
        except json.JSONDecodeError as err:
            if err.doc.strip():
                told = Message(
                    "settings_file_has_mistake",
                    "config.json has a mistake on line {line}.",
                    line=err.lineno,
                )
            else:
                told = Message("settings_file_empty", "config.json is empty.")
            store._enter_safe_mode(
                "DECODE", f"config.json is not valid JSON: {err}", told
            )
            return store
        except ValueError as err:
            store._enter_safe_mode(
                "DECODE",
                f"config.json is not valid JSON: {err}",
                Message("settings_file_damaged", "config.json is damaged."),
            )
            return store
        except OSError as err:
            store.unreadable = True
            store._enter_safe_mode(
                "OSERROR",
                f"config.json could not be read: {err}",
                Message(
                    "settings_file_not_opened", "LedFx could not open config.json."
                ),
            )
            return store
        if not isinstance(raw, dict):
            store._enter_safe_mode(
                "DECODE",
                "config.json is not valid JSON: top level is not a JSON object",
                _NOT_OF_LEDFX,
            )
            return store

        version = schema_version_on_disk(raw)
        migrated = False
        backup_failed = False
        backup: str | None = None
        report = MigrationReport()
        if version > CURRENT_SCHEMA_VERSION:
            backup_failed = store.backup("DOWNGRADE") is None
        elif version < CURRENT_SCHEMA_VERSION:
            backup = store.backup("VERSION")
            backup_failed = backup is None
            try:
                raw = run_migrations(raw, version, report)
            except Exception as err:  # noqa: BLE001 - nothing may reach disk after a failed migration
                store._enter_safe_mode(
                    None,
                    f"config.json could not be migrated: {where_it_failed(err)}",
                    Message(
                        "settings_file_not_upgraded",
                        "LedFx couldn't update config.json to this version.",
                    ),
                )
                return store
            migrated = True
        if backup_failed:
            # Keep the data in memory, but never overwrite the only copy.
            store._save_nothing(
                "config.json could not be backed up before upgrading; "
                "changes will not be saved",
                Message(
                    "settings_file_not_backed_up",
                    "LedFx couldn't back up config.json before the upgrade, so it "
                    "won't save any changes.",
                ),
            )
        strip_envelope(raw)
        config = lenient_validate(LedFxConfig, raw, "", store.quarantine)
        if config is None:
            store._enter_safe_mode(
                None, "config.json is not a LedFx config", _NOT_OF_LEDFX
            )
            return store
        store.data = config
        if migrated and not backup_failed:
            store._store_beside_config(report, version, backup)
        # No VERSION/DOWNGRADE backup was taken, and the rewrite below drops the
        # invalid entries; keep the original file first. That includes values
        # whose quarantine record could not be written: the file is then their
        # only copy.
        dropped = store.quarantined or store.quarantine_failed
        if (
            dropped
            and version == CURRENT_SCHEMA_VERSION
            and store.backup("QUARANTINE") is None
        ):
            store._save_nothing(
                "config.json could not be backed up before removing invalid "
                "entries; changes will not be saved",
                Message(
                    "settings_file_not_backed_up_for_repair",
                    "LedFx couldn't back up config.json before removing invalid "
                    "entries, so it won't save any changes.",
                ),
            )
        if migrated or dropped:
            store.save_now()  # persist the defaulted values, not the bad ones
        return store

    def _save_nothing(self, error: str, told: Message) -> None:
        """From now on, changes are kept in memory only."""
        self.error, self.told = error, told
        _LOGGER.error("%s", error)

    def _enter_safe_mode(self, reason: str | None, message: str, told: Message) -> None:
        if reason is not None:
            self.backup(reason)
        self.data = new_config()
        self.on_defaults = True
        self.error, self.told = message, told
        _LOGGER.error(
            "%s LedFx is running on default settings and will not save until "
            "a config is imported or the config is reset.",
            message,
        )

    def _store_beside_config(
        self, report: MigrationReport, from_version: int, backup: str | None
    ) -> None:
        """Write the report of the migration at load, if it has one, and
        migrate the silence scene's file too. Without them on disk, config.json
        must not change either: the next start migrates it again, to the same
        ids."""
        try:
            if not report.is_empty:
                self.data.migration_report = write_report(
                    self.config_dir, report, from_version, backup
                )
            self._migrate_silence_recovery(report)
        except (OSError, ValueError) as err:
            self._save_nothing(
                f"The files of the config upgrade could not be written ({err}); "
                "changes will not be saved",
                Message(
                    "upgrade_files_not_written",
                    "LedFx couldn't write the upgrade files, so it won't save any "
                    "changes.",
                ),
            )

    def _migrate_silence_recovery(self, report: MigrationReport) -> None:
        """A file that can't be read stays, for SilenceSceneController to
        report."""
        path = os.path.join(self.config_dir, SILENCE_RECOVERY_FILE_NAME)
        try:
            with open(path, encoding="utf-8") as file:
                snapshot = json.load(file)
        except (FileNotFoundError, ValueError):
            return
        migrated = recovery_with_new_type_names(
            recovery_with_saved_trigger(recovery_with_new_ids(snapshot, report.ids))
        )
        turns = {str(light.id): light.config.rotate for light in self.data.virtuals}
        migrated = recovery_with_parts(migrated, report.gone_lights, turns)
        if migrated != snapshot:
            write_atomically(path, json.dumps(migrated, separators=(",", ":")))

    # ---- side files ----------------------------------------------------
    def backup(self, reason: str) -> str | None:
        """Copy config.json beside itself, and return the copy's path or, when
        that failed, None. Safe from any thread."""
        return backup_config_file(self.config_dir, reason)

    def quarantine(self, path: str, value: object, errors: list[str]) -> None:
        assert_loop_thread(self._loop)
        found = f"{path}: {'; '.join(errors)}"
        # Both name keys, which can hold a line break; repr escapes it.
        _LOGGER.warning("Quarantined invalid config at %s", repr(found)[1:-1])
        record = {
            "time": datetime.datetime.now().astimezone().isoformat(),
            "path": path,
            "value": value,
            "errors": errors,
        }
        try:
            with open(
                os.path.join(self.config_dir, QUARANTINE_FILE_NAME),
                "a",
                encoding="utf-8",
                errors=HALF_AN_EMOJI_AS_JSON,
            ) as file:
                file.write(json.dumps(record, ensure_ascii=False, default=repr) + "\n")
        except OSError as err:
            self.quarantine_failed = True
            _LOGGER.error("Could not write quarantine record: %s", err)
            return
        self.quarantined += 1

    def devices_of_quarantined_virtuals(self) -> set[str]:
        """The ids of the devices whose own virtual is in the quarantine file,
        put there at this load or an earlier one. Raises OSError when the
        file can't be read."""
        try:
            with open(
                os.path.join(self.config_dir, QUARANTINE_FILE_NAME),
                # The user may have saved it with a byte order mark.
                encoding="utf-8-sig",
                errors="replace",
            ) as file:
                lines = file.readlines()
        except FileNotFoundError:
            return set()
        device_ids: set[str] = set()
        for line in lines:
            try:
                record = json.loads(line)
            except ValueError:  # a line the user edited
                continue
            match record:
                case {
                    "path": str() as path,
                    "value": {"is_device": str() as device_id},
                } if _is_a_virtual_entry(path):
                    device_ids.add(device_id)
        return device_ids

    # ---- saving --------------------------------------------------------
    def serialise(self) -> str:
        """The text of config.json. Nothing else runs on the loop meanwhile, and no
        light is drawn, so pydantic writes it straight from the models: with some MB of
        settings, dicts and then json would take 1.5 to 5 times as long."""
        try:
            # It writes NaN as null, but no number of the settings can be one.
            settings = self.data.model_dump_json(indent=4)
        except PydanticSerializationError:  # a text in it holds half an emoji
            settings = json.dumps(json_dump(self.data), ensure_ascii=False, indent=4)
        versions = json.dumps(
            {
                "schema_version": CURRENT_SCHEMA_VERSION,
                "configuration_version": LEGACY_CONFIGURATION_VERSION,
            },
            indent=4,
        )
        # One object of the two: the versions come after the last setting.
        return settings.removesuffix("\n}") + "," + versions.removeprefix("{")

    def _blocked(self) -> bool:
        if self.error is None:
            return False
        if not self._blocked_logged:
            self._blocked_logged = True
            _LOGGER.error("Config change not saved: %s", self.error)
        return True

    def _next_text(self) -> tuple[int, str]:
        self._seq += 1
        return self._seq, self.serialise()

    def _write(self, seq: int, text: str) -> None:
        """Atomically replace config.json; skip writes older than one already done."""
        with self._write_lock:
            if seq < self._written_seq:
                return
            fd, tmp = tempfile.mkstemp(
                dir=self.config_dir, prefix=".config.", suffix=".tmp"
            )
            try:
                with os.fdopen(
                    fd, "w", encoding="utf-8", errors=HALF_AN_EMOJI_AS_JSON
                ) as file:
                    file.write(text)
                    file.flush()
                    os.fsync(file.fileno())
                # mkstemp creates 0600; keep the existing mode (or the usual 0644),
                # plus owner read, so replacing an unreadable file fixes it.
                if os.path.exists(self.path):
                    mode = stat.S_IMODE(os.stat(self.path).st_mode) | stat.S_IRUSR
                    os.chmod(tmp, mode)
                else:
                    os.chmod(tmp, 0o644)
                os.replace(tmp, self.path)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
                raise
            # Persist the rename itself; a failure here doesn't undo the write.
            fsync_directory(self.config_dir)
            self._written_seq = seq
            self._set_not_saved(None)

    def save_now(self) -> bool:
        """Write synchronously. Returns False if blocked by safe mode or on error."""
        assert_loop_thread(self._loop)
        if self._held or self._blocked():
            return False
        self._cancel_pending()
        try:
            self._write(*self._next_text())
        except (OSError, TypeError, ValueError) as err:
            self._save_failed(err)
            return False
        return True

    def _cancel_pending(self) -> None:
        if self._save_handle is not None:
            self._save_handle.cancel()
            self._save_handle = None

    # ---- loop integration ------------------------------------------------
    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def hold_saves(self) -> None:
        """Write nothing until release_saves. Another LedFx may run with this
        folder, and have saved changes since this one read config.json. Loop only.

        Only request_save is remembered meanwhile. save_now and flush refuse: LedFx
        calls them when it stops, and for an import or a reset, which says so."""
        assert_loop_thread(self._loop)
        self._held = True

    def release_saves(self) -> None:
        """Save again, and what was asked for meanwhile. Loop only."""
        assert_loop_thread(self._loop)
        self._held = False
        if self._asked_while_held or self.not_saved is not None:
            self._asked_while_held = False
            self.request_save()

    def when_not_saved_changes(self, listener: Callable[[], None]) -> None:
        """Call listener when not_saved is another. This is loop only, but listener is
        called from any thread."""
        assert_loop_thread(self._loop)
        self._tell_not_saved = listener

    def _set_not_saved(self, not_saved: Message | None) -> None:
        if not_saved == self.not_saved:
            return
        self.not_saved = not_saved
        if self._tell_not_saved is not None:
            self._tell_not_saved()

    def request_save(self) -> None:
        """Save soon, together with the changes until then. Safe to call from any
        thread.

        Inside a transaction, a request from its own thread waits for the
        transaction's end, which saves once (or, on a failure, not at all).
        """
        open_transaction = self._open_transaction
        if (
            open_transaction is not None
            and open_transaction.thread_id == threading.get_ident()
        ):
            return
        loop = self._loop
        if loop is None or not loop.is_running():
            self.save_now()
            return
        if not on_loop_thread(loop):
            if not call_on_loop(loop, self.request_save):
                self.save_now()  # LedFx stopped just now
            return
        if not self._blocked():
            self._start_save_timer(loop)

    def _start_save_timer(self, loop: asyncio.AbstractEventLoop) -> None:
        """A timer that runs already stays as it is: started again with each change,
        it would never end while changes keep coming."""
        if self._save_handle is None:
            self._save_handle = loop.call_at(
                max(
                    loop.time() + SAVE_DELAY_SECONDS,
                    self._last_save_began + SECONDS_BETWEEN_SAVES,
                ),
                self._save_later,
                loop,
            )

    def _save_later(self, loop: asyncio.AbstractEventLoop) -> None:
        self._save_handle = None
        if self._held:
            self._asked_while_held = True
            return
        if self._blocked():
            return
        self._last_save_began = loop.time()
        try:
            seq, text = self._next_text()  # serialise on the loop: data is consistent
        except (TypeError, ValueError) as err:
            self._save_failed(err)
            self._start_save_timer(loop)
            return
        future = loop.run_in_executor(None, self._write, seq, text)
        future.add_done_callback(self._try_again_if_it_failed)

    def _try_again_if_it_failed(self, write: "asyncio.Future[None]") -> None:
        if write.cancelled():
            return
        error = write.exception()
        if error is not None:
            self._save_failed(error)
            self._start_save_timer(write.get_loop())

    def _save_failed(self, err: BaseException) -> None:
        # A read-only config dir fails every save; log it once at error, then
        # at debug until a save succeeds.
        level = logging.ERROR if self.not_saved is None else logging.DEBUG
        _LOGGER.log(level, "Failed to save config.json: %s", err)
        if isinstance(err, OSError) and err.errno == errno.ENOSPC:
            self._set_not_saved(
                Message(
                    "changes_not_saved_disk_full",
                    "The disk is full, so LedFx can't save your changes. It will save "
                    "them once there's space.",
                )
            )
        else:
            self._set_not_saved(
                Message(
                    "changes_not_saved",
                    "LedFx can't save your changes to config.json. It keeps trying, "
                    "and the log explains why.",
                )
            )

    async def flush(self) -> bool:
        """Write any pending change now and wait for it. False if blocked or failed."""
        if self._held or self._blocked():
            return False
        self._cancel_pending()
        loop = asyncio.get_running_loop()
        try:
            seq, text = self._next_text()
            await loop.run_in_executor(None, self._write, seq, text)
        except (OSError, TypeError, ValueError) as err:
            self._save_failed(err)
            self._start_save_timer(loop)
            return False
        return True

    def flush_sync(self) -> None:
        """Shutdown path: cancel the timer and write synchronously."""
        assert_loop_thread(self._loop)
        self.save_now()

    async def replace(self, data: LedFxConfig) -> bool:
        """Swap in a whole new config (import/reset), leave safe mode, write now.

        On a failed write the previous data and safe-mode state are restored,
        so memory never holds a config that is not on disk. Returns success.
        """
        async with self._lock:
            before = (self.data, self.error, self.told)
            flags_before = (self._blocked_logged, self.replaced)
            # First: a device's thread can ask in between.
            self.replaced = True
            self.data = data
            self.error = self.told = None
            self._blocked_logged = False
            if await self.flush():
                self.on_defaults = False
                return True
            self.data, self.error, self.told = before
            self._blocked_logged, self.replaced = flags_before
            return False

    @contextlib.contextmanager
    def transaction(self, *, virtuals: Iterable[str]) -> Generator[None, None, None]:
        """For changes to the named virtuals' stored entries that must land
        together: all of them or none.

        On entry, each named virtual entry that exists is deep-copied. If
        the block raises (any BaseException), each of those entries gets
        its fields back from the copy, in place (the same VirtualEntry
        object), and the error propagates; nothing is saved. When the
        block ends normally, one save is requested; request_save() calls
        made inside the block on this thread wait for it, so nothing half
        done is written.

        Only the named entries are undone. Everything else in the config,
        other virtuals' entries and device entries included, is left as it
        is, so a save another thread makes meanwhile (a device storing
        values it discovered) is never rolled back. Adding or removing
        entries is not undone either; nor is runtime state (running
        effects, Virtual objects), which the caller undoes itself.

        A transaction opened inside another joins it: only the outermost
        one restores and saves. Entries the inner one names that the outer
        one does not are copied when the inner one opens, and restored only
        if the outer block fails, as are the inner block's other changes.

        The block must not await and must run on the event loop thread
        (with no loop running, the thread that owns the store): while the
        store's loop runs, opening one on another thread raises
        RuntimeError before the block runs. It takes no lock, so it does not
        keep other writers out. A transaction opened on another thread while
        one is open raises RuntimeError.
        """
        assert_loop_thread(self._loop)
        named_entries: list[VirtualEntry] = []
        for virtual_id in virtuals:
            entry = self.virtual_entry(virtual_id)
            if entry is not None:
                named_entries.append(entry)
        open_transaction = self._open_transaction
        if open_transaction is not None:
            if open_transaction.thread_id != threading.get_ident():
                raise RuntimeError("A config transaction is open on another thread")
            for entry in named_entries:
                open_transaction.remember(entry)
            yield
            return
        transaction = _OpenTransaction()
        for entry in named_entries:
            transaction.remember(entry)
        self._open_transaction = transaction
        try:
            yield
        except BaseException:
            transaction.put_back()
            raise
        finally:
            self._open_transaction = None
        self.request_save()

    # ---- adding entries --------------------------------------------------
    def add_device(self, entry: DeviceEntry) -> None:
        """Store a new device's entry, and ask for a save. One that names no hub has
        all its settings: what a hub has of them goes to its hub. The save is
        debounced, so the entries one add makes are written together.
        Loop only (with no loop running, the thread that owns the store)."""
        assert_loop_thread(self._loop)
        self.data.devices.append(entry)
        if entry.hub_id is None:
            store_settings(self.data, entry, entry.config)
        self.request_save()

    def store_device_settings(
        self, device_id: str, settings: Mapping[str, object]
    ) -> None:
        """Store all settings of a device that has an entry, and ask for a save.
        With another address or login it gets another hub. Nothing once the config
        was replaced: what runs now has no say in the new one. Loop only."""
        assert_loop_thread(self._loop)
        entry = self.device_entry(device_id)
        if entry is not None and not self.replaced:
            store_settings(self.data, entry, settings)
            self.request_save()

    def remove_device(self, device_id: str) -> None:
        """Remove a device's entry. Its hub stays. The caller asks for a save.
        Loop only."""
        assert_loop_thread(self._loop)
        self.data.devices = [
            entry for entry in self.data.devices if entry.id != device_id
        ]

    def drop_unused_hubs(self, hub_ids: Collection[str]) -> None:
        """Remove those of these hubs that no device is behind. Asks for a save when
        there are any. Loop only."""
        assert_loop_thread(self._loop)
        before = self.data.hubs
        for hub_id in hub_ids:
            drop_if_unused(self.data, hub_id)
        if len(self.data.hubs) != len(before):
            self.request_save()

    def add_virtual(self, entry: VirtualEntry) -> None:
        """Store a new virtual's entry, and ask for a save, as add_device.
        Loop only."""
        assert_loop_thread(self._loop)
        self.data.virtuals.append(entry)
        self.request_save()

    # ---- lookups ---------------------------------------------------------
    def device_entry(self, id: str) -> DeviceEntry | None:
        return next((e for e in self.data.devices if e.id == id), None)

    def virtual_entry(self, id: str) -> VirtualEntry | None:
        # ponytail: linear scan; index by id if virtual counts reach the thousands
        return next((e for e in self.data.virtuals if e.id == id), None)
