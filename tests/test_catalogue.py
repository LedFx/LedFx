"""The catalogue of LedFx's texts, its languages, and the texts in the schemas.

That en.json is what the code has now is held by tests/api_v2/test_committed_spec.py,
in the environment that has every plugin.
"""

import copy
import json
import re
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

import pytest
from pydantic import Field
from typing_extensions import get_annotations

from ledfx.api.v2.core.registry import load_plugin_registries
from ledfx.api.v2.models.effect_node_types import effect_node_types
from ledfx.api.v2.models.schema_texts import (
    Say,
    in_language,
    node_types_with_texts,
    with_texts,
)
from ledfx.api.v2.models.schemas import (
    DeviceSchema,
    EffectSchema,
    IntegrationSchema,
    Origin,
    SettingsSchema,
    all_schemas,
)
from ledfx.configuration.fields import X_CHOICE_HELP, X_LABELS
from ledfx.devices import Device
from ledfx.devices.dummy import DummyDevice
from ledfx.effect_builder.description import read_description
from ledfx.effect_builder.recipes import RECIPES, Recipe
from ledfx.effect_builder.saved_type import (
    SavedEffect,
    SavedEffectConfig,
    become,
    new_saved_type,
)
from ledfx.effects import EffectRegistry
from ledfx.integrations import Integration
from ledfx.integrations.qlc import QLC
from ledfx.translations import (
    ENGLISH,
    LANGUAGE_NAME,
    OF_A_SCHEMA,
    TRANSLATIONS,
    Plural,
    Text,
    Translations,
    of_ledfx,
)
from tests.catalogue import COMMAND, committed, update, without_outdated
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.logged import logged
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
    # What is not as it should be, LedFx leaves out.
    in_file = json.loads((FOLDER / f"{language}.json").read_text("utf-8"))
    assert texts.keys() == in_file.keys() - {"$schema"}
    assert not _wrong_in(language, texts, TRANSLATIONS.texts(ENGLISH))
    assert LANGUAGE_NAME in texts


@pytest.mark.parametrize("language", TRANSLATIONS.languages)
def test_no_key_is_there_twice(language: str) -> None:
    """As after a merge by lines. JSON would take the last one."""

    def checked(pairs: list[tuple[str, object]]) -> dict[str, object]:
        once = dict(pairs)
        assert len(once) == len(pairs), Counter(key for key, _ in pairs).most_common(1)
        return once

    text = (FOLDER / f"{language}.json").read_text("utf-8")
    assert json.loads(text, object_pairs_hook=checked)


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
        _plural("most", one="Ein Bild"),
        _plural("most", other="x", dozen="y"),
        [*_plural("most", other="x"), *_plural("most", other="y")],
    ],
)
def test_a_message_that_is_neither_costs_only_itself(
    made_up: MakeLanguage, message: object, caplog: pytest.LogCaptureFixture
) -> None:
    ours = made_up({"too_many_pictures": message, "missing": "Fehlt"})
    assert ours.texts("xx") == {"missing": "Fehlt"}
    assert "too_many_pictures" in caplog.text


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


@pytest.mark.parametrize(
    ("files", "wanted", "found"),
    [
        (["pt-BR"], "pt", "pt-BR"),
        (["pt-BR"], "pt-PT", "pt-BR"),
        (["zh-Hant"], "zh-CN", "zh-Hant"),
        (["pt-BR", "pt-PT"], "pt", None),
        (["pt-BR", "pt"], "pt-PT", "pt"),
        (["pt-BR"], "p", None),
    ],
)
def test_the_only_one_of_a_language_will_do(
    tmp_path: Path, files: list[str], wanted: str, found: str | None
) -> None:
    for language in ("en", *files):
        (tmp_path / f"{language}.json").write_text("{}", "utf-8")
    assert Translations(tmp_path).nearest(wanted) == found


