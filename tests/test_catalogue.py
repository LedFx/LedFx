"""The catalogue of LedFx's texts, its languages, and the texts in the schemas.

That en.json is what the code has now is held by tests/api_v2/test_committed_spec.py,
in the environment that has every plugin.
"""

import json
import re
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

import pytest

from ledfx.api.v2.core.registry import load_plugin_registries
from ledfx.api.v2.models.effect_node_types import effect_node_types
from ledfx.api.v2.models.schema_texts import (
    in_language,
    node_types_with_texts,
    with_texts,
)
from ledfx.api.v2.models.schemas import SettingsSchema, all_schemas
from ledfx.configuration.fields import X_CHOICE_HELP, X_LABELS
from ledfx.effects import EffectRegistry
from ledfx.translations import (
    ENGLISH,
    LANGUAGE_NAME,
    OF_A_SCHEMA,
    TRANSLATIONS,
    Plural,
    Text,
    Translations,
)
from tests.catalogue import COMMAND, committed, update, without_outdated
from tests.test_utilities.sentence_scan import keyed_sentences, sources

FOLDER = Path(__file__).parents[1] / "ledfx" / "translations"
VALUE = re.compile(r"\{(\w+)\}")
# The plural categories of Unicode's CLDR that a whole number can have, by language.
# A new language needs its line: https://www.unicode.org/cldr/charts/latest/supplemental/language_plural_rules.html
PLURAL_CATEGORIES = {
    "ar": {"zero", "one", "two", "few", "many", "other"},
    "cs": {"one", "few", "other"},
    "da": {"one", "other"},
    "de": {"one", "other"},
    "en": {"one", "other"},
    "es": {"one", "many", "other"},
    "fr": {"one", "many", "other"},
    "it": {"one", "many", "other"},
    "ja": {"other"},
    "nl": {"one", "other"},
    "pl": {"one", "few", "many", "other"},
    "pt": {"one", "many", "other"},
    "ru": {"one", "few", "many", "other"},
    "sv": {"one", "other"},
    "uk": {"one", "few", "many", "other"},
    "zh": {"other"},
}


def _values(text: str) -> set[str]:
    return set(VALUE.findall(text))


def _wrong_in(
    language: str, texts: Mapping[str, Text], english: Mapping[str, Text]
) -> dict[str, str]:
    """What is wrong with a language, by key."""
    wrong: dict[str, str] = {}
    for key, text in texts.items():
        if key not in english:
            wrong[key] = "LedFx has no such text"
            continue
        forms = {"other": text}
        if isinstance(text, Plural):
            forms = dict(text.forms)
            allowed = PLURAL_CATEGORIES[language.split("-")[0]]
            if "other" not in forms or not forms.keys() <= allowed:
                wrong[key] = f"its forms are {sorted(forms)}, not {sorted(allowed)}"
                continue
            if key.startswith(OF_A_SCHEMA) or text.value not in _values(
                str(english[key])
            ):
                wrong[key] = f"the English has no {text.value}"
                continue
        for form, said in forms.items():
            # "One light" can leave the number out.
            spare = (
                {text.value} if isinstance(text, Plural) and form != "other" else set()
            )
            if _values(str(said)) | spare != _values(str(english[key])) | spare:
                wrong[key] = f"other values than {sorted(_values(str(english[key])))}"
    return wrong


def _plural(value: str, **forms: str) -> list[object]:
    """As a file has it."""
    match = {f"form={form}": text for form, text in forms.items()}
    declared = [f"input {value}", f"local form = {value}: plural"]
    return [{"declarations": declared, "selectors": ["form"], "match": match}]


MakeLanguage = Callable[[Mapping[str, object]], Translations]


@pytest.fixture
def made_up(tmp_path: Path) -> MakeLanguage:
    """LedFx with a made-up language, "xx"."""

    def make(messages: Mapping[str, object]) -> Translations:
        english = (FOLDER / "en.json").read_text("utf-8")
        (tmp_path / "en.json").write_text(english, "utf-8")
        (tmp_path / "xx.json").write_text(json.dumps(messages), "utf-8")
        return Translations(tmp_path)

    return make


@pytest.mark.parametrize("language", TRANSLATIONS.languages)
def test_a_language_fits_the_english(language: str) -> None:
    texts = TRANSLATIONS.texts(language)
    assert not _wrong_in(language, texts, TRANSLATIONS.texts(ENGLISH))
    assert LANGUAGE_NAME in texts


