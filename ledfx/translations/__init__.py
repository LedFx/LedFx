"""What LedFx says, in other languages.

en.json is the catalogue: every text that LedFx shows people, by key. A tool makes
it from the code and the schemas (docs/developer/translations.md). Each other file
is a language, and has what somebody has translated so far. They are in the inlang
message format, which translators can edit in the browser.
"""

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Literal, get_args

from annotated_types import Len
from pydantic import BaseModel, TypeAdapter, ValidationError

_LOGGER = logging.getLogger(__name__)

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
# Those of Unicode's CLDR. A language has some of them, and always other.
PluralCategory = Literal["zero", "one", "two", "few", "many", "other"]


class _Choice(BaseModel):
    """Plural forms in a file, for "form" and "count" of one's own choice:

    {"declarations": ["input count", "local form = count: plural"],
     "selectors": ["form"],
     "match": {"form=one": "…", "form=other": "…"}}"""

    declarations: list[str]
    selectors: Annotated[list[str], Len(1, 1)]
    match: dict[str, str]


_FILE = TypeAdapter(dict[str, object])
_MESSAGE = TypeAdapter[str | list[_Choice]](str | Annotated[list[_Choice], Len(1, 1)])
_LOCAL = re.compile(r"local (\w+) = (\w+): plural")


class Translations:
    """The languages of a folder. Reads each file once, so call it off the loop at
    first."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    @cached_property
    def _read(self) -> Mapping[str, Mapping[str, Text]]:
        """The texts of each language, English first. A file that can't be read costs
        its language, and a message that is wrong only itself."""
        files = sorted(self._folder.glob("*.json"), key=lambda path: path.stem)
        read = {path.stem: _texts_in(path) for path in files}
        others = {tag: texts for tag, texts in read.items() if texts is not None}
        return {ENGLISH: others.pop(ENGLISH, {}), **others}

    @property
    def languages(self) -> tuple[str, ...]:
        """English first."""
        return tuple(self._read)

    def nearest(self, wanted: str) -> str | None:
        """The language that LedFx has for a tag such as de-AT: that one, or else
        de. For pt it is pt-BR if LedFx has no other Portuguese. None if there is
        nothing like it."""
        have = {language.lower(): language for language in self.languages}
        tag = wanted.lower()
        while tag not in have:
            tag, separator, _ = tag.rpartition("-")
            if not separator:
                return self._only_one_of(wanted.lower().partition("-")[0])
        return have[tag]

    def _only_one_of(self, language: str) -> str | None:
        found = [
            tag for tag in self.languages if tag.lower().startswith(f"{language}-")
        ]
        return found[0] if len(found) == 1 else None

    def texts(self, language: str) -> Mapping[str, Text]:
        """What is translated, by key. language is one of languages."""
        return self._read[language]

    def name(self, language: str) -> str:
        name = self.texts(language).get(LANGUAGE_NAME)
        return name if isinstance(name, str) else language


def _texts_in(path: Path) -> Mapping[str, Text] | None:
    try:
        messages = _FILE.validate_json(path.read_bytes())
    except (OSError, ValidationError):
        _LOGGER.warning("Left out the language in %s: it can't be read", path)
        return None
    texts: dict[str, Text] = {}
    wrong: list[str] = []
    for key, message in messages.items():
        if key == "$schema":
            continue
        try:
            texts[key] = _text(_MESSAGE.validate_python(message))
        except ValueError:
            wrong.append(key)
    if wrong:
        _LOGGER.warning("In %s, these are not as they should be: %s", path, wrong)
    return MappingProxyType(texts)


def _text(message: str | list[_Choice]) -> Text:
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
    if "other" not in forms or not forms.keys() <= set(get_args(PluralCategory)):
        raise ValueError(f"these are not the forms of a plural: {sorted(forms)}")
    return Plural(number[2], forms)


TRANSLATIONS = Translations(Path(__file__).parent)
