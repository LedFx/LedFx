import logging
from json import JSONDecodeError
from typing import TYPE_CHECKING, ClassVar

from aiohttp import web
from pydantic import BaseModel

from ledfx.api import RestEndpoint
from ledfx.api.jsonutil import dumps
from ledfx.api.v1_blender import model_in_v1
from ledfx.configuration.models import (
    AudioAnalysisConfig,
    AudioInputConfig,
    LedFxConfig,
    MelbankConfig,
    MelbanksConfig,
    VirtualConfig,
    WledPreferences,
)
from ledfx.configuration.permitted_keys import PERMITTED_KEYS
from ledfx.configuration.schema import V2_ONLY_SETTINGS, legacy_schema
from ledfx.consts import LEGACY_CONFIGURATION_VERSION

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# Pre-overhaul core schema key order and runtime-only keys (legacy endpoint only).
LEGACY_CORE_ORDER = (
    "host", "hosts", "port", "port_s", "dev_mode", "devices", "virtuals", "audio",
    "melbank_collection", "melbanks", "ledfx_presets", "user_presets", "scenes",
    "playlists", "integrations", "transmission_mode", "visualisation_fps",
    "visualisation_maxlen", "global_transitions", "user_colors", "user_gradients",
    "scan_on_startup", "create_segments", "openrgb_create_segments",
    "flush_on_deactivate", "wled_preferences",
    "configuration_version", "global_brightness", "ui_brightness_boost",
    "startup_scene_id", "startup_playlist_id", "lifx_broadcast_address",
    "lifx_discovery_timeout", "instance_id", "sendspin_servers",
    "sendspin_always_on", "now_playing_enabled", "now_playing",
    "snapcast_servers", "snapcast_always_on",
)  # fmt: skip
LEGACY_CORE_EXTRAS: dict[str, dict[str, object]] = {
    "hosts": {"type": "array", "title": "Hosts", "default": []},
    "ledfx_presets": {"type": "dict", "title": "Ledfx Presets", "default": {}},
    "configuration_version": {
        "type": "string",
        "title": "Configuration Version",
        "default": LEGACY_CONFIGURATION_VERSION,
    },
}


def schema_models(ledfx: "LedFxCore") -> list[type[BaseModel]]:
    """Every settings model that GET /api/schema shows."""
    return [
        *(device.config_model() for device in ledfx.devices.classes().values()),
        *(model_in_v1(effect) for effect in ledfx.effects.classes().values()),
        *(
            integration.config_model()
            for integration in ledfx.integrations.classes().values()
        ),
        VirtualConfig,
        AudioInputConfig,
        AudioAnalysisConfig,
        MelbanksConfig,
        MelbankConfig,
        WledPreferences,
        LedFxConfig,
    ]