@pytest.mark.parametrize(
    "damaged",
    [b"", b"{", b"[]", b"3", b"\xef\xbb\xbf{}", b'{"a": "\xff"}', None],
    ids=["empty", "cut", "list", "number", "bom", "not utf-8", "folder"],
)
def test_a_file_that_cannot_be_read_costs_its_language(
    tmp_path: Path, damaged: bytes | None, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "en.json").write_text('{"missing": "Field required"}', "utf-8")
    (tmp_path / "de.json").write_text('{"missing": "Fehlt"}', "utf-8")
    if damaged is None:
        (tmp_path / "xx.json").mkdir()
    else:
        (tmp_path / "xx.json").write_bytes(damaged)
    ours = Translations(tmp_path)
    assert ours.languages == ours.languages == ("en", "de")
    assert ours.nearest("xx") is None
    assert caplog.text.count("xx.json") == 1


def test_a_folder_for_tests_adds_its_languages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    ours, for_tests = tmp_path / "ours", tmp_path / "for_tests"
    ours.mkdir()
    for_tests.mkdir()
    for language in ("en", "de", "fr"):
        (ours / f"{language}.json").write_text('{"missing": "ours"}', "utf-8")
    for language in ("en", "de", "en-XA"):
        (for_tests / f"{language}.json").write_text('{"missing": "theirs"}', "utf-8")
    (for_tests / "fr.json").write_text("{", "utf-8")
    monkeypatch.setenv("FOR_TESTS", str(for_tests))
    both = Translations(ours, "FOR_TESTS")
    assert {
        language: both.texts(language)["missing"] for language in both.languages
    } == {
        "en": "ours",
        "de": "theirs",
        "en-XA": "theirs",
        "fr": "ours",
    }
    assert both.languages[0] == "en"
    assert both.nearest("en-xa") == "en-XA"
    assert both.nearest("en-GB") == "en"
    assert caplog.text.count("fr.json") == 1


@pytest.mark.parametrize("named", ["none", "en.json"])
def test_what_is_no_folder_for_tests_is_told(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    named: str,
) -> None:
    (tmp_path / "en.json").write_text("{}", "utf-8")
    monkeypatch.setenv("FOR_TESTS", str(tmp_path / named))
    assert Translations(tmp_path, "FOR_TESTS").languages == ("en",)
    [warning] = logged(caplog, "ledfx.translations")
    assert "FOR_TESTS" in warning.getMessage()


def test_ledfx_reads_the_folder_that_the_variable_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "en-XA.json").write_text("{}", "utf-8")
    assert "en-XA" not in of_ledfx().languages
    monkeypatch.setenv("LEDFX_TRANSLATIONS", str(tmp_path))
    assert "en-XA" in of_ledfx().languages


def test_without_english_ledfx_goes_on(tmp_path: Path) -> None:
    assert Translations(tmp_path).languages == ("en",)
    assert Translations(tmp_path).texts("en") == {}


def test_each_file_is_read_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "en.json").write_text("{}", "utf-8")
    read: list[Path] = []
    read_bytes = Path.read_bytes

    def noted(path: Path) -> bytes:
        read.append(path)
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", noted)
    ours = Translations(tmp_path)
    for _ in range(2):
        assert ours.texts("en") == {}
        assert ours.nearest("en-GB") == "en"
    assert read == [tmp_path / "en.json"]


def test_a_star_stands_for_every_other_number(made_up: MakeLanguage) -> None:
    [plural] = _plural("most", one="Ein Bild")
    assert isinstance(plural, dict)
    plural["match"]["form=*"] = "{most} Bilder"
    expected = Plural("most", {"one": "Ein Bild", "other": "{most} Bilder"})
    assert made_up({"too_many_pictures": [plural]}).texts("xx") == {
        "too_many_pictures": expected
    }


def test_a_name_with_plural_forms_is_no_name(made_up: MakeLanguage) -> None:
    assert made_up({LANGUAGE_NAME: _plural("n", other="x")}).name("xx") == "xx"


def test_a_setting_has_no_plural(made_up: MakeLanguage) -> None:
    ours = made_up({"schemas_speed_title": _plural("n", other="Tempo")})
    assert in_language(ours, "xx")(("schemas_speed_title",), "Speed") == "Speed"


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
        if schema.kind != "config" and "description" in schema.json_schema:
            text = schema.json_schema["description"]
            assert said["json_schema"]["description"] == f"[{text}]"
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


