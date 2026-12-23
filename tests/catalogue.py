"""Makes ledfx/translations/en.json, the catalogue of every text that LedFx shows,
from the code and the schemas. COMMAND runs it, on Linux: with every plugin, as CI
has. A text whose English has changed goes out of the other languages, until
somebody translates it again.
"""

import json
import re
import subprocess
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path

from pydantic_core import PydanticKnownError
from pydantic_core.core_schema import ErrorType

from ledfx.api.v2.core.registry import load_plugin_registries
from ledfx.api.v2.models.effect_definitions import EffectRecipe
from ledfx.api.v2.models.effect_node_types import effect_node_types
from ledfx.api.v2.models.schema_texts import (
    category_name,
    node_types_with_texts,
    recipe_with_texts,
    with_texts,
)
from ledfx.api.v2.models.schemas import all_schemas
from ledfx.color import LEDFX_COLORS
from ledfx.effect_builder.recipes import RECIPES
from ledfx.effect_builder.saved_type import SavedEffect
from ledfx.effects import EffectRegistry
from ledfx.translations import ENGLISH, LANGUAGE_NAME
from tests.test_utilities.sentence_scan import custom_errors, keyed_sentences, sources

COMMAND = (
    "uv run --isolated --locked --python 3.12 --all-extras --dev "
    "python -m tests.catalogue"
)
_SCHEMA_OF_A_FILE = "https://inlang.com/schema/inlang-message-format"

# What pydantic refuses in a request, with values that its text needs.
OF_PYDANTIC: Mapping[ErrorType, dict[str, object] | None] = {
    "bool_parsing": None,
    "bool_type": None,
    "dict_type": None,
    "enum": {"expected": ""},
    "extra_forbidden": None,
    "finite_number": None,
    "float_parsing": None,
    "float_type": None,
    "greater_than": {"gt": 0},
    "greater_than_equal": {"ge": 0},
    "int_from_float": None,
    "int_parsing": None,
    "int_type": None,
    "less_than": {"lt": 0},
    "less_than_equal": {"le": 0},
    "list_type": None,
    "literal_error": {"expected": ""},
    "missing": None,
    "none_required": None,
    "string_pattern_mismatch": {"pattern": ""},
    "string_too_long": {"max_length": 2},
    "string_too_short": {"min_length": 2},
    "string_type": None,
    "string_unicode": None,
    "too_long": {"field_type": "", "max_length": 2, "actual_length": 3},
    "too_short": {"field_type": "", "min_length": 2, "actual_length": 1},
    "union_tag_invalid": {"discriminator": "", "expected_tags": "", "tag": ""},
    "union_tag_not_found": {"discriminator": ""},
}


def catalogue() -> dict[str, str]:
    """Every text by its key. Raises ValueError for a key with two texts."""
    texts: dict[str, str] = {LANGUAGE_NAME: "English"}
    for key, text in (
        *_sentences(),
        *_errors_of_pydantic(),
        *_colors(),
        *_in_schemas().items(),
    ):
        if texts.setdefault(key, text) != text:
            raise ValueError(f"{key} has two texts: {texts[key]!r} and {text!r}")
    return dict(sorted(texts.items()))


def _sentences() -> Iterable[tuple[str, str]]:
    for path, source in sources().items():
        for keyed in keyed_sentences(source, path):
            yield keyed.key, keyed.english
        for error_type, text in custom_errors(source):
            if error_type not in OF_PYDANTIC:  # one that LedFx raises itself
                yield error_type, text


def _errors_of_pydantic() -> Iterable[tuple[str, str]]:
    for error_type, values in OF_PYDANTIC.items():
        text = PydanticKnownError(error_type, values).message_template
        yield error_type, text.replace("{expected_plural}", "s")


def _colors() -> Iterable[tuple[str, str]]:
    for name in LEDFX_COLORS:
        yield "color_name_" + re.sub("[^a-z0-9]+", "_", name.lower()), name


def _in_schemas() -> dict[str, str]:
    """By the most general key that is free: of several texts for one setting the
    one that most types have gets the key of the setting alone."""
    left: list[tuple[tuple[str, ...], str]] = []

    def note(keys: tuple[str, ...], text: str) -> str:
        left.append((keys, text))
        return text

    load_plugin_registries()
    for schema in all_schemas(EffectRegistry(None)):
        with_texts(schema, note)
    category_name(SavedEffect.CATEGORY, note)  # nobody has saved one here
    node_types_with_texts(effect_node_types(), note)
    for recipe in RECIPES:
        recipe_with_texts(EffectRecipe.of(recipe), note)
    found: dict[str, str] = {}
    level = 0
    while left:
        by_key: defaultdict[str, Counter[str]] = defaultdict(Counter)
        for keys, text in left:
            if level == len(keys):
                raise ValueError(f"{keys[-1]} has two texts, one is {text!r}")
            by_key[keys[level]][text] += 1
        found |= {key: texts.most_common(1)[0][0] for key, texts in by_key.items()}
        left = [(keys, text) for keys, text in left if found[keys[level]] != text]
        level += 1
    return found


def without_outdated(
    translated: Mapping[str, object],
    before: Mapping[str, object],
    now: Mapping[str, str],
) -> dict[str, object]:
    """What of a translation still fits: its English is the same as before."""
    return {
        key: text
        for key, text in translated.items()
        if key == "$schema" or (key in now and before.get(key) == now[key])
    }


def read(path: Path) -> dict[str, object]:
    messages: dict[str, object] = json.loads(path.read_text(encoding="utf-8"))
    return messages


def as_file(messages: Mapping[str, object]) -> str:
    whole = {"$schema": _SCHEMA_OF_A_FILE} | dict(messages)
    return json.dumps(whole, indent="\t", ensure_ascii=False) + "\n"


def _write(path: Path, messages: Mapping[str, object]) -> None:
    path.write_text(as_file(messages), encoding="utf-8")


def _english_before(english: Path) -> dict[str, object]:
    if not english.exists():
        return {}
    try:
        return read(english)
    except json.JSONDecodeError:  # it has the marks of a merge
        return committed(english)


def committed(path: Path) -> dict[str, object]:
    git = ["git", "show", f"HEAD:./{path.name}"]
    shown = subprocess.run(git, cwd=path.parent, capture_output=True, check=True)
    messages: dict[str, object] = json.loads(shown.stdout)
    return messages


def update(folder: Path) -> None:
    english = folder / f"{ENGLISH}.json"
    before, now = _english_before(english), catalogue()
    for path in folder.glob("*.json"):
        if path != english:
            _write(path, without_outdated(read(path), before, now))
    _write(english, now)


if __name__ == "__main__":
    update(Path(__file__).parents[1] / "ledfx" / "translations")
