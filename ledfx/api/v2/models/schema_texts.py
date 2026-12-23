"""The texts for people in a schema: found for the catalogue, and put in the language
that a client asks for, by the same walk."""

import re
from collections.abc import Callable, Mapping
from typing import TypeVar

from pydantic import BaseModel

from ledfx.api.v2.models.effect_definitions import EffectRecipe
from ledfx.api.v2.models.effect_node_types import EffectNodeTypes
from ledfx.api.v2.models.schemas import SettingsSchema
from ledfx.configuration.fields import X_CHOICE_HELP, X_LABELS
from ledfx.translations import ENGLISH, OF_A_SCHEMA, Translations

# Gives the text to show. Its arguments: the keys that the text can have in the
# catalogue, the most general first, and the English.
Say = Callable[[tuple[str, ...], str], str]

Schema = TypeVar("Schema", bound=BaseModel)
_OWN_TEXTS = ("summary", "has_to_be_on", "nothing_behind", "word")
_OF_A_CHOICE = {X_LABELS: "choice", X_CHOICE_HELP: "choice_help"}


def with_texts(schema: SettingsSchema, say: Say) -> SettingsSchema:
    """schema with what say gives for each of its texts. The names of effects,
    devices, integrations and servers are the same in every language."""
    of_type = f"{schema.kind}_{schema.type}"
    texts = [*_OWN_TEXTS, *(["name"] if schema.kind == "now_playing" else [])]
    return schema.model_copy(
        update=_own_texts(schema, of_type, texts, say)
        | {"json_schema": _with_texts(schema.json_schema, (of_type,), say)}
    )


def node_types_with_texts(types: EffectNodeTypes, say: Say) -> EffectNodeTypes:
    """The same for what an effect can be built of."""
    names = ["name", "help"]
    nodes = [
        node.model_copy(
            update=_own_texts(node, of_type := f"node_{node.type}", names, say)
            | {
                "inputs": [
                    place.model_copy(
                        update=_own_texts(
                            place, f"{of_type}_input_{place.id}", names, say
                        )
                    )
                    for place in node.inputs
                ],
                "json_schema": _with_texts(node.json_schema, (of_type,), say),
            }
        )
        for node in types.nodes
    ]
    sources = [
        source.model_copy(update=_own_texts(source, f"sound_{source.id}", names, say))
        for source in types.sources
    ]
    return types.model_copy(update={"nodes": nodes, "sources": sources})


def recipe_with_texts(recipe: EffectRecipe, say: Say) -> EffectRecipe:
    """Its name is one of an effect."""
    return recipe.model_copy(
        update=_own_texts(recipe, f"recipe_{recipe.id}", ["help"], say)
    )


def _own_texts(
    model: BaseModel, of_type: str, names: list[str], say: Say
) -> dict[str, object]:
    said = {name: getattr(model, name, None) for name in names}
    return {
        name: say((_key(of_type, name),), text)
        for name, text in said.items()
        if isinstance(text, str)
    }


def _with_texts(node: object, within: tuple[str, ...], say: Say) -> object:
    """node of a JSON Schema with other texts. within: the type, and in one of its
    definitions the name of that."""
    if isinstance(node, list):
        return [_with_texts(item, within, say) for item in node]
    if not isinstance(node, Mapping):
        return node
    out = {
        key: _with_texts(value, within, say)
        for key, value in node.items()
        if key not in ("properties", "$defs")
    }
    if isinstance(settings := node.get("properties"), Mapping):
        out["properties"] = {
            name: _setting(name, setting, within, say)
            for name, setting in settings.items()
        }
    if isinstance(definitions := node.get("$defs"), Mapping):
        out["$defs"] = {
            name: _with_texts(definition, (*within, name), say)
            for name, definition in definitions.items()
        }
    return out


def _setting(name: str, setting: object, within: tuple[str, ...], say: Say) -> object:
    said = _with_texts(setting, within, say)
    if not isinstance(said, dict):
        return said

    def keys(what: str) -> tuple[str, ...]:
        longer = (_key(*within[: n + 1], name, what) for n in range(len(within)))
        return (_key(name, what), *longer)

    for keyword, what in (("title", "title"), ("description", "help")):
        if isinstance(text := said.get(keyword), str):
            said[keyword] = say(keys(what), text)
    for keyword, what in _OF_A_CHOICE.items():
        if isinstance(texts := said.get(keyword), Mapping):
            said[keyword] = {
                value: say(keys(f"{what}_{value}"), str(text))
                for value, text in texts.items()
            }
    return said


def _key(*parts: str) -> str:
    words = re.sub("[^a-z0-9]+", "_", "_".join(parts).lower())
    return OF_A_SCHEMA + words.strip("_")


def translator(translations: Translations, wanted: str) -> Say | None:
    """None if it is English that comes. Reads files at first: not for the loop."""
    language = translations.nearest(wanted) or ENGLISH
    return None if language == ENGLISH else in_language(translations, language)


def in_language(translations: Translations, language: str) -> Say:
    """Says a text in language if the catalogue has it: the same English at one of
    its keys. So what somebody typed, and what an extension says, stays."""
    english = translations.texts(ENGLISH)
    translated = translations.texts(language)

    def say(keys: tuple[str, ...], text: str) -> str:
        for key in keys:
            if english.get(key) == text:
                found = translated.get(key)
                return found if isinstance(found, str) else text
        return text

    return say