@pytest.mark.parametrize("language", TRANSLATIONS.languages)
def test_no_key_is_there_twice(language: str) -> None:
    """As after a merge by lines. JSON would take the last one."""
    text = (FOLDER / f"{language}.json").read_text("utf-8")
    keys = re.findall(r'^\t"([^"]+)":', text, re.MULTILINE)
    assert len(keys) > 1
    assert len(keys) == len(set(keys))


def test_translators_find_the_same_languages() -> None:
    settings = json.loads((FOLDER / "project.inlang" / "settings.json").read_text())
    assert settings["locales"] == list(TRANSLATIONS.languages)


@pytest.mark.parametrize(
    ("language", "key", "text", "wrong"),
    [
        ("de", "light_gone_away", "Weg", "no such text"),
        ("de", "light_not_found", "Kein Licht", "other values"),
        ("de", "light_not_found", "Kein Licht {id}, {name}", "other values"),
        ("de", "too_many_pictures", Plural("most", {"one": "{most}"}), "forms"),
        (
            "de",
            "too_many_pictures",
            Plural("most", {"few": "{most}", "other": "{most}"}),
            "forms",
        ),
        ("de", "too_many_pictures", Plural("id", {"other": "{most}"}), "has no id"),
        ("de", "too_many_pictures", Plural("most", {"other": "Viele"}), "other values"),
    ],
)
def test_what_does_not_fit_is_noticed(
    language: str, key: str, text: Text, wrong: str
) -> None:
    found = _wrong_in(language, {key: text}, TRANSLATIONS.texts(ENGLISH))
    assert wrong in found[key]


def test_a_language_can_have_more_plural_forms_than_english() -> None:
    forms = {"one": "Jeden", "few": "{most} a", "many": "{most} b", "other": "{most} c"}
    texts = {"too_many_pictures": Plural("most", forms)}
    assert not _wrong_in("pl", texts, TRANSLATIONS.texts(ENGLISH))


def test_plural_forms_are_read_as_translators_write_them(made_up: MakeLanguage) -> None:
    ours = made_up({"too_many_pictures": _plural("most", one="Ein", other="{most}")})
    expected = Plural("most", {"one": "Ein", "other": "{most}"})
    assert ours.texts("xx") == {"too_many_pictures": expected}


@pytest.mark.parametrize(
    "message",
    [
        3,
        [],
        [{"match": {}}],
        [*_plural("n", other="x"), "y"],
        [{"declarations": ["input n"], "selectors": ["form"], "match": {}}],
    ],
)
def test_a_message_that_is_neither_is_refused(
    made_up: MakeLanguage, message: object
) -> None:
    with pytest.raises(ValueError):
        made_up({"too_many_pictures": message}).texts("xx")


@pytest.mark.parametrize(
    ("wanted", "found"),
    [
        ("xx", "xx"),
        ("XX", "xx"),
        ("xx-Latn-AT", "xx"),
        ("en-GB", "en"),
        ("x", None),
        ("", None),
        ("../en", None),
    ],
)
def test_a_region_gets_its_language(
    made_up: MakeLanguage, wanted: str, found: str | None
) -> None:
    assert made_up({}).nearest(wanted) == found


def test_no_key_of_a_sentence_looks_like_one_of_a_schema() -> None:
    keys = {
        k.key for path, text in sources().items() for k in keyed_sentences(text, path)
    }
    assert keys
    assert not {key for key in keys if key.startswith(OF_A_SCHEMA)}


def test_every_sentence_of_the_code_is_in_the_catalogue() -> None:
    english = TRANSLATIONS.texts(ENGLISH)
    missing = {
        keyed.key: keyed.english
        for path, text in sources().items()
        for keyed in keyed_sentences(text, path)
        if english.get(keyed.key) != keyed.english
    }
    assert not missing, f"run `{COMMAND}`"


# ---- the texts of a schema


def _built_in() -> list[SettingsSchema]:
    load_plugin_registries()
    return all_schemas(EffectRegistry(None))


def _shown(node: object) -> Iterator[str]:
    """Every text for people in a schema: found in another way than the walk that
    is tested."""
    if isinstance(node, list):
        for item in node:
            yield from _shown(item)
    if not isinstance(node, Mapping):
        return
    for setting in node.get("properties", {}).values():
        for keyword in ("title", "description"):
            if keyword in setting:
                yield setting[keyword]
        for keyword in (X_LABELS, X_CHOICE_HELP):
            yield from setting.get(keyword, {}).values()
    for value in node.values():
        yield from _shown(value)


