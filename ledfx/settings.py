"""LedFx's own settings, and the one place that changes them."""

import asyncio
import ipaddress
import json
import logging
import os
from collections.abc import Mapping
from typing import TYPE_CHECKING, ClassVar, Literal, NamedTuple, get_args

from ledfx.audio_inputs import AudioInput
from ledfx.configuration.lenient import lenient_validate
from ledfx.configuration.migration_report import write_report
from ledfx.configuration.migrations import (
    CURRENT_SCHEMA_VERSION,
    run_migrations,
    schema_version_of,
    where_it_failed,
)
from ledfx.configuration.migrations.hubs import give_devices_hubs
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.migrations.song_moments import give_ledfx_the_song_moments
from ledfx.configuration.migrations.v2 import RUNTIME_ONLY_KEYS, strip_envelope
from ledfx.configuration.models import (
    RESTART_FIELDS,
    AudioConfig,
    LedFxConfig,
    MigrationReportFile,
    WledPreferences,
    replace_model,
)
from ledfx.configuration.permitted_keys import PERMITTED_KEYS
from ledfx.configuration.schema import without_v2_settings
from ledfx.configuration.store import new_config
from ledfx.effects.melbank import built_by_ledfx
from ledfx.errors import Invalid, LedFxError
from ledfx.events import BaseConfigUpdateEvent, Resource, ResourceChangedEvent
from ledfx.left_out_secrets import (
    SecretsToEnter,
    keep_known_bridges,
    leave_out_secrets,
    put_back_secrets,
)
from ledfx.loop_thread import assert_loop_thread
from ledfx.messages import Message, Told
from ledfx.power import RESTART_EXIT_CODE

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# The version whose step gives devices hubs (give_devices_hubs).
SCHEMA_VERSION_WITH_HUBS = 13
# And the one whose step takes the moments of songs out of the Spotify integration.
SCHEMA_VERSION_WITH_SONG_MOMENTS = 15

# Every name at the top of a config.json, of any version. The last ones are from before
# 2.0.58, when it had no version in it.
_CONFIG_NAMES = frozenset(
    {
        *LedFxConfig.model_fields,
        "schema_version",
        "configuration_version",
        *RUNTIME_ONLY_KEYS,
        "crossfade",
        "custom_presets",
        "default_presets",
        "displays",
        "fade",
    }
)
# Those that say little, as the files of many programs have them.
_COMMON_NAMES = frozenset({"audio", "host", "port"})
WRITE_FAILED = Message(
    "settings_not_written", "Could not write config.json; nothing was changed."
)


def _not_a_config() -> Invalid:
    return Invalid(
        Message(
            "imported_file_not_of_ledfx",
            "This isn't a LedFx settings file. Choose a file that LedFx exported, or a "
            "config.json.",
        ),
        with_ids="Imported config is not a LedFx config.",
    )


def _is_of_ledfx(file: Mapping[str, object]) -> bool:
    """Whether file is a config of LedFx, of whatever version. LedFx has always
    written all its settings, also those that nobody changed, so most names in the
    file are its own. Others can be there: from a later version, or by hand."""
    known = _CONFIG_NAMES & file.keys()
    return bool(known - _COMMON_NAMES) and len(known) > len(file) / 2


class ConfigNotWritten(LedFxError):
    """config.json could not be backed up or written: nothing was changed."""

    status: ClassVar[int] = 500
    problem: ClassVar[str] = "config-not-written"
    title: ClassVar[str] = "Config not written"


class ConfigNotLoaded(LedFxError):
    """LedFx could not load config.json, and runs on the default settings."""

    status: ClassVar[int] = 409
    problem: ClassVar[str] = "config-not-loaded"
    title: ClassVar[str] = "Config not loaded"


class MigrationFailed(Invalid):
    """An imported config could not be brought to this version's format. The
    detail does not quote the cause, which can hold a value of the file."""


# The settings that decide who may reach LedFx: the address it listens on (a
# name there is also one it answers to), and the websites and host names it
# accepts.
AccessSetting = Literal["host", "allowed_origins", "allowed_hosts", "allow_null_origin"]
ACCESS_SETTINGS: tuple[AccessSetting, ...] = get_args(AccessSetting)


class Imported(NamedTuple):
    """What an import did not take from the file, or could not find in it."""

    secrets_to_enter: list[SecretsToEnter]
    # The access settings in which the file differs from what LedFx kept.
    settings_kept: list[AccessSetting]


def _section(patch: Mapping[str, object], name: str) -> dict[str, object]:
    """What patch changes in one section, or {} when it leaves it alone."""
    return _object(patch.get(name, {}), name)


