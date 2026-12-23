"""v2: the settings schemas that clients make their forms from."""

import asyncio
from collections.abc import Sequence

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.schema_texts import translator, with_texts
from ledfx.api.v2.models.schemas import (
    SchemaKind,
    SettingsSchema,
    all_schemas,
    get_schema_or_raise,
    schemas_of,
)
from ledfx.api.v2.models.translations import LanguageTag
from ledfx.api.v2.models.virtuals import TypeId
from ledfx.translations import ENGLISH, TRANSLATIONS

router = Router(tag="schemas")


@router.get("/schemas", etag=True, localised=True)
async def list_schemas(
    ledfx: LedFxDep, language: LanguageTag = ENGLISH
) -> list[SettingsSchema]:
    """List the settings schema of every plugin and config section.

    The effects that people saved come after the built-in ones. A schema changes
    only when LedFx, its plugins or a saved effect do, so send the ETag back in
    If-None-Match to get a 304.

    language: for the titles, the help, the choices and the summaries. What isn't
    translated is in English, and all of it is if LedFx doesn't have the language.
    Content-Language says which one came.
    """
    return await _in_language(all_schemas(ledfx.effects), language)


@router.get("/schemas/{kind}", etag=True, localised=True)
async def list_schemas_of_kind(
    kind: SchemaKind, ledfx: LedFxDep, language: LanguageTag = ENGLISH
) -> list[SettingsSchema]:
    """List the settings schemas of one kind."""
    return await _in_language(schemas_of(kind, ledfx.effects), language)


@router.get("/schemas/{kind}/{type}", etag=True, localised=True)
async def get_schema(
    kind: SchemaKind,
    type: TypeId,
    ledfx: LedFxDep,
    language: LanguageTag = ENGLISH,
) -> SettingsSchema:
    """Get the settings schema of one plugin type or config section."""
    schema = get_schema_or_raise(kind, type, ledfx.effects)
    [translated] = await _in_language([schema], language)
    return translated


async def _in_language(
    schemas: Sequence[SettingsSchema], language: str
) -> list[SettingsSchema]:
    def translated() -> list[SettingsSchema]:
        say = translator(TRANSLATIONS, language)
        if say is None:
            return list(schemas)
        return [with_texts(schema, say) for schema in schemas]

    return await asyncio.to_thread(translated)