def test_a_text_without_a_translation_is_english(made_up: MakeLanguage) -> None:
    say = in_language(made_up({"schemas_speed_title": "Tempo"}), "xx")
    assert say(("schemas_speed_title",), "Speed") == "Tempo"
    assert say(("schemas_blur_title",), "Blur") == "Blur"
    assert say(("schemas_no_such_setting_title",), "Speed") == "Speed"


# ---- whose texts they are


def _bracketed(made_up: MakeLanguage) -> Say:
    """A language with every text of the catalogue, in brackets."""
    english = TRANSLATIONS.texts(ENGLISH)
    return in_language(made_up({k: f"[{text}]" for k, text in english.items()}), "xx")


def _saved(definition: Mapping[str, object]) -> EffectSchema:
    saved_type = new_saved_type("eff_0000000001")
    settings_of = EffectRegistry(fake_ledfx()).settings_of_layer
    become(saved_type, "Rainbow", read_description(definition, settings_of))
    return EffectSchema.of_saved("eff_0000000001", saved_type)


@pytest.mark.parametrize("recipe", RECIPES, ids=lambda recipe: recipe.id)
def test_a_label_that_a_person_gave_a_dial_stays(
    made_up: MakeLanguage, recipe: Recipe
) -> None:
    """Also when it is what LedFx calls a setting."""
    definition = copy.deepcopy(dict(recipe.definition))
    dials = definition["dials"]
    assert isinstance(dials, list)
    for dial, label in zip(dials, ("Speed", "Size", "Color", "Blur"), strict=False):
        dial["label"] = label
    schema = _saved(definition)
    said = with_texts(schema, _bracketed(made_up)).json_schema["properties"]
    for dial in dials:
        if dial.get("label"):
            assert said[dial["id"]]["title"] == dial["label"]
    assert said["brightness"]["title"].startswith("[")


def test_a_dial_inside_an_effect_has_the_words_of_that_effect(
    made_up: MakeLanguage,
) -> None:
    """In the language, as where the effect runs by itself."""
    effects = EffectRegistry(fake_ledfx())
    shown = {"type": "plasma2d", "config": {}}
    of = {"node": "a", "param": "effect"}
    definition = {
        "version": 1,
        "nodes": [{"id": "a", "type": "effect", "params": {"effect": shown}}],
        "output": "a",
        "dials": [
            {"id": "mine", **of, "setting": "twist", "label": "Blur"},
            {"id": "theirs", **of, "setting": "frequency_range"},
        ],
    }
    saved_type = new_saved_type("eff_0000000001")
    become(saved_type, "Mine", read_description(definition, effects.settings_of_layer))
    say = _bracketed(made_up)
    saved = with_texts(EffectSchema.of_saved("eff_0000000001", saved_type), say)
    plasma = EffectSchema.of("plasma2d", effects.get_class("plasma2d"))
    alone = with_texts(plasma, say)
    said, expected = saved.json_schema["properties"], alone.json_schema["properties"]
    assert said["theirs"] == expected["frequency_range"]
    assert said["theirs"]["title"].startswith("[")
    assert said["mine"]["title"] == "Blur"
    assert said["mine"]["description"] == expected["twist"]["description"]


@pytest.mark.parametrize("recipe", RECIPES, ids=lambda recipe: recipe.id)
def test_ledfx_s_own_words_for_a_dial_are_translated(
    made_up: MakeLanguage, recipe: Recipe
) -> None:
    """Whatever the dial's id is."""
    definition = copy.deepcopy(dict(recipe.definition))
    dials = definition["dials"]
    assert isinstance(dials, list)
    for number, dial in enumerate(dials):
        dial.pop("label", None)
        dial["id"] = f"my_{number}"
    schema = _saved(definition)
    said = with_texts(schema, _bracketed(made_up)).json_schema["properties"]
    for dial in dials:
        texts = [said[dial["id"]].get(what) for what in ("title", "description")]
        assert texts[0]
        assert all(text is None or str(text).startswith("[") for text in texts), texts


