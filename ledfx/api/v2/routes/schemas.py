"""v2: the settings schemas that clients make their forms from."""

from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.schemas import (
    SchemaKind,
    SettingsSchema,
    all_schemas,
    get_schema_or_raise,
    schemas_of,
)
from ledfx.api.v2.models.virtuals import TypeId

router = Router(tag="schemas")


@router.get("/schemas", etag=True)
async def list_schemas() -> list[SettingsSchema]:
    """List the settings schema of every plugin and config section.

    They change only when LedFx or its plugins do, so send the ETag back in
    If-None-Match to get a 304.
    """
    return all_schemas()


@router.get("/schemas/{kind}", etag=True)
async def list_schemas_of_kind(kind: SchemaKind) -> list[SettingsSchema]:
    """List the settings schemas of one kind."""
    return schemas_of(kind)


@router.get("/schemas/{kind}/{type}", etag=True)
async def get_schema(kind: SchemaKind, type: TypeId) -> SettingsSchema:
    """Get the settings schema of one plugin type or config section."""
    return get_schema_or_raise(kind, type)