def _marked(_keys: tuple[str, ...], text: str) -> str:
    return f"[{text}]"


def test_the_walk_finds_every_text() -> None:
    texts = [
        text
        for schema in _built_in()
        for text in _shown(with_texts(schema, _marked).json_schema)
    ]
    assert len(texts) > 2000
    assert not [text for text in texts if not re.fullmatch(r"(?s)\[.*\]", text)]
    assert not [text for text in texts if text.startswith("[[")]


def test_what_is_around_the_settings_is_translated_but_for_names() -> None:
    for schema in _built_in():
        before, said = schema.model_dump(), with_texts(schema, _marked).model_dump()
        for name in ("summary", "has_to_be_on", "nothing_behind", "word"):
            text = before.get(name)
            assert said.get(name) == (None if text is None else f"[{text}]")
        if schema.kind != "now_playing":  # its parts have names of LedFx's own
            assert said.get("name") == before.get("name")


def test_every_text_of_the_schemas_shows_in_a_made_up_language(
    made_up: MakeLanguage,
) -> None:
    english = TRANSLATIONS.texts(ENGLISH)
    say = in_language(
        made_up({key: f"[{text}]" for key, text in english.items()}), "xx"
    )
    texts = [
        text
        for schema in _built_in()
        for text in _shown(with_texts(schema, say).json_schema)
    ]
    assert not {text for text in texts if not text.startswith("[")}
    nodes = node_types_with_texts(effect_node_types(), say)
    assert all(node.help.startswith("[") for node in nodes.nodes)
    assert all(source.name.startswith("[") for source in nodes.sources)


def test_a_schema_stays_as_it_is_in_english() -> None:
    say = in_language(TRANSLATIONS, ENGLISH)
    for schema in _built_in():
        assert with_texts(schema, say) == schema


def test_only_a_text_that_the_catalogue_has_is_replaced(made_up: MakeLanguage) -> None:
    """What a person typed, or an extension says, stays; and a text without a
    translation is English."""
    say = in_language(made_up({"schemas_speed_title": "Tempo"}), "xx")
    assert say(("schemas_speed_title",), "Speed") == "Tempo"
    assert say(("schemas_speed_title",), "My speed") == "My speed"
    assert say(("schemas_blur_title",), "Blur") == "Blur"
    assert say(("schemas_no_such_setting_title",), "Speed") == "Speed"


# ---- the tool


def test_a_changed_text_goes_out_of_the_languages() -> None:
    before = {"a": "One", "b": "Two", "c": "Three"}
    now = {"a": "One", "b": "Two!", "d": "Four"}
    translated = {"$schema": "x", "a": "Eins", "b": "Zwei", "c": "Drei"}
    assert without_outdated(translated, before, now) == {"$schema": "x", "a": "Eins"}


def test_the_tool_renews_every_language(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("tests.catalogue.catalogue", lambda: {"a": "One"})
    update(tmp_path)
    (tmp_path / "de.json").write_text('{"a": "Eins, schön"}', "utf-8")
    update(tmp_path)
    assert json.loads((tmp_path / "de.json").read_text("utf-8"))["a"] == "Eins, schön"
    monkeypatch.setattr("tests.catalogue.catalogue", lambda: {"a": "One!"})
    update(tmp_path)
    assert "a" not in json.loads((tmp_path / "de.json").read_text("utf-8"))
    assert Translations(tmp_path).texts("en") == {"a": "One!"}


def test_the_committed_file_is_what_git_has() -> None:
    assert LANGUAGE_NAME in committed(FOLDER / "en.json")


def test_the_tool_mends_what_a_merge_broke(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    english = tmp_path / "en.json"
    english.write_text('<<<<<<< HEAD\n{"a": "One"}\n=======\n', "utf-8")
    (tmp_path / "de.json").write_text('{"a": "Eins", "b": "Zwei"}', "utf-8")
    monkeypatch.setattr("tests.catalogue.catalogue", lambda: {"a": "One", "b": "Two!"})

    def before(_path: Path) -> dict[str, object]:
        return {"a": "One", "b": "Two"}

    monkeypatch.setattr("tests.catalogue.committed", before)
    update(tmp_path)
    assert Translations(tmp_path).texts("en") == {"a": "One", "b": "Two!"}
    assert Translations(tmp_path).texts("de") == {"a": "Eins"}
