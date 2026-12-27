"""The texts for people in a schema: found for the catalogue, and put in the language
that a client asks for, by the same walk."""

import re
from collections.abc import Callable, Mapping
from typing import TypeVar

from pydantic import BaseModel

from ledfx.api.v2.models.effect_node_types import EffectNodeTypes
from ledfx.api.v2.models.effects import EffectRecipe
from ledfx.api.v2.models.schemas import (
    DialWords,
    PartSchema,
    SettingsSchema,
    category_in_english,
)
from ledfx.configuration.fields import X_CHOICE_HELP, X_LABELS
from ledfx.configuration.jsonshape import as_dict
from ledfx.translations import ENGLISH, OF_A_SCHEMA, Translations

# Gives the text to show. Its arguments: the keys that the text can have in the
# catalogue, the most general first, and the English.
Say = Callable[[tuple[str, ...], str], str]

Schema = TypeVar("Schema", bound=BaseModel)
_OWN_TEXTS = ("summary", "has_to_be_on", "nothing_behind", "word")
_OF_A_CHOICE = {X_LABELS: "choice", X_CHOICE_HELP: "choice_help"}


def with_texts(schema: SettingsSchema, say: Say) -> SettingsSchema:
    """schema with what say gives for each text of LedFx's (schema.origin). The names
    of effects, devices, integrations and servers are the same in every language."""
    of_type = f"{schema.kind}_{schema.type}"
    texts = [*_OWN_TEXTS, *(["name"] if schema.kind == "now_playing" else [])]
    form: dict[str, object] = {"json_schema": _form_with_texts(schema, of_type, say)}
    if schema.kind == "effect":
        form["category_name"] = category_name(schema.category, say)
    if not schema.origin.is_ledfx:
        return schema.model_copy(update=form)
    if schema.kind == "effect":
        form["parts"] = [_part_with_texts(part, of_type, say) for part in schema.parts]
    return schema.model_copy(update={**_own_texts(schema, of_type, texts, say), **form})


def _part_with_texts(part: PartSchema, of_type: str, say: Say) -> PartSchema:
    """It has its texts under the same keys as a setting."""
    said = _setting(part.key, part.model_dump(exclude={"key"}), (of_type,), say)
    return PartSchema.model_validate({"key": part.key, **as_dict(said)})


def category_name(category: str, say: Say) -> str:
    """Also for an extension's effect in one of LedFx's groups, so that each group has
    one name. A group that only an extension has stays as it is."""
    return say((_key("category", category),), category_in_english(category))


def _form_with_texts(
    schema: SettingsSchema, of_type: str, say: Say
) -> dict[str, object]:
    origin = schema.origin

    def setting(name: str, node: object) -> object:
        if name in origin.of_extension:
            return node
        if (words := origin.dials.get(name)) is not None:
            return _dial(node, words, say)
        return _setting(name, node, (of_type,), say)

    form: dict[str, object] = dict(schema.json_schema)
    settings = schema.json_schema["properties"]
    form["properties"] = {name: setting(name, node) for name, node in settings.items()}
    if not origin.is_ledfx:
        return form
    if "$defs" in schema.json_schema:
        form["$defs"] = _definitions(schema.json_schema["$defs"], (of_type,), say)
    # What the config's own models say of themselves is for developers.
    if schema.kind != "config" and (text := schema.json_schema.get("description")):
        form["description"] = say((_key(of_type, "form_help"),), text)
    return form


def _dial(node: object, words: DialWords, say: Say) -> object:
    """It has the texts of the node's setting, but for the label that a person gave."""
    said = _setting(words.param, node, (f"node_{words.node_type}",), say)
    if words.has_label and isinstance(said, dict) and isinstance(node, Mapping):
        said["title"] = node["title"]
    return said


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
        out["$defs"] = _definitions(definitions, within, say)
    return out


def _definitions(
    definitions: Mapping[str, object], within: tuple[str, ...], say: Say
) -> dict[str, object]:
    return {
        name: _with_texts(definition, (*within, name), say)
        for name, definition in definitions.items()
    }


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
                value: say(keys(f"{what}_{_in_key(value)}"), str(text))
                for value, text in texts.items()
            }
    return said


def _in_key(value: str) -> str:
    """The value of a choice, for a key. One without any letter or digit, such as the
    strobe's "*.*.", as the codes of its characters."""
    if re.search("[a-z0-9]", value.lower()):
        return value
    return "_".join(f"{ord(character):x}" for character in value)


def _key(*parts: str) -> str:
    words = re.sub("[^a-z0-9]+", "_", "_".join(parts).lower())
    return OF_A_SCHEMA + words.strip("_")


def translator(translations: Translations, wanted: str) -> Say | None:
    """None if it is English that comes. Reads files at first: not for the loop."""
    language = translations.nearest(wanted) or ENGLISH
    return None if language == ENGLISH else in_language(translations, language)


def in_language(translations: Translations, language: str) -> Say:
    """Says a text of LedFx's in language. The English tells which of its keys it
    has: the setting's, or that of one type."""
    english = translations.texts(ENGLISH)
    translated = translations.texts(language)

    def say(keys: tuple[str, ...], text: str) -> str:
        for key in keys:
            if english.get(key) == text:
                found = translated.get(key)
                return found if isinstance(found, str) else text
        return text

    return say
