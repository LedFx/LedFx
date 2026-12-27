"""GET /api/schemas[/{kind}]: standard JSON Schema for config models."""

from aiohttp import web
from pydantic.json_schema import JsonSchemaValue

from ledfx.api import RestEndpoint
from ledfx.api.jsonutil import dumps
from ledfx.api.v1_blender import model_in_v1
from ledfx.configuration.schema import CONFIG_SECTIONS, export_schema, registered
from ledfx.devices import Device
from ledfx.effects import Effect
from ledfx.integrations import Integration


def build_schemas() -> dict[str, JsonSchemaValue]:
    """Every schema in v1's shape: a map by kind, and in it a map by plugin type."""
    out: dict[str, JsonSchemaValue] = {
        section: {"schema": export_schema(model)}
        for section, model in CONFIG_SECTIONS.items()
    }
    out["devices"] = {
        type_id: {"schema": export_schema(device.config_model()), "id": type_id}
        for type_id, device in registered(Device).items()
    }
    out["integrations"] = {
        type_id: {
            "schema": export_schema(integration.config_model()),
            "id": type_id,
            "name": integration.NAME,
            "description": integration.DESCRIPTION,
            "beta": integration.beta,
        }
        for type_id, integration in registered(Integration).items()
    }
    out["effects"] = {
        type_id: _effect_entry(type_id, effect)
        for type_id, effect in registered(Effect).items()
        if not effect.ONLY_AS_PART
    }
    return out


def _effect_entry(type_id: str, effect: type[Effect]) -> JsonSchemaValue:
    entry: JsonSchemaValue = {
        "schema": export_schema(model_in_v1(effect)),
        "id": type_id,
        "name": effect.NAME,
        "category": effect.CATEGORY,
        "uses_melbank_range": effect.USES_MELBANK_RANGE,
    }
    # v1 leaves out the lists that are empty.
    if effect.HIDDEN_KEYS:
        entry["hidden_keys"] = effect.HIDDEN_KEYS
    if effect.ADVANCED_KEYS:
        entry["advanced_keys"] = effect.ADVANCED_KEYS
    if effect.PERMITTED_KEYS:
        entry["permitted_keys"] = effect.PERMITTED_KEYS
    return entry


class SchemasEndpoint(RestEndpoint):
    ENDPOINT_PATH = "/api/schemas"

    async def get(self, request: web.Request) -> web.Response:
        return web.json_response(data=build_schemas(), status=200, dumps=dumps)
