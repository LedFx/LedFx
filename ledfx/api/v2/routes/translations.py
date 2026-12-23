"""v2: LedFx's sentences in the languages that somebody has translated them into."""

import asyncio

from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.translations import (
    Language,
    LanguageTag,
    Translation,
    languages,
)
from ledfx.errors import NotFound
from ledfx.translations import TRANSLATIONS

router = Router(tag="translations")


@router.get("/translations")
async def list_translations() -> list[Language]:
    """List the languages that LedFx has, English first."""
    return await asyncio.to_thread(languages, TRANSLATIONS)


@router.get("/translations/{language}", etag=True, localised=True)
async def get_translation(language: LanguageTag) -> Translation:
    """Get LedFx's sentences in a language, by key.

    The texts of the settings are not among them: GET /schemas gives those in the
    language that it is asked for. A language that LedFx doesn't have is a 404.
    """
    return await asyncio.to_thread(_translation, language)


def _translation(wanted: str) -> Translation:
    language = TRANSLATIONS.nearest(wanted)
    if language is None:
        raise NotFound("Language", wanted)
    return Translation.of(TRANSLATIONS, language)
