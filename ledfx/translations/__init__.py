"""What LedFx says, in other languages.

en.json is the catalogue: every text that LedFx shows people, by key. A tool makes
it from the code and the schemas (docs/developer/translations.md). Each other file
is a language, and has what somebody has translated so far. They are in the inlang
message format, which translators can edit in the browser.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from types import MappingProxyType
from typing import Annotated

from annotated_types import Len
from pydantic import BaseModel, TypeAdapter

ENGLISH = "en"
# The name of a language in that language.
LANGUAGE_NAME = "language_name"
# The keys of the texts in GET /schemas, GET /effect-nodes and GET /effect-recipes
# start with this. The others are those that a client looks up itself.
OF_A_SCHEMA = "schemas_"


@dataclass(frozen=True)
class Plural:
    """The forms of a sentence that differ with a number in it."""

    value: str  # the name of the number
    forms: Mapping[str, str]  # by plural category: "one", "other" and more


Text = str | Plural


class _Choice(BaseModel):
    """Plural forms in a file, for "form" and "count" of one's own choice:

    {"declarations": ["input count", "local form = count: plural"],
     "selectors": ["form"],
     "match": {"form=one": "…", "form=other": "…"}}"""

    declarations: list[str]
    selectors: Annotated[list[str], Len(1, 1)]
    match: dict[str, str]


_MESSAGES = TypeAdapter[dict[str, str | list[_Choice]]](
    dict[str, str | Annotated[list[_Choice], Len(1, 1)]]
)
_LOCAL = re.compile(r"local (\w+) = (\w+): plural")


class Translations:
    """The languages of a folder. Reads each file once, so call it off the loop."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._read: dict[str, Mapping[str, Text]] = {}

    @cached_property
    def languages(self) -> tuple[str, ...]:
        """English first."""
        others = {path.stem for path in self._folder.glob("*.json")} - {ENGLISH}
        return (ENGLISH, *sorted(others))

    def nearest(self, wanted: str) -> str | None:
        """The language that LedFx has for a tag such as de-AT: that one, or else
        de. None if it has neither."""
        have = {language.lower(): language for language in self.languages}
        tag = wanted.lower()
        while tag not in have:
            tag, separator, _ = tag.rpartition("-")
            if not separator:
                return None
        return have[tag]

    def texts(self, language: str) -> Mapping[str, Text]:
        """What is translated, by key. language is one of languages."""
        if language not in self._read:
            path = self._folder / f"{language}.json"
            messages = _MESSAGES.validate_json(path.read_bytes())
            self._read[language] = MappingProxyType(
                {
                    key: _text(message)
                    for key, message in messages.items()
                    if key != "$schema"
                }
            )
        return self._read[language]

    def name(self, language: str) -> str:
        return str(self.texts(language).get(LANGUAGE_NAME, language))


def _text(message: "str | list[_Choice]") -> Text:
    if isinstance(message, str):
        return message
    (choice,), form = message, message[0].selectors[0]
    number = next(filter(None, map(_LOCAL.fullmatch, choice.declarations)), None)
    if number is None or number[1] != form:
        raise ValueError(f"not a choice by the plural of a value: {choice!r}")
    forms = {
        case.removeprefix(f"{form}=").replace("*", "other"): text
        for case, text in choice.match.items()
    }
    return Plural(number[2], forms)


TRANSLATIONS = Translations(Path(__file__).parent)