def test_an_extension_s_words_stay_and_what_it_inherits_is_translated(
    made_up: MakeLanguage,
) -> None:
    class Config(SavedEffectConfig):
        speed: float = Field(1.0, title="Speed", description="Blur")

    class OfExtension(SavedEffect):  # no other effect stays out of the registry
        NAME = "Mine"
        SUMMARY = str(TRANSLATIONS.texts(ENGLISH)["schemas_effect_rainbow_summary"])
        CONFIG_MODEL = Config

    schema = EffectSchema.of("rainbow", OfExtension)
    said = with_texts(schema, _bracketed(made_up))
    assert isinstance(said, EffectSchema)
    assert said.summary == schema.summary
    speed = said.json_schema["properties"]["speed"]
    assert (speed["title"], speed["description"]) == ("Speed", "Blur")
    assert said.json_schema["properties"]["brightness"]["title"].startswith("[")


def test_each_group_of_effects_has_one_name(
    made_up: MakeLanguage,
) -> None:
    """Also with a saved effect or one of an extension in it."""
    say = _bracketed(made_up)
    saved = _saved(RECIPES[0].definition)
    effects = [s for s in (*_built_in(), saved) if isinstance(s, EffectSchema)]
    of_extension = effects[0].model_copy().from_origin(Origin(is_ledfx=False))
    for effect in (*effects, of_extension):
        said = with_texts(effect, say)
        assert isinstance(said, EffectSchema)
        assert said.category == effect.category
        assert said.category_name == f"[{effect.category_name}]"
    # The group's own name is a value of the API, so only its text changed.
    assert saved.category == "My effects"
    party = of_extension.model_copy(
        update={"category": "Party", "category_name": "Party"}
    )
    said = with_texts(party, say)
    assert isinstance(said, EffectSchema)
    assert said.category_name == "Party"


@pytest.mark.parametrize("recipe", RECIPES, ids=lambda recipe: recipe.id)
def test_a_label_that_is_the_title_of_the_setting_stays_too(
    made_up: MakeLanguage, recipe: Recipe
) -> None:
    definition = copy.deepcopy(dict(recipe.definition))
    dials = definition["dials"]
    assert isinstance(dials, list)
    for dial in dials:
        dial.pop("label", None)
    titles = {
        name: setting["title"]
        for name, setting in _saved(definition).json_schema["properties"].items()
    }
    for dial in dials:
        dial["label"] = titles[dial["id"]]
    schema = _saved(definition)
    said = with_texts(schema, _bracketed(made_up)).json_schema["properties"]
    for dial in dials:
        assert said[dial["id"]]["title"] == dial["label"]


@pytest.mark.parametrize(
    ("make", "type_id", "plugin"),
    [
        (DeviceSchema.of, "dummy", DummyDevice),
        (IntegrationSchema.of, "qlc", QLC),
    ],
)
def test_devices_and_integrations_say_whose_their_settings_are(
    monkeypatch: pytest.MonkeyPatch,
    make: Callable[[str, type], SettingsSchema],
    type_id: str,
    plugin: type[Device] | type[Integration],
) -> None:
    assert make(type_id, plugin).origin == Origin()
    model = plugin.config_model()
    monkeypatch.setattr(plugin, "__module__", "acme_lights")
    monkeypatch.setattr(model, "__module__", "acme_lights")
    of_extension = make(type_id, plugin).origin
    assert not of_extension.is_ledfx
    assert of_extension.of_extension
    assert of_extension.of_extension == set(get_annotations(model)) & set(
        model.model_fields
    )


def test_the_text_of_a_form_is_translated_if_ledfx_wrote_it_for_people() -> None:
    [openrgb] = [s for s in _built_in() if (s.kind, s.type) == ("hub", "openrgb")]
    text = openrgb.json_schema["description"]
    assert with_texts(openrgb, _marked).json_schema["description"] == f"[{text}]"
    of_extension = openrgb.model_copy().from_origin(Origin(is_ledfx=False))
    assert with_texts(of_extension, _marked).json_schema["description"] == text
    [audio] = [s for s in _built_in() if (s.kind, s.type) == ("config", "audio")]
    text = audio.json_schema["description"]  # for developers
    assert with_texts(audio, _marked).json_schema["description"] == text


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