class SchemaEndpoint(RestEndpoint):
    ENDPOINT_PATH = "/api/schema"

    VALID_SCHEMAS: ClassVar[set[str]] = {
        "devices",
        "effects",
        "integrations",
        "virtuals",
        "audio",
        "melbanks",
        "melbank_collection",
        "wled_preferences",
        "core",
    }

    async def get(self, request: web.Request) -> web.Response:
        """
        Get ledfx schemas.
        You may ask for a specific schema/schemas in the request body
        eg. "audio" will return audio schema
        eg. ["audio", "melbanks"] will return audio and melbanks schema
        """
        schemas = set()
        response = {}

        if request.body_exists:
            try:
                wanted_schemas = await request.json()
            except JSONDecodeError:
                return await self.json_decode_error()

            if isinstance(wanted_schemas, list):
                schemas.update(
                    schema for schema in wanted_schemas if isinstance(schema, str)
                )
            elif isinstance(wanted_schemas, str):
                schemas.add(wanted_schemas)

            schemas = schemas & self.VALID_SCHEMAS

        # if no schemas left after filtering, or none requested, send them all
        if not schemas:
            schemas = self.VALID_SCHEMAS

        # In a fixed order: a set's order changes with the hash seed, so the
        # response's key order changed from one run to the next.
        for schema in sorted(schemas):
            if schema == "devices":
                response["devices"] = {}
                # Generate all the device schema
                for (
                    device_type,
                    device,
                ) in self._ledfx.devices.classes().items():
                    response["devices"][device_type] = {
                        "schema": legacy_schema(device.config_model()),
                        "id": device_type,
                    }

            elif schema == "effects":
                response["effects"] = {}
                # Generate all the effect schema
                for (
                    effect_type,
                    effect,
                ) in self._ledfx.effects.classes().items():
                    response["effects"][effect_type] = {
                        "schema": legacy_schema(model_in_v1(effect)),
                        "id": effect_type,
                        "name": effect.NAME,
                        "category": effect.CATEGORY,
                        "uses_melbank_range": effect.USES_MELBANK_RANGE,
                    }

                    if effect.HIDDEN_KEYS:
                        response["effects"][effect_type]["hidden_keys"] = (
                            effect.HIDDEN_KEYS
                        )
                    if effect.ADVANCED_KEYS:
                        response["effects"][effect_type]["advanced_keys"] = (
                            effect.ADVANCED_KEYS
                        )
                    if effect.PERMITTED_KEYS:
                        response["effects"][effect_type]["permitted_keys"] = (
                            effect.PERMITTED_KEYS
                        )

            elif schema == "integrations":
                # Generate all the integrations schema
                response["integrations"] = {}
                for (
                    integration_type,
                    integration,
                ) in self._ledfx.integrations.classes().items():
                    response["integrations"][integration_type] = {
                        "schema": legacy_schema(integration.config_model()),
                        "id": integration_type,
                        "name": integration.NAME,
                        "description": integration.DESCRIPTION,
                        "beta": integration.beta,
                    }

            elif schema == "virtuals":
                response["virtuals"] = {"schema": legacy_schema(VirtualConfig)}

            elif schema == "audio":
                audio_input_schema = legacy_schema(AudioInputConfig)
                audio_analysis_schema = legacy_schema(AudioAnalysisConfig)
                merged_schema = {**audio_input_schema, **audio_analysis_schema}
                for key in audio_input_schema.keys() & audio_analysis_schema.keys():
                    if isinstance(audio_input_schema[key], dict) and isinstance(
                        audio_analysis_schema[key], dict
                    ):
                        merged_schema[key] = {
                            **audio_input_schema[key],
                            **audio_analysis_schema[key],
                        }
                response["audio"] = {
                    "schema": {
                        **merged_schema,
                        "permitted_keys": [
                            key
                            for key in PERMITTED_KEYS["audio"]
                            if key not in V2_ONLY_SETTINGS
                        ],
                    }
                }
            elif schema == "melbanks":
                response["melbanks"] = {
                    "schema": {
                        **legacy_schema(MelbanksConfig),
                        "permitted_keys": PERMITTED_KEYS["melbanks"],
                    }
                }
            elif schema == "melbank_collection":
                response["melbank_collection"] = {
                    "schema": {
                        **legacy_schema(MelbankConfig),
                        "permitted_keys": PERMITTED_KEYS["melbank_collection"],
                    }
                }
            elif schema == "wled_preferences":
                response["wled_preferences"] = {
                    "schema": {
                        **legacy_schema(WledPreferences),
                        "permitted_keys": PERMITTED_KEYS["wled_preferences"],
                    }
                }

            elif schema == "core":
                response["core"] = {
                    "schema": {
                        **legacy_schema(
                            LedFxConfig,
                            order=LEGACY_CORE_ORDER,
                            extra_properties=LEGACY_CORE_EXTRAS,
                        ),
                        "permitted_keys": [
                            key
                            for key in PERMITTED_KEYS["core"]
                            if key not in V2_ONLY_SETTINGS
                        ],
                    },
                }

        return web.json_response(data=response, status=200, dumps=dumps)