def _object(value: object, name: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise Invalid(
            Message("settings_not_an_object", "{name} must be a JSON object", name=name)
        )
    return dict(value)


def _chosen_input(audio: AudioConfig) -> tuple[int | None, str | None]:
    """What says which audio input is chosen: v1 sets the index, v2 the id."""
    return audio.audio_device, audio.audio_device_id


def _check_keys(section: Mapping[str, object], name: str) -> None:
    for key in section:
        if key not in PERMITTED_KEYS[name]:
            raise _unknown_setting(name, key)


def _unknown_setting(section: str, name: str) -> Invalid:
    return Invalid(
        Message(
            "setting_unknown",
            "Unknown/forbidden {section} config key: '{name}'",
            section=section,
            name=name,
        )
    )


class Settings:
    """Owns the settings that belong to no device, virtual or other thing:
    the top-level ones, and the audio, melbanks, silence_scene and
    wled_preferences sections. It also replaces the config as a whole."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        # The settings changed since LedFx started that need a restart, each
        # with the value it still runs with.
        self._runs_with: dict[str, object] = {}

    @property
    def stored(self) -> LedFxConfig:
        """The config as it is now, to read. Changes go through update."""
        return self._ledfx.config

    @property
    def safe_mode_reason(self) -> Told | None:
        """Why LedFx runs in safe mode, for people, or None when it doesn't."""
        store = self._ledfx.config_store
        return store.told or store.error

    @property
    def why_nothing_is_saved(self) -> Told | None:
        """The safe mode, or a save that failed, for people. None when changes are
        saved."""
        return self.safe_mode_reason or self._ledfx.config_store.not_saved

    @property
    def restart_required(self) -> bool:
        """Whether a setting differs from what LedFx runs with until it is
        restarted."""
        config = self._ledfx.config
        return any(
            getattr(config, name) != value for name, value in self._runs_with.items()
        )

    def update(
        self, patch: Mapping[str, object], *, audio_input: AudioInput | None = None
    ) -> set[str]:
        """Change the settings in patch, all or none, and save. A section
        ("audio": {...}) keeps the settings patch does not name. Returns the
        names of the top-level settings that changed. Loop only.

        audio_input is the input that patch's audio_device is the index of,
        as the caller found it: its name and id are stored, not looked up
        again by the index, which can name another input by then.

        A setting in RESTART_FIELDS takes effect at the next start of LedFx;
        this never restarts it. In safe mode the change is made, and not
        saved: a caller that must refuse then calls ensure_writable first.

        Raises Invalid for a setting that can't be changed, and
        ValidationError for a bad value."""
        assert_loop_thread(self._ledfx.loop)
        audio = _section(patch, "audio")
        silence_scene = _section(patch, "silence_scene")
        wled_preferences = _section(patch, "wled_preferences")
        melbanks = _section(patch, "melbanks")
        _check_keys(audio, "audio")
        _check_keys(silence_scene, "silence_scene")
        _check_keys(wled_preferences, "wled_preferences")
        _check_keys(melbanks, "melbanks")
        sections = ("audio", "silence_scene", "wled_preferences", "melbanks")
        top_level = {key: value for key, value in patch.items() if key not in sections}
        for key in top_level:
            if key not in PERMITTED_KEYS["core"] and key != "user_presets":
                raise _unknown_setting("core", key)

        config = self._ledfx.config
        # It has config's own values, lights and scenes too, as a copy of them all
        # takes long. So nothing here writes into a value: each is replaced whole.
        candidate = config.model_copy()
        rebuild_melbanks = False
        for key, value in top_level.items():
            setattr(candidate, key, value)
        if audio:
            if "audio_device" in audio:
                audio["audio_device_name"] = (
                    audio_input.full_name
                    if audio_input is not None
                    else self._device_name(audio["audio_device"])
                )
            candidate.audio = replace_model(config.audio, **audio)
            if "audio_device" in audio:
                # Not in audio, which v1's event of the change shows.
                candidate.audio = replace_model(
                    candidate.audio,
                    audio_device_id=(
                        audio_input.id
                        if audio_input is not None
                        else self._device_id(candidate.audio)
                    ),
                )
        if silence_scene:
            candidate.silence_scene = replace_model(
                config.silence_scene, **silence_scene
            )
        if wled_preferences:
            candidate.wled_preferences = _merged_wled_preferences(
                config.wled_preferences, wled_preferences
            )
        if melbanks:
            candidate.melbanks = replace_model(config.melbanks, **melbanks)
            # New highest frequencies: empty a collection that LedFx built, so
            # that the melbanks are built from them again. One that was sent
            # with them, or written by hand, stays.
            rebuild_melbanks = (
                candidate.melbanks.max_frequencies != config.melbanks.max_frequencies
                and "melbank_collection" not in patch
                and built_by_ledfx(config.melbank_collection)
            )
            if rebuild_melbanks:
                candidate.melbank_collection = []

        changed = {
            name
            for name in LedFxConfig.model_fields
            if getattr(candidate, name) != getattr(config, name)
        }
        previous = {name: getattr(config, name) for name in changed}
        input_chosen = _chosen_input(candidate.audio) != _chosen_input(config.audio)
        for name in changed:
            setattr(config, name, getattr(candidate, name))
        sent = dict(top_level)
        # v1's event of the change doesn't show v2's settings.
        if audio:
            sent["audio"] = without_v2_settings(audio)
        if silence_scene:
            sent["silence_scene"] = without_v2_settings(silence_scene)
        try:
            if input_chosen:
                self._ledfx.audio_service.let_portaudio_try_again()
            if audio:
                self._ledfx.audio_service.apply_audio_config(candidate.audio)
            if melbanks:
                self._ledfx.audio_service.apply_melbanks_config(candidate.melbanks)
            self._ledfx.events.fire_event(BaseConfigUpdateEvent(sent))
        except Exception:
            # The update fails, so none of it may stay (audio writes too).
            for name, value in previous.items():
                setattr(config, name, value)
            # The source took the refused settings, or has them queued.
            if audio:
                self._ledfx.audio_service.apply_audio_config(config.audio)
            if melbanks:
                self._ledfx.audio_service.apply_melbanks_config(config.melbanks)
            raise
        if input_chosen:
            # The source says it when it opens the input, and there may be none.
            self._ledfx.events.fire_event(
                ResourceChangedEvent(Resource.AUDIO_DEVICE, None)
            )
        for name in changed & RESTART_FIELDS:
            self._runs_with.setdefault(name, previous[name])
        if melbanks:
            # The melbanks were built again, from the stored melbank_collection.
            self._runs_with.pop("melbank_collection", None)
        # After the event: a listener that fails undoes the update.
        self._ledfx.config_store.request_save()
        if rebuild_melbanks:
            # Emptied here, not sent, and built again without a restart: v1
            # must not restart LedFx for it.
            changed.discard("melbank_collection")
        return changed

    def _device_name(self, device: object) -> str:
        """The name stored with an audio device's index."""
        if not isinstance(device, int):
            return ""
        return self._ledfx.audio_service.device_name(device)

    def _device_id(self, audio: AudioConfig) -> str | None:
        """The id stored with an audio device's index."""
        if audio.audio_device is None:
            return None
        return self._ledfx.audio_service.device_id(audio.audio_device)

    async def import_config(
        self, raw: object, *, take_access_settings: bool, any_object: bool = False
    ) -> Imported:
        """Replace the whole config with raw, a config LedFx exported, and
        restart LedFx. A config of an older version is migrated; a value that
        is not valid takes its default. What the migration changed is in a
        report of its own. Leaves safe mode. LedFx keeps its own crash_reports,
        and takes the file's instance_id, if it has one.

        LedFx keeps its own ACCESS_SETTINGS, and gets the secrets back that the
        export left out and it still has. When its own config did not load, it
        takes a host that is a loopback address. With take_access_settings it
        takes the file's settings, and no secret comes back: a website that the
        file lets in could read it.

        any_object is for v1, which has always taken any JSON object: what is not a
        config gives the defaults.

        Raises Invalid for what is not a config, or one of a newer version;
        MigrationFailed; ConfigNotWritten."""
        if not isinstance(raw, dict) or not (any_object or _is_of_ledfx(raw)):
            raise _not_a_config()
        # Lenient validation would drop a newer release's fields yet succeed.
        if schema_version_of(raw) > CURRENT_SCHEMA_VERSION:
            raise Invalid(
                Message(
                    "imported_file_too_new",
                    "This config is from a newer version of LedFx;"
                    " update LedFx to import it.",
                )
            )
        from_version = schema_version_of(raw)
        report = MigrationReport()
        # It names a report of the LedFx that the file comes from.
        raw.pop("migration_report", None)
        migrated = _migrated(raw, from_version, report)
        if from_version >= SCHEMA_VERSION_WITH_HUBS:
            # The step for them didn't run, but v1 exports devices without hubs.
            migrated = give_devices_hubs(migrated, report)
        if from_version >= SCHEMA_VERSION_WITH_SONG_MOMENTS:
            # v1 exports them as the triggers of a Spotify integration. That changes
            # nothing for people, so it isn't in the report.
            migrated = give_ledfx_the_song_moments(migrated, MigrationReport())
        strip_envelope(migrated)
        backup = await asyncio.to_thread(self._back_up, "IMPORT")
        report_file: MigrationReportFile | None = None
        if not report.is_empty:
            try:
                report_file = await asyncio.to_thread(
                    write_report,
                    self._ledfx.config_store.config_dir,
                    report,
                    from_version,
                    backup,
                )
            except (OSError, ValueError) as err:
                _LOGGER.exception("Could not write the migration report")
                raise ConfigNotWritten(WRITE_FAILED) from err
        # LedFx's own settings are read after the waits above: a request can
        # change them meanwhile.
        own = self._ledfx.config
        to_enter = put_back_secrets(
            migrated, LedFxConfig() if take_access_settings else own
        )
        keep_known_bridges(migrated, own)
        config = lenient_validate(
            LedFxConfig, migrated, "import", self._ledfx.config_store.quarantine
        )
        if config is None:
            raise _not_a_config()
        config.migration_report = report_file
        # A file, maybe someone else's, is no answer to what LedFx may send by itself.
        config.crash_reports = own.crash_reports
        config.check_for_updates = own.check_for_updates
        # A file with an id moves that LedFx here; one without can't name another.
        config.instance_id = config.instance_id or own.instance_id
        kept: list[AccessSetting] = []
        if not take_access_settings:
            # When config.json did not load, LedFx's own host is the default,
            # which listens on every address: a loopback one only narrows that.
            take_host = self._ledfx.config_store.on_defaults and _is_loopback(
                config.host
            )
            for name in ACCESS_SETTINGS:
                if name == "host" and take_host:
                    continue
                if name in migrated and getattr(config, name) != getattr(own, name):
                    kept.append(name)
                setattr(config, name, getattr(own, name))
        await self._replace(config)
        return Imported(to_enter, kept)

    def export(self, *, include_secrets: bool) -> dict[str, object]:
        """The whole config, as import_config takes it. Without its secrets,
        each device and integration says which were left out.

        Raises ConfigNotLoaded when LedFx runs on the default settings because
        config.json did not load: a file of those would pass for a backup."""
        if self._ledfx.config_store.on_defaults:
            raise ConfigNotLoaded(
                Message(
                    "settings_not_loaded",
                    "LedFx couldn't load config.json, so it's running with the default "
                    "settings and can't export yours. Copy config.json itself.",
                )
            )
        config: dict[str, object] = json.loads(self._ledfx.config_store.serialise())
        if not include_secrets:
            leave_out_secrets(config)
        return config

    async def reset(self) -> None:
        """Bring every setting back to what a new installation has, without any
        device, virtual or scene, and restart LedFx. It keeps its instance_id: whoever
        knows it by that finds it again. Leaves safe mode. Raises
        ConfigNotWritten."""
        await asyncio.to_thread(self._back_up, "DELETE")
        await self._replace(new_config(self._ledfx.config.instance_id))

    def _back_up(self, reason: str) -> str | None:
        """Copy config.json, and return the path of the copy, or None when
        there is nothing to copy. It waits for the disk."""
        store = self._ledfx.config_store
        if not os.path.exists(store.path):
            return None
        backup = store.backup(reason)
        # An unreadable config.json can't be copied (load already tried); an
        # import or a reset is how safe mode recovers from it, so go ahead.
        if backup is None and not store.unreadable:
            raise ConfigNotWritten(
                Message(
                    "settings_not_backed_up",
                    "Could not back up config.json; nothing was changed.",
                )
            )
        return backup

    async def _replace(self, config: LedFxConfig) -> None:
        """Write config to config.json and restart LedFx, which runs on the
        old config until then."""
        if not await self._ledfx.config_store.replace(config):
            raise ConfigNotWritten(WRITE_FAILED)
        self._ledfx.loop.call_soon_threadsafe(self._ledfx.stop, RESTART_EXIT_CODE)


def _is_loopback(host: str) -> bool:
    """Whether host is an address of this computer only, which LedFx can listen
    on. It can't on every way to write one in IPv6, such as ::ffff:127.0.0.1."""
    if host.lower() == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:  # another name
        return False
    if isinstance(address, ipaddress.IPv6Address):
        return address == ipaddress.IPv6Address("::1")
    return address.is_loopback


def _migrated(
    raw: dict[str, object], from_version: int, report: MigrationReport
) -> dict[str, object]:
    try:
        return run_migrations(raw, from_version, report)
    except Exception as err:
        _LOGGER.error("Could not migrate an imported config: %s", where_it_failed(err))
        raise MigrationFailed(
            Message(
                "imported_file_not_upgraded",
                "The config could not be migrated to this version of LedFx.",
            )
        ) from err


def _merged_wled_preferences(
    current: WledPreferences, sent: Mapping[str, object]
) -> WledPreferences:
    """current with sent merged in, two levels deep: a preference keeps the
    half (setting or user_enabled) that sent does not name."""
    stored = current.model_dump()
    merged = {
        name: {**stored.get(name, {}), **_object(value, name)}
        for name, value in sent.items()
    }
    return replace_model(current, **merged)
