"""LedFx's own settings, and the one place that changes them."""

import logging
import os
import traceback
from collections.abc import Mapping
from typing import TYPE_CHECKING, ClassVar

from ledfx.configuration.lenient import lenient_validate
from ledfx.configuration.migrations import (
    CURRENT_SCHEMA_VERSION,
    run_migrations,
    schema_version_of,
)
from ledfx.configuration.migrations.v2 import strip_envelope
from ledfx.configuration.models import (
    LedFxConfig,
    WledPreferences,
    replace_model,
)
from ledfx.configuration.permitted_keys import PERMITTED_KEYS
from ledfx.errors import Invalid, LedFxError
from ledfx.events import BaseConfigUpdateEvent

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

RESTART_EXIT_CODE = 4
NOT_A_CONFIG = "Imported config is not a LedFx config."


class ConfigNotWritten(LedFxError):
    """config.json could not be backed up or written: nothing was changed."""

    status: ClassVar[int] = 500
    problem: ClassVar[str] = "config-not-written"
    title: ClassVar[str] = "Config not written"


class MigrationFailed(Invalid):
    """An imported config could not be brought to this version's format. The
    detail does not quote the cause, which can hold a value of the file."""


def _section(patch: Mapping[str, object], name: str) -> dict[str, object]:
    """What patch changes in one section, or {} when it leaves it alone."""
    return _object(patch.get(name, {}), name)


def _object(value: object, name: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise Invalid(f"{name} must be a JSON object")
    return dict(value)


def _check_keys(section: Mapping[str, object], name: str) -> None:
    for key in section:
        if key not in PERMITTED_KEYS[name]:
            raise Invalid(f"Unknown/forbidden {name} config key: '{key}'")


class Settings:
    """Owns the settings that belong to no device, virtual or other thing:
    the top-level ones, and the audio, melbanks, silence_scene and
    wled_preferences sections. It also replaces the config as a whole."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx

    def update(self, patch: Mapping[str, object]) -> set[str]:
        """Change the settings in patch, all or none, and save. A section
        ("audio": {...}) keeps the settings patch does not name. Returns the
        names of the top-level settings that changed. Loop only.

        A setting in RESTART_FIELDS takes effect at the next start of LedFx;
        this never restarts it. In safe mode the change is made, and not
        saved: a caller that must refuse then calls ensure_writable first.

        Raises Invalid for a setting that can't be changed, and
        ValidationError for a bad value."""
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
                raise Invalid(f"Unknown/forbidden core config key: '{key}'")

        config = self._ledfx.config
        candidate = config.model_copy(deep=True)
        for key, value in top_level.items():
            setattr(candidate, key, value)
        if audio:
            if "audio_device" in audio:
                audio["audio_device_name"] = self._device_name(audio["audio_device"])
            candidate.audio = replace_model(config.audio, **audio)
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

        changed = {
            name
            for name in LedFxConfig.model_fields
            if getattr(candidate, name) != getattr(config, name)
        }
        previous = {name: getattr(config, name) for name in changed}
        for name in changed:
            setattr(config, name, getattr(candidate, name))
        sent = dict(top_level)
        if audio:
            sent["audio"] = audio
        if silence_scene:
            sent["silence_scene"] = silence_scene
        try:
            if audio:
                self._ledfx.audio_service.apply_audio_config(candidate.audio)
            if melbanks:
                self._ledfx.audio_service.apply_melbanks_config(candidate.melbanks)
            self._ledfx.events.fire_event(BaseConfigUpdateEvent(sent))
        except Exception:
            # The update fails, so none of it may stay (audio writes too).
            for name, value in previous.items():
                setattr(config, name, value)
            raise
        # After the event: a listener that fails undoes the update.
        self._ledfx.config_store.request_save()
        return changed

    def _device_name(self, device: object) -> str:
        """The name stored with an audio device's index."""
        if not isinstance(device, int):
            return ""
        return self._ledfx.audio_service.device_name(device)

    async def import_config(self, raw: object) -> None:
        """Replace the whole config with raw, a config LedFx exported, and
        restart LedFx. A config of an older version is migrated; a value that
        is not valid takes its default. Leaves safe mode.

        Raises Invalid for what is not a config, or one of a newer version;
        MigrationFailed; ConfigNotWritten."""
        if not isinstance(raw, dict):
            raise Invalid(NOT_A_CONFIG)
        # Lenient validation would drop a newer release's fields yet succeed.
        if schema_version_of(raw) > CURRENT_SCHEMA_VERSION:
            raise Invalid(
                "This config is from a newer version of LedFx;"
                " update LedFx to import it."
            )
        migrated = _migrated(raw)
        strip_envelope(migrated)
        config = lenient_validate(
            LedFxConfig, migrated, "import", self._ledfx.config_store.quarantine
        )
        if config is None:
            raise Invalid(NOT_A_CONFIG)
        await self._replace(config, "IMPORT")

    async def reset(self) -> None:
        """Bring every setting back to its default, without any device,
        virtual or scene, and restart LedFx. Leaves safe mode. Raises
        ConfigNotWritten."""
        await self._replace(LedFxConfig(), "DELETE")

    async def _replace(self, config: LedFxConfig, backup_reason: str) -> None:
        """Back up config.json, write config in its place and restart LedFx,
        which runs on the old config until then."""
        store = self._ledfx.config_store
        # An unreadable config.json can't be copied (load already tried); an
        # import or a reset is how safe mode recovers from it, so go ahead.
        if (
            os.path.exists(store.path)
            and store.backup(backup_reason) is None
            and not store.unreadable
        ):
            raise ConfigNotWritten(
                "Could not back up config.json; nothing was changed."
            )
        if not await store.replace(config):
            raise ConfigNotWritten("Could not write config.json; nothing was changed.")
        self._ledfx.loop.call_soon_threadsafe(self._ledfx.stop, RESTART_EXIT_CODE)


def _migrated(raw: dict[str, object]) -> dict[str, object]:
    try:
        return run_migrations(raw)
    except Exception as err:
        failed_at = traceback.extract_tb(err.__traceback__)[-1]
        _LOGGER.error(
            "Could not migrate an imported config: %s in %s, line %s",
            type(err).__name__,
            failed_at.filename,
            failed_at.lineno,
        )
        raise MigrationFailed(
            "The config could not be migrated to this version of LedFx."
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
