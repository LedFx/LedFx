"""v2 models of LedFx's texts in other languages."""

from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from ledfx.configuration.fields import JsonExtra
from ledfx.translations import (
    OF_A_SCHEMA,
    Plural,
    PluralCategory,
    Text,
    Translations,
)

_CLOSED = ConfigDict(extra="forbid", frozen=True)

LanguageTag = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z]{2,8}(-[A-Za-z0-9]{1,8})*$", max_length=35),
    JsonExtra(
        {
            "description": "A language tag, such as de or pt-BR. de-AT gets de if "
            "LedFx has no de-AT, and pt gets pt-BR if that is the only Portuguese"
        }
    ),
]


class Language(BaseModel):
    """A language that LedFx has texts in."""

    model_config = _CLOSED

    language: str = Field(description="Its tag, such as de")
    name: str = Field(description="What it is called in itself, such as Deutsch")


class PluralText(BaseModel):
    """A sentence whose form depends on a number in it."""

    model_config = _CLOSED

    value: str = Field(description="The name of the number, among the params")
    forms: dict[PluralCategory, str] = Field(
        description="By plural category of the language, as Unicode's CLDR has them "
        "and Intl.PluralRules gives them. other is always there: use it for a "
        "category that isn't"
    )

    @classmethod
    def of(cls, plural: Plural) -> Self:
        return cls.model_validate({"value": plural.value, "forms": plural.forms})


class Translation(BaseModel):
    """What LedFx says, in one language."""

    model_config = _CLOSED

    language: str = Field(description="The language that came, such as de for de-AT")
    messages: dict[str, str | PluralText] = Field(
        description="By key: that of a message, or the type of a refused field. Put "
        "the params in the place of their names in braces. One that isn't "
        "translated is missing: show the English of the answer. color_name_red is "
        "the name of the built-in color red"
    )

    @classmethod
    def of(cls, translations: Translations, language: str) -> Self:
        return cls(
            language=language,
            messages={
                key: _shown(text)
                for key, text in translations.texts(language).items()
                if not key.startswith(OF_A_SCHEMA)
            },
        )


def _shown(text: Text) -> str | PluralText:
    return text if isinstance(text, str) else PluralText.of(text)


def languages(translations: Translations) -> list[Language]:
    return [
        Language(language=language, name=translations.name(language))
        for language in translations.languages
    ]
