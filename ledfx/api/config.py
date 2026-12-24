from collections.abc import Mapping
from json import JSONDecodeError

from aiohttp import web
from pydantic import ValidationError

from ledfx.api import RestEndpoint
from ledfx.api.presets import v1_builtin_presets
from ledfx.api.utils import resolve_audio_config
from ledfx.configuration.half_emoji import json_dump
from ledfx.configuration.hubs import all_settings
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.models import (
    RESTART_FIELDS,
    AudioConfig,
    DeviceEntry,
    LedFxConfig,
)
from ledfx.configuration.schema import V2_ONLY_SETTINGS
from ledfx.consts import LEGACY_CONFIGURATION_VERSION
from ledfx.devices import Device
from ledfx.errors import Invalid
from ledfx.messages import Message
from ledfx.power import RESTART_EXIT_CODE
from ledfx.settings import ConfigNotWritten, MigrationFailed

LAST_PORT = 65_535
RUNTIME_KEYS = ("hosts", "ledfx_presets", "configuration_version", "schema_version")
# People export their whole config with GET, so it has their saved effects too.
CONFIG_KEYS = frozenset((*LedFxConfig.model_fields, *RUNTIME_KEYS)) - (
    {*V2_ONLY_SETTINGS} - {"effect_definitions"}
)


def _without_v2_settings(section: Mapping[str, object]) -> dict[str, object]:
    return {
        name: value for name, value in section.items() if name not in V2_ONLY_SETTINGS
    }


def _refuse_v2_settings(patch: Mapping[str, object]) -> None:
    """Refuse v2's settings as any other that v1 doesn't know."""
    for key in V2_ONLY_SETTINGS:
        if key in patch:
            raise Invalid(f"Unknown/forbidden core config key: '{key}'")
    silence_scene = patch.get("silence_scene")
    if isinstance(silence_scene, dict) and "let_go" in silence_scene:
        raise Invalid("Unknown/forbidden silence_scene config key: 'let_go'")


def _refuse_impossible_ports(patch: Mapping[str, object]) -> None:
    """LedFx could not listen there, and would find out only at its next start."""
    for setting in ("port", "port_s"):
        port = patch.get(setting)
        if isinstance(port, int) and not 0 <= port <= LAST_PORT:
            raise Invalid(
                Message(
                    "port_out_of_range",
                    "{setting} {port} is out of range (0-{last})",
                    setting=setting,
                    port=port,
                    last=LAST_PORT,
                )
            )


def _as_v1_shows(entry: DeviceEntry, config: LedFxConfig) -> dict[str, object]:
    """A stored device as v1 knows it: with the settings that its hub has, in the
    order of the device's config."""
    settings = all_settings(entry, config)
    if settings is None:  # its hub is gone
        settings = entry.config
    if entry.hub_id is not None and entry.type in Device.registry():
        order = Device.registry()[entry.type].config_model().model_fields
        in_order = {name: settings[name] for name in order if name in settings}
        # Then those that the type doesn't declare, such as a Hue's pixel_count.
        settings = in_order | settings
    shown = entry.model_copy(update={"hub_id": None, "config": settings})
    return _without_v2_settings(json_dump(shown))


class ConfigEndpoint(RestEndpoint):
    ENDPOINT_PATH = "/api/config"
    # POST (import) explains a non-object file itself.
    OBJECT_BODY_METHODS = ("PUT", "DELETE")

    def _runtime_value(self, key: str) -> object:
        if key == "hosts":
            return self._ledfx.hosts
        if key == "ledfx_presets":
            return v1_builtin_presets(self._ledfx)
        if key == "schema_version":
            # An exported config names its schema, so that an older release
            # refuses to import it.
            return CURRENT_SCHEMA_VERSION
        return LEGACY_CONFIGURATION_VERSION

    async def get(self, request: web.Request) -> web.Response:
        """Get the config; the body may name a key or a list of keys."""
        keys: set[str] = set()
        if request.body_exists:
            try:
                wanted = await request.json()
            except JSONDecodeError:
                return await self.json_decode_error()
            if isinstance(wanted, list):
                keys.update(key for key in wanted if isinstance(key, str))
            elif isinstance(wanted, str):
                keys.add(wanted)
            keys &= CONFIG_KEYS
        config = self._ledfx.config
        if not keys:
            keys = set(CONFIG_KEYS)
            if not config.effect_definitions:
                # v1-compat: with none saved, the answer is as it always was.
                keys.discard("effect_definitions")
        dumped = json_dump(config)
        dumped["devices"] = [_as_v1_shows(entry, config) for entry in config.devices]
        # GET has always shown the resolved audio device (the old schema resolved it).
        audio = resolve_audio_config(AudioConfig, json_dump(config.audio))
        dumped["audio"] = _without_v2_settings(audio)
        dumped["silence_scene"] = _without_v2_settings(json_dump(config.silence_scene))
        response = {
            key: (self._runtime_value(key) if key in RUNTIME_KEYS else dumped[key])
            for key in keys
        }
        return await self.bare_request_success(response)

    async def delete(self) -> web.Response:
        """Reset config to defaults and restart LedFx."""
        try:
            await self._ledfx.settings.reset()
        except ConfigNotWritten as e:
            return await self.internal_error(e.detail)
        return await self.request_success(
            "success", "Config reset to default values, LedFx restarting."
        )

    async def post(self, request: web.Request) -> web.Response:
        """Import a complete config (leniently) and restart LedFx."""
        try:
            raw = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()
        try:
            await self._ledfx.settings.import_config(
                raw, take_access_settings=True, any_object=True
            )
        except MigrationFailed as e:
            return await self.internal_error(
                f"Failed to migrate import config to the new standard: {e.__cause__}",
                "error",
            )
        except Invalid as e:
            return await self.invalid_request(str(e))
        except ConfigNotWritten as e:
            return await self.internal_error(e.detail)
        return await self.request_success()

    async def put(self, request: web.Request) -> web.Response:
        """Update the config; restarts only if a restart field changed."""
        try:
            patch = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()
        except Exception as e:  # noqa: BLE001 - body read failures are a 500, as before
            return await self.internal_error(str(e))
        try:
            _refuse_v2_settings(patch)
            _refuse_impossible_ports(patch)
            changed = self._ledfx.settings.update(patch)
        except Invalid as e:
            # The quotes: this text was a KeyError's, which shows its repr.
            return await self.invalid_request(f"Error updating config: {e.detail!r}")
        except ValidationError as err:
            return await self.validation_error(err)
        except Exception as e:  # noqa: BLE001 - as before: never a bare traceback
            return await self.internal_error(str(e))
        if changed & RESTART_FIELDS:
            try:
                return await self.request_success(
                    type="success",
                    message="LedFx is restarting to apply the new configuration",
                )
            finally:
                self._ledfx.loop.call_soon_threadsafe(
                    self._ledfx.stop, RESTART_EXIT_CODE
                )
        return await self.request_success(
            type="success", message="Configuration Updated"
        )
